from __future__ import annotations

"""Blender 4.3+ / 5.x Grease Pencil v3 Extension for cel-fill (zero pip, 1-click .zip)."""

import threading

import bpy
from bpy.app.handlers import persistent
from bpy.props import BoolProperty, FloatProperty, IntProperty, StringProperty
from bpy.types import Operator, Panel, PropertyGroup

from .gp_pipeline import _st, run_on_blender_object

# Per-object triage state: (scene_name, obj_name) -> ([(fnum, rid, step_idx, total_in_frame, loops_3d), ...], cursor, loops_3d_by_frame)
_UNCERTAIN_BY_OBJ: dict[
    tuple[str, str],
    tuple[
        list[tuple[int, int, int, int, list[list[tuple[float, float, float]]]]],
        int,
        dict[int, list[list[tuple[float, float, float]]]],
    ],
] = {}
# Active non-destructive 3D viewport Check highlight: (scene_name, obj_name, frame_number, loops_3d)
_ACTIVE_CHECK_OVERLAY: tuple[str, str, int, list[list[tuple[float, float, float]]]] | None = None
_CHECK_DRAW_HANDLER = None


def _tag_view3d_redraw() -> None:
    wm = getattr(bpy.context, "window_manager", None)
    if wm is None:
        return
    for win in getattr(wm, "windows", ()):
        scr = getattr(win, "screen", None)
        if scr is None:
            continue
        for area in getattr(scr, "areas", ()):
            if area.type == "VIEW_3D":
                area.tag_redraw()


def _draw_check_overlay() -> None:
    if _ACTIVE_CHECK_OVERLAY is None:
        return
    scene = getattr(bpy.context, "scene", None)
    if scene is None:
        return
    sname, oname, target_fnum, loops_3d = _ACTIVE_CHECK_OVERLAY
    if scene.name != sname or int(scene.frame_current) != int(target_fnum) or not loops_3d:
        return
    obj = scene.objects.get(oname)
    if obj is None or obj.type != "GREASEPENCIL":
        return
    try:
        import gpu
        from gpu_extras.batch import batch_for_shader
        from mathutils import Vector

        mw = obj.matrix_world
        segs: list[tuple[float, float, float]] = []
        for lp in loops_3d:
            n = len(lp)
            if n < 2:
                continue
            world_pts = [tuple(mw @ Vector(p)) for p in lp]
            for i in range(n):
                segs.append(world_pts[i])
                segs.append(world_pts[(i + 1) % n])
        if not segs:
            return
        prev_blend = gpu.state.blend_get()
        prev_depth = gpu.state.depth_test_get()
        prev_lw = gpu.state.line_width_get() if hasattr(gpu.state, "line_width_get") else None
        try:
            gpu.state.blend_set("ALPHA")
            gpu.state.depth_test_set("NONE")
            try:
                shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
                shader.bind()
                region = getattr(bpy.context, "region", None)
                if region is not None:
                    shader.uniform_float("viewportSize", (float(region.width), float(region.height)))
                shader.uniform_float("lineWidth", 3.0)
            except Exception:
                shader = gpu.shader.from_builtin("UNIFORM_COLOR")
                shader.bind()
            shader.uniform_float("color", (1.0, 0.08, 0.62, 0.95))
            batch = batch_for_shader(shader, "LINES", {"pos": segs})
            batch.draw(shader)
            if hasattr(gpu.shader, "unbind"):
                gpu.shader.unbind()
        finally:
            gpu.state.depth_test_set(prev_depth)
            gpu.state.blend_set(prev_blend)
            if prev_lw is not None and hasattr(gpu.state, "line_width_set"):
                gpu.state.line_width_set(prev_lw)
    except Exception:
        pass


def _ensure_check_draw_handler() -> None:
    global _CHECK_DRAW_HANDLER
    if _CHECK_DRAW_HANDLER is not None:
        return
    try:
        _CHECK_DRAW_HANDLER = bpy.types.SpaceView3D.draw_handler_add(
            _draw_check_overlay, (), "WINDOW", "POST_VIEW"
        )
    except Exception:
        _CHECK_DRAW_HANDLER = None


