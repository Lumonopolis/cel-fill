from __future__ import annotations

try:
    from krita import DockWidgetFactory, DockWidgetFactoryBase, Krita

    from .docker import CelFillDocker
    from .extension import CelFillExtension

    _app = Krita.instance()
    _app.addExtension(CelFillExtension(_app))
    _dock_right = getattr(DockWidgetFactoryBase, "DockRight", None)
    if _dock_right is None and hasattr(DockWidgetFactoryBase, "DockPosition"):
        _dock_right = DockWidgetFactoryBase.DockPosition.DockRight
    _app.addDockWidgetFactory(DockWidgetFactory("cel_fill_docker", _dock_right, CelFillDocker))
except ImportError:
    # Allows pure-Python headless unit testing outside Krita's embedded interpreter.
    pass
