# Processing snippets

## Look up parameters first

```python
print(alg_info("native:buffer"))
```

## Check and fix the CRS before metric work

```python
lyr = layer("faults")
print(processing.run("qgis_code:validate_layer", {"INPUT": lyr})["REPORT"])  # JSON: CRS, NULL/empty/invalid geometry
res = processing.run("qgis_code:prepare_metric_layer", {
    "INPUT": lyr, "TARGET_CRS": None, "FIX_GEOMETRIES": True,
    "OUTPUT": "<folder>/faults_utm.gpkg",
})
print(res["OUTPUT"])
```

`TARGET_CRS=None` picks an automatic UTM zone. To choose one yourself:

```python
from qgis.core import QgsCoordinateReferenceSystem
c = layer("faults").extent().center()  # use a geographic layer
print(utm_epsg(c.x(), c.y()))          # e.g. 32653
crs = QgsCoordinateReferenceSystem(f"EPSG:{utm_epsg(c.x(), c.y())}")
```

## Project state as JSON

```python
print(processing.run("qgis_code:project_state", {})["STATE"])
```

## Long job in the background

```python
tid = run_async("native:buffer", {
    "INPUT": layer("roads"), "DISTANCE": 100, "OUTPUT": "<folder>/roads_buf.gpkg",
}, description="road buffer")
print(tid)
```

Then, from the shell: `qgis_remote.py --wait <tid> --timeout 600`. Exit `0` = finished ok, `1` = failed or unknown, `3` = wait timed out. The result layer is added to the project; `task_status(tid)` returns `{id, state, text}` inside QGIS.

## Download a file

```python
processing.run("qgis_code:download_file", {"URL": "https://example.org/a.zip", "OUTPUT": "<folder>/a.zip"})
```

Blocked in safe mode.