def _remove_check_draw_handler() -> None:
    global _CHECK_DRAW_HANDLER, _ACTIVE_CHECK_OVERLAY
    _ACTIVE_CHECK_OVERLAY = None
    if _CHECK_DRAW_HANDLER is not None:
        try:
            bpy.types.SpaceView3D.draw_handler_remove(_CHECK_DRAW_HANDLER, "WINDOW")
        except Exception:
            pass
        _CHECK_DRAW_HANDLER = None


@persistent
def _on_load_pre(_dummy) -> None:
    global _ACTIVE_CHECK_OVERLAY
    _UNCERTAIN_BY_OBJ.clear()
    _ACTIVE_CHECK_OVERLAY = None


def _migrate_legacy_defaults() -> None:
    """Upgrade saved pre-v0.4 default raster_long_edge=768 to 1200 once per scene."""
    scenes = getattr(bpy.data, "scenes", None)
    if scenes is None:
        return
    for scene in scenes:
        props = getattr(scene, "cel_fill_gp", None)
        if props is None:
            continue
        if not props.is_property_set("schema_version"):
            if props.is_property_set("raster_long_edge") and int(props.raster_long_edge) == 768:
                props.raster_long_edge = 1200
            props.schema_version = 1


@persistent
def _on_load_post(_dummy) -> None:
    try:
        _migrate_legacy_defaults()
    except Exception:
        pass
    if not _st._C_TRIED:
        threading.Thread(target=_st._try_load_c_accel, daemon=True).start()


def _obj_key(context) -> tuple[str, str] | None:
    scene = getattr(context, "scene", None)
    obj = getattr(context, "active_object", None)
    if scene is None or obj is None or obj.type != "GREASEPENCIL":
        return None
    return (scene.name, obj.name)


class CelFillGPProperties(PropertyGroup):
    # StringProperty + layout.prop_search(..., obj.data, "layers") stores stable layer names.
    line_layer: StringProperty(name="Lines", default="")
    seed_layer: StringProperty(name="Seeds", default="Cel Fill Seeds")
    output_layer: StringProperty(name="Flats", default="Cel Fill Flats")
    barrier_layer: StringProperty(name="Barriers", default="Cel Fill Barriers")
    raster_long_edge: IntProperty(
        name="Resolution", default=1200, min=256, max=2048,
        description="Long-edge raster resolution used for trapped-ball gap closing and flow tracking",
    )
    max_gap_px: IntProperty(
        name="Gap", default=8, min=0, max=24,
        description="Maximum ink gap width bridged automatically at solve resolution",
    )
    ink_threshold: IntProperty(name="Ink", default=96, min=32, max=200)
    chroma_thresh: IntProperty(
        name="Chroma", default=42, min=12, max=220,
        description="Minimum RGB chroma threshold for red/blue/green anime shadow trace strokes",
    )
    absorb_kage_sen: BoolProperty(
        name="Colour lines", default=True,
        description="Treat red/blue/green anime shadow/highlight strokes as barriers and absorb them cleanly",
    )
    auto_shade_kage: BoolProperty(
        name="Shade from colour lines", default=True,
        description="Automatically derive shadow/highlight materials for unpainted colour-line pockets",
    )
    hide_kage_materials: BoolProperty(
        name="Clean line layer", default=True,
        description="Hide single-object coloured trace-line materials after absorption so only clean ink renders",
    )
    cel_shadow_enabled: BoolProperty(
        name="Shadow layer", default=False,
        description="Synthesize deterministic 2.5D multiply cel shadows on a dedicated GPv3 layer",
    )
    light_angle_deg: FloatProperty(name="Angle", default=-135.0, min=-180.0, max=180.0)
    shadow_width_px: FloatProperty(name="Width", default=12.0, min=2.0, max=48.0)
    shadow_opacity: FloatProperty(name="Opacity", default=0.42, min=0.05, max=1.0)
    simplify_eps: FloatProperty(
        name="Simplify", default=0.75, min=0.1, max=3.0,
        description="Ramer-Douglas-Peucker simplification tolerance for generated GPv3 fill polygons",
    )
    schema_version: IntProperty(name="Schema", default=0, options={"HIDDEN"})
    last_summary: StringProperty(name="Status", default="")


