from __future__ import annotations

"""Krita 5.2+/5.3+ Animation DockWidget for cel-fill (PyQt5 + PyQt6 compatible, zero pip)."""

import gc
import threading
from typing import Any

try:
    from PyQt5.QtCore import Qt as _Qt
    from PyQt5.QtGui import QColor, QCursor
    from PyQt5.QtWidgets import (
        QApplication,
        QCheckBox,
        QColorDialog,
        QFormLayout,
        QGroupBox,
        QHBoxLayout,
        QLabel,
        QMessageBox,
        QPushButton,
        QScrollArea,
        QSpinBox,
        QVBoxLayout,
        QWidget,
    )
    _WAIT_CURSOR = _Qt.WaitCursor
    _ALIGN_TOP_LEFT = _Qt.AlignTop | _Qt.AlignLeft
except ImportError:
    from PyQt6.QtCore import Qt as _Qt
    from PyQt6.QtGui import QColor, QCursor
    from PyQt6.QtWidgets import (
        QApplication,
        QCheckBox,
        QColorDialog,
        QFormLayout,
        QGroupBox,
        QHBoxLayout,
        QLabel,
        QMessageBox,
        QPushButton,
        QScrollArea,
        QSpinBox,
        QVBoxLayout,
        QWidget,
    )
    _WAIT_CURSOR = _Qt.CursorShape.WaitCursor
    _ALIGN_TOP_LEFT = _Qt.AlignmentFlag.AlignTop | _Qt.AlignmentFlag.AlignLeft

try:
    from krita import DockWidget as _KritaDockWidgetBase, Krita
except ImportError:
    class _KritaDockWidgetBase(QWidget):  # type: ignore[no-redef]
        def setWidget(self, w: QWidget) -> None:
            lay = QVBoxLayout(self)
            lay.addWidget(w)

    Krita = None  # type: ignore[assignment]

from .extension import (
    KritaPropagationOptions,
    KritaShotSession,
    Swatch,
    _st,
    ensure_helper_layer,
    jump_to_next_uncertain_frame,
    recolor_swatch_on_document,
    run_on_document_session,
)


_DERIVED_SUFFIXES: tuple[tuple[str, int], ...] = (
    (" Deep Shadow", 3),
    (" Highlight", 1),
    (" Shadow", 2),
)


def _split_swatch_group(name: str) -> tuple[str, int]:
    for suffix, rank in _DERIVED_SUFFIXES:
        if name.endswith(suffix) and len(name) > len(suffix):
            return name[: -len(suffix)], rank
    return name, 0


def group_swatches_for_palette(swatches: list[Swatch]) -> list[list[Swatch]]:
    """Group each base swatch with its highlight/shadow variants on the same row."""
    order: list[str] = []
    buckets: dict[str, list[tuple[int, int, Swatch]]] = {}
    for idx, sw in enumerate(swatches):
        base, rank = _split_swatch_group(sw.name)
        if base not in buckets:
            order.append(base)
            buckets[base] = []
        buckets[base].append((rank, idx, sw))
    groups: list[list[Swatch]] = []
    for base in order:
        items = sorted(buckets[base], key=lambda item: (item[0], item[1]))
        groups.append([sw for _rank, _idx, sw in items])
    return groups


def format_filled_status(frame_count: int) -> str:
    return f"Filled {frame_count} frame" if frame_count == 1 else f"Filled {frame_count} frames"


def format_triage_status(frame_t: int, count: int, step_idx: int | None = None) -> str:
    if step_idx is not None and count > 1:
        return f"Frame {frame_t} · {step_idx}/{count} to check"
    return f"Frame {frame_t} · {count} to check"


