# Styling snippets

Each block is one stdin run. Add `--preview` to see the result.

## Categorized and graduated

```python
style_categorized("geology", "unit_name", palette="Spectral")
lyr = layer("samples")
style_graduated(lyr, "sio2", classes=5, mode="jenks", ramp="Viridis")
print(lyr.renderer().type())
```

- `mode`: `quantile`, `equal_interval` (`equal`), `jenks` (`natural_breaks`), `stddev`, `pretty`.
- `palette` / `ramp` are names in the default style (e.g. `Spectral`, `Viridis`); unknown names fall back to hue steps or a blue ramp.
- Both helpers refresh the layer tree; no extra refresh call is needed.

## Single symbol

```python
from qgis.core import QgsFillSymbol
from qgis.PyQt.QtGui import QColor

lyr = layer("study_area")
symbol = QgsFillSymbol.createSimple({"color": "255,255,255,0", "outline_color": "#c00000", "outline_width": "0.6"})
lyr.renderer().setSymbol(symbol)
lyr.triggerRepaint()
iface.layerTreeView().refreshLayerSymbology(lyr.id())
```

## Basemap at the bottom

```python
from qgis.core import QgsRasterLayer

uri = "type=xyz&url=https://tile.openstreetmap.org/%7Bz%7D/%7Bx%7D/%7By%7D.png&zmax=19&zmin=0"
base = QgsRasterLayer(uri, "OSM", "wms")
project.addMapLayer(base, False)
project.layerTreeRoot().insertLayer(-1, base)
print(base.isValid())
```

Percent-encode `&` inside the tile URL itself (`%26`).