class CELFILL_OT_create_helper_layer(Operator):
    bl_idname = "cel_fill.create_helper_layer"
    bl_label = "Create Cel Fill Layer"
    bl_options = {"REGISTER", "UNDO"}

    layer_name: StringProperty(default="Cel Fill Seeds")

    def execute(self, context):
        obj = context.active_object
        if obj is None or obj.type != "GREASEPENCIL":
            self.report({"ERROR"}, "Select a Grease Pencil v3 object first.")
            return {"CANCELLED"}
        gp = obj.data
        props = context.scene.cel_fill_gp
        init_frame = context.scene.frame_current
        line_ly = gp.layers.get(props.line_layer) if props.line_layer else gp.layers.active
        if line_ly is not None and line_ly.frames:
            init_frame = min(int(f.frame_number) for f in line_ly.frames)

        ly = gp.layers.get(self.layer_name)
        if ly is None:
            ly = gp.layers.new(self.layer_name, set_active=True)
            ly.frames.new(init_frame)
        else:
            gp.layers.active = ly
            if self.layer_name == "Cel Fill Seeds" and hasattr(ly, "hide"):
                ly.hide = False
        if self.layer_name == "Cel Fill Seeds":
            props.seed_layer = ly.name
        elif self.layer_name == "Cel Fill Barriers":
            props.barrier_layer = ly.name
        props.last_summary = f"{ly.name} ready"
        self.report({"INFO"}, props.last_summary)
        return {"FINISHED"}


class CELFILL_OT_propagate(Operator):
    bl_idname = "cel_fill.propagate"
    bl_label = "Fill Shot"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = context.active_object
        if obj is None or obj.type != "GREASEPENCIL":
            self.report({"ERROR"}, "Select a Grease Pencil v3 object first.")
            return {"CANCELLED"}
        gp = obj.data
        props = context.scene.cel_fill_gp
        line_name = props.line_layer
        if not line_name and gp.layers.active is not None:
            line_name = gp.layers.active.name
            props.line_layer = line_name
        key = _obj_key(context)
        try:
            out = run_on_blender_object(
                bpy,
                obj,
                line_layer_name=line_name,
                seed_layer_name=props.seed_layer,
                output_layer_name=props.output_layer,
                barrier_layer_name=props.barrier_layer,
                raster_long_edge=props.raster_long_edge,
                max_gap_px=props.max_gap_px,
                ink_threshold=props.ink_threshold,
                chroma_thresh=props.chroma_thresh,
                absorb_kage_sen=props.absorb_kage_sen,
                auto_shade_kage=props.auto_shade_kage,
                hide_kage_materials=props.hide_kage_materials,
                cel_shadow_enabled=props.cel_shadow_enabled,
                light_angle_deg=props.light_angle_deg,
                shadow_width_px=props.shadow_width_px,
                shadow_opacity=props.shadow_opacity,
                simplify_eps=props.simplify_eps,
            )
            steps: list[tuple[int, int, int, int, list[list[tuple[float, float, float]]]]] = []
            for fnum, _mn, cnt in out.low_conf_frames:
                f_i = int(fnum)
                reg_entries = out.flagged_region_loops_3d.get(f_i, [])
                if reg_entries:
                    tot = len(reg_entries)
                    for s_idx, (rid, r_loops) in enumerate(reg_entries, start=1):
                        steps.append((f_i, int(rid), s_idx, tot, r_loops))
                else:
                    steps.append((f_i, -1, 1, int(cnt), out.flagged_loops_3d.get(f_i, [])))
            global _ACTIVE_CHECK_OVERLAY
            _ACTIVE_CHECK_OVERLAY = None
            if key is not None:
                _UNCERTAIN_BY_OBJ[key] = (steps, 0, dict(out.flagged_loops_3d))
            _tag_view3d_redraw()
            n_f = len(out.frame_numbers)
            props.last_summary = f"Filled {n_f} frame" if n_f == 1 else f"Filled {n_f} frames"
            self.report({"INFO"}, props.last_summary)
            return {"FINISHED"}
        except Exception as exc:
            props.last_summary = f"Error: {exc}"
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class CELFILL_OT_jump_uncertain(Operator):
    bl_idname = "cel_fill.jump_uncertain"
    bl_label = "Check Flag"

    def execute(self, context):
        key = _obj_key(context)
        if key is None or key not in _UNCERTAIN_BY_OBJ:
            self.report({"INFO"}, "No uncertain regions flagged for this object.")
            return {"CANCELLED"}
        steps, cur, loops_by_frame = _UNCERTAIN_BY_OBJ[key]
        if not steps:
            self.report({"INFO"}, "No uncertain regions flagged.")
            return {"CANCELLED"}
        fnum, _rid, step_idx, total, r_loops = steps[cur % len(steps)]
        _UNCERTAIN_BY_OBJ[key] = (steps, (cur + 1) % len(steps), loops_by_frame)
        context.scene.frame_set(fnum)
        global _ACTIVE_CHECK_OVERLAY
        _ACTIVE_CHECK_OVERLAY = (key[0], key[1], int(fnum), r_loops if r_loops else loops_by_frame.get(int(fnum), []))
        _ensure_check_draw_handler()
        _tag_view3d_redraw()
        props = context.scene.cel_fill_gp
        if total > 1:
            props.last_summary = f"Frame {fnum} · {step_idx}/{total} to check"
        else:
            props.last_summary = f"Frame {fnum} · {total} to check"
        self.report({"INFO"}, props.last_summary)
        return {"FINISHED"}