class CelFillDocker(_KritaDockWidgetBase):
    """Interactive Krita DockWidget: gap closing, colour lines, barriers, triage & linked palette."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Cel Fill")
        self._session: KritaShotSession | None = None

        root = QWidget(self)
        main = QVBoxLayout(root)
        main.setContentsMargins(8, 8, 8, 8)
        main.setSpacing(6)

        self.lbl_status = QLabel("")
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setVisible(False)
        main.addWidget(self.lbl_status)

        layer_row = QHBoxLayout()
        self.btn_seeds = QPushButton("+ Seeds")
        self.btn_seeds.clicked.connect(self._on_create_seeds)
        self.btn_barriers = QPushButton("+ Barriers")
        self.btn_barriers.clicked.connect(self._on_create_barriers)
        layer_row.addWidget(self.btn_seeds)
        layer_row.addWidget(self.btn_barriers)
        main.addLayout(layer_row)

        opt_box = QGroupBox("Lines")
        opt_form = QFormLayout(opt_box)
        opt_form.setContentsMargins(6, 6, 6, 6)

        self.spn_gap = QSpinBox()
        self.spn_gap.setRange(0, 24)
        self.spn_gap.setValue(8)
        self.spn_gap.setSuffix(" px")
        opt_form.addRow("Gap", self.spn_gap)

        self.spn_thresh = QSpinBox()
        self.spn_thresh.setRange(32, 200)
        self.spn_thresh.setValue(96)
        opt_form.addRow("Ink", self.spn_thresh)

        self.chk_kage = QCheckBox("Colour lines")
        self.chk_kage.setChecked(True)
        opt_form.addRow(self.chk_kage)

        self.chk_auto_kage = QCheckBox("Shade from colour lines")
        self.chk_auto_kage.setChecked(True)
        opt_form.addRow(self.chk_auto_kage)

        self.chk_clean_ink = QCheckBox("Clean line layer")
        self.chk_clean_ink.setChecked(False)
        opt_form.addRow(self.chk_clean_ink)

        self.chk_line_keys_only = QCheckBox("Keep holds")
        self.chk_line_keys_only.setChecked(True)
        opt_form.addRow(self.chk_line_keys_only)
        main.addWidget(opt_box)

        sh_box = QGroupBox("Shadows")
        sh_form = QFormLayout(sh_box)
        sh_form.setContentsMargins(6, 6, 6, 6)

        self.chk_shadow = QCheckBox("Shadow layer")
        self.chk_shadow.setChecked(False)
        sh_form.addRow(self.chk_shadow)

        self.spn_angle = QSpinBox()
        self.spn_angle.setRange(-180, 180)
        self.spn_angle.setValue(-135)
        self.spn_angle.setSuffix("°")
        sh_form.addRow("Angle", self.spn_angle)

        self.spn_sh_width = QSpinBox()
        self.spn_sh_width.setRange(2, 48)
        self.spn_sh_width.setValue(12)
        self.spn_sh_width.setSuffix(" px")
        sh_form.addRow("Width", self.spn_sh_width)

        self.spn_sh_opacity = QSpinBox()
        self.spn_sh_opacity.setRange(5, 100)
        self.spn_sh_opacity.setValue(42)
        self.spn_sh_opacity.setSuffix(" %")
        sh_form.addRow("Opacity", self.spn_sh_opacity)
        main.addWidget(sh_box)

        act_row = QHBoxLayout()
        self.btn_propagate = QPushButton("Fill shot")
        self.btn_propagate.clicked.connect(self._on_propagate)
        self.btn_jump = QPushButton("")
        self.btn_jump.setEnabled(False)
        self.btn_jump.setVisible(False)
        self.btn_jump.clicked.connect(self._on_jump_uncertain)
        act_row.addWidget(self.btn_propagate, 2)
        act_row.addWidget(self.btn_jump, 1)
        main.addLayout(act_row)

        pal_box = QGroupBox("Palette")
        pal_lay = QVBoxLayout(pal_box)
        pal_lay.setContentsMargins(4, 4, 4, 4)
        self.pal_scroll = QScrollArea()
        self.pal_scroll.setWidgetResizable(True)
        self.pal_container = QWidget()
        self.pal_rows = QVBoxLayout(self.pal_container)
        self.pal_rows.setContentsMargins(4, 4, 4, 4)
        self.pal_rows.setSpacing(4)
        self.pal_rows.setAlignment(_ALIGN_TOP_LEFT)
        self.pal_scroll.setWidget(self.pal_container)
        pal_lay.addWidget(self.pal_scroll)
        main.addWidget(pal_box, 1)

        self.setWidget(root)
        self._hook_lifecycle_cleanup()
        if not _st._C_TRIED:
            threading.Thread(target=_st._try_load_c_accel, daemon=True).start()

    def _hook_lifecycle_cleanup(self) -> None:
        if Krita is not None:
            try:
                notifier = Krita.instance().notifier()
                if notifier is not None:
                    notifier.setActive(True)
                    notifier.applicationClosing.connect(self._release_session)
                    notifier.imageClosed.connect(self._on_image_closed)
            except Exception:
                pass
        try:
            qapp = QApplication.instance()
            if qapp is not None:
                qapp.aboutToQuit.connect(self._release_session)
        except Exception:
            pass

    def _on_image_closed(self, _filename: Any = None) -> None:
        self._release_session()

    def _release_session(self) -> None:
        self._session = None
        self._update_jump_button(0)
        self._set_status("")
        self._clear_layout(self.pal_rows)
        gc.collect()

    def _on_create_seeds(self) -> None:
        self._create_layer("Cel Fill Seeds")

    def _on_create_barriers(self) -> None:
        self._create_layer("Cel Fill Barriers")

    def _set_status(self, text: str) -> None:
        self.lbl_status.setText(text)
        self.lbl_status.setVisible(bool(text))

    def _update_jump_button(self, uncertain_count: int) -> None:
        if uncertain_count > 0:
            self.btn_jump.setText(f"Check {uncertain_count}")
            self.btn_jump.setEnabled(True)
            self.btn_jump.setVisible(True)
        else:
            self.btn_jump.setText("")
            self.btn_jump.setEnabled(False)
            self.btn_jump.setVisible(False)

    def canvasChanged(self, canvas: Any) -> None:
        self._release_session()

    def _active_doc(self) -> Any | None:
        if Krita is None:
            return None
        return Krita.instance().activeDocument()

    def _add_frame_fn(self) -> Any:
        if Krita is None:
            return None
        act = Krita.instance().action("add_blank_frame")
        return act.trigger if act is not None else None

    def _create_layer(self, name: str) -> None:
        doc = self._active_doc()
        if doc is None:
            QMessageBox.warning(self, "Cel Fill", "Open an animated 8-bit RGBA document first.")
            return
        try:
            _layer = ensure_helper_layer(doc, name)
            _layer = None
            self._set_status(f"{name} ready")
        except Exception as exc:
            QMessageBox.warning(self, "Cel Fill", str(exc))
        finally:
            doc = None
            gc.collect()

    def _on_propagate(self) -> None:
        doc = self._active_doc()
        if doc is None:
            QMessageBox.warning(self, "Cel Fill", "Open an animated 8-bit RGBA document first.")
            return
        opts = KritaPropagationOptions(
            max_gap_px=int(self.spn_gap.value()),
            ink_threshold=int(self.spn_thresh.value()),
            absorb_kage_sen=bool(self.chk_kage.isChecked()),
            auto_shade_kage=bool(self.chk_auto_kage.isChecked()),
            output_clean_line_art=bool(self.chk_clean_ink.isChecked()),
            only_line_keyframes=bool(self.chk_line_keys_only.isChecked()),
            cel_shadow_enabled=bool(self.chk_shadow.isChecked()),
            light_angle_deg=float(self.spn_angle.value()),
            shadow_width_px=float(self.spn_sh_width.value()),
            shadow_opacity=float(self.spn_sh_opacity.value()) / 100.0,
        )
        QApplication.setOverrideCursor(QCursor(_WAIT_CURSOR))
        try:
            session = run_on_document_session(doc, options=opts, add_blank_frame_fn=self._add_frame_fn())
            self._session = session
            total_flags = sum(cnt for _t, _mc, cnt in session.low_conf_frames)
            self._update_jump_button(total_flags)
            self._set_status(format_filled_status(len(session.frame_times)))
            self._rebuild_palette_tray()
        except Exception as exc:
            QMessageBox.warning(self, "Cel Fill Error", str(exc))
        finally:
            doc = None
            gc.collect()
            QApplication.restoreOverrideCursor()

    def _on_jump_uncertain(self) -> None:
        doc = self._active_doc()
        if doc is None or self._session is None:
            return
        try:
            hit = jump_to_next_uncertain_frame(doc, self._session)
            if hit is not None:
                frame_t, _min_c, cnt = hit
                step = getattr(self._session, "_last_jump_step", None)
                step_idx = step[0] if (step is not None and step[1] == cnt) else None
                self._set_status(format_triage_status(frame_t, cnt, step_idx))
        finally:
            doc = None
            gc.collect()

    def _clear_layout(self, layout: Any) -> None:
        while layout.count():
            item = layout.takeAt(0)
            if item is None:
                continue
            w = item.widget()
            if w is not None:
                w.deleteLater()
            sub = item.layout()
            if sub is not None:
                self._clear_layout(sub)

    def _make_swatch_chip(self, sw: Swatch) -> QPushButton:
        btn = QPushButton("")
        btn.setFixedSize(32, 24)
        btn.setToolTip(f"{sw.name} ({sw.hex})")
        btn.setAccessibleName(sw.name)
        btn.setStyleSheet(
            f"QPushButton {{ background-color: {sw.hex}; border: 1px solid #2b2b2b; border-radius: 3px; padding: 0px; }}"
            "QPushButton:hover { border: 1px solid #f0f0f0; }"
        )
        btn.setProperty("swatch_id", int(sw.id))
        btn.setProperty("swatch_hex", str(sw.hex))
        btn.clicked.connect(self._on_swatch_clicked)
        return btn

    def _on_swatch_clicked(self) -> None:
        btn = self.sender()
        if btn is None:
            return
        sid = btn.property("swatch_id")
        shx = btn.property("swatch_hex")
        if sid is not None and shx:
            self._on_pick_swatch(int(sid), str(shx))

    def _rebuild_palette_tray(self) -> None:
        self._clear_layout(self.pal_rows)
        if self._session is None or not self._session.swatches:
            return
        groups = group_swatches_for_palette(self._session.swatches)
        has_variants = any(len(g) > 1 for g in groups)
        if has_variants:
            for grp in groups:
                row = QHBoxLayout()
                row.setContentsMargins(0, 0, 0, 0)
                row.setSpacing(4)
                for sw in grp:
                    row.addWidget(self._make_swatch_chip(sw))
                row.addStretch(1)
                self.pal_rows.addLayout(row)
        else:
            flat = [grp[0] for grp in groups]
            cols = 6
            for start in range(0, len(flat), cols):
                row = QHBoxLayout()
                row.setContentsMargins(0, 0, 0, 0)
                row.setSpacing(4)
                for sw in flat[start : start + cols]:
                    row.addWidget(self._make_swatch_chip(sw))
                row.addStretch(1)
                self.pal_rows.addLayout(row)

    def _on_pick_swatch(self, swatch_id: int, current_hex: str) -> None:
        doc = self._active_doc()
        if doc is None or self._session is None:
            return
        picked = QColorDialog.getColor(QColor(current_hex), self, "Recolour Swatch")
        if not picked.isValid():
            return
        new_hex = picked.name()
        try:
            recolor_swatch_on_document(
                doc, self._session, swatch_id, new_hex, add_blank_frame_fn=self._add_frame_fn()
            )
            self._set_status("Recoloured")
            self._rebuild_palette_tray()
        except Exception as exc:
            QMessageBox.warning(self, "Cel Fill Error", str(exc))
        finally:
            doc = None
            gc.collect()
