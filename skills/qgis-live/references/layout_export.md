# Layout snippets

## Preview and export

```python
print(preview_layout("Map A4", dpi=100, max_width=900))  # PNG path; open it afterwards
print(export_layout("Map A4", r"<folder>/map.pdf", dpi=300))  # .pdf -> PDF, else image
```

- `name=None` uses the first print layout. A missing name raises with the available names.
- Use a path the user named; do not overwrite existing files without asking.

## List layouts

```python
print([lt.name() for lt in project.layoutManager().printLayouts()])
```

## Link legend and scalebar to the map

```python
from qgis.core import QgsLayoutItemLegend, QgsLayoutItemMap, QgsLayoutItemScaleBar

lt = project.layoutManager().layoutByName("Map A4")
map_item = next(i for i in lt.items() if isinstance(i, QgsLayoutItemMap))
for item in lt.items():
    if isinstance(item, (QgsLayoutItemLegend, QgsLayoutItemScaleBar)):
        item.setLinkedMap(map_item)
```
