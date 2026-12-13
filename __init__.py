def classFactory(iface):
    from .plugin import QgisCodePlugin
    return QgisCodePlugin(iface)
