# PyQGIS pitfalls

## Imports and enums
- Import Qt from `qgis.PyQt`, never `PyQt5` / `PyQt6`.
- Use scoped enums: `Qt.ItemDataRole.UserRole`, `Qgis.MessageLevel.Info`.
- Import needed classes at the top of every run; the namespace is fresh each time.

## C++ ownership
Keep returned C++ objects in variables before chaining, or the owner may be garbage-collected.

```python
renderer = lyr.renderer()
symbol = renderer.symbol()
symbol.setColor(QColor("#c00000"))
```

Not `lyr.renderer().symbol().setColor(...)` for long chains or objects you keep using.

## Symbology refresh
After changing a renderer or symbol, run all three:

```python
lyr.emitStyleChanged()
lyr.triggerRepaint()
iface.layerTreeView().refreshLayerSymbology(lyr.id())
```

`style_categorized` and `style_graduated` already refresh.

## Layer tree
- Add basemaps at the bottom: `project.addMapLayer(lyr, False)` then `project.layerTreeRoot().insertLayer(-1, lyr)`.
- Percent-encode `&` in XYZ URLs.
- Link legends and scalebars with `setLinkedMap(map_item)`.

## Metric CRS
Check `lyr.crs().isGeographic()` (or EPSG:3857) before buffer, distance, or area. Reproject to UTM (`prepare_metric_layer`) or use ellipsoidal measures. Do not pass degrees as meters.

## Verify after changes
Check `isValid()`, `featureCount()`, and geometry validity. Retry at most twice, then report.

## Do not
- Open modal dialogs, block the event loop, or call `sys.exit()`.
- Pass a Python list to `QgsSpatialIndex([...])`; pass a feature iterator or call `addFeature()`.
- Print whole attribute tables.