class CELFILL_PT_panel(Panel):
    bl_label = "Cel Fill"
    bl_idname = "CELFILL_PT_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Cel Fill"

    @classmethod
    def poll(cls, context):
        return context.active_object is not None and context.active_object.type == "GREASEPENCIL"

    def draw(self, context):
        layout = self.layout
        obj = context.active_object
        gp = obj.data
        props = context.scene.cel_fill_gp
        if props.last_summary:
            layout.label(text=props.last_summary)

        row = layout.row(align=True)
        op_s = row.operator("cel_fill.create_helper_layer", text="+ Seeds")
        op_s.layer_name = "Cel Fill Seeds"
        op_b = row.operator("cel_fill.create_helper_layer", text="+ Barriers")
        op_b.layer_name = "Cel Fill Barriers"

        box = layout.box()
        box.prop_search(props, "line_layer", gp, "layers")
        box.prop_search(props, "seed_layer", gp, "layers")
        box.prop(props, "output_layer")
        box.prop_search(props, "barrier_layer", gp, "layers")

        key = _obj_key(context)
        n_unc = len(_UNCERTAIN_BY_OBJ[key][0]) if (key is not None and key in _UNCERTAIN_BY_OBJ) else 0
        act = layout.row(align=True)
        act.scale_y = 1.3
        act.operator("cel_fill.propagate", text="Fill shot")
        if n_unc > 0:
            act.operator("cel_fill.jump_uncertain", text=f"Check {n_unc}")

        box2 = layout.box()
        box2.label(text="Lines")
        box2.prop(props, "max_gap_px")
        box2.prop(props, "ink_threshold")
        box2.prop(props, "raster_long_edge")
        box2.prop(props, "simplify_eps")
        box2.prop(props, "absorb_kage_sen")
        if props.absorb_kage_sen:
            box2.prop(props, "chroma_thresh")
            box2.prop(props, "auto_shade_kage")
            box2.prop(props, "hide_kage_materials")

        box3 = layout.box()
        box3.label(text="Shadows")
        box3.prop(props, "cel_shadow_enabled")
        if props.cel_shadow_enabled:
            box3.prop(props, "light_angle_deg")
            box3.prop(props, "shadow_width_px")
            box3.prop(props, "shadow_opacity")


_CLASSES = (
    CelFillGPProperties,
    CELFILL_OT_create_helper_layer,
    CELFILL_OT_propagate,
    CELFILL_OT_jump_uncertain,
    CELFILL_PT_panel,
)


def register():
    for cls in _CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.cel_fill_gp = bpy.props.PointerProperty(type=CelFillGPProperties)
    if _on_load_pre not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_on_load_pre)
    if _on_load_post not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_on_load_post)
    try:
        _migrate_legacy_defaults()
    except Exception:
        pass
    if not _st._C_TRIED:
        threading.Thread(target=_st._try_load_c_accel, daemon=True).start()


def unregister():
    _UNCERTAIN_BY_OBJ.clear()
    _remove_check_draw_handler()
    if _on_load_pre in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_on_load_pre)
    if _on_load_post in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_on_load_post)
    if hasattr(bpy.types.Scene, "cel_fill_gp"):
        del bpy.types.Scene.cel_fill_gp
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
