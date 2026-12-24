from .extension import CelFillExtension

try:
    from krita import Krita

    Krita.instance().addExtension(CelFillExtension(Krita.instance()))
except ImportError:
    pass
