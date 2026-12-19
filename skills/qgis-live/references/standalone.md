# Standalone use

Use the helpers without an open QGIS window, from QGIS's own Python (`python-qgis` or `python-qgis-ltr`), on a project file.

```python
import sys
sys.path.insert(0, "<plugins dir>")  # the folder that contains qgis_code
from qgis.core import QgsApplication
app = QgsApplication([], False)
app.initQgis()
from qgis_code.core.standalone import open_project, helpers
project = open_project("project.qgz")
helpers.summary()
helpers.export_layout("Layout 1", "out.png")
```

- Available: `summary`, `layer`, `alg_info`, `run_async`, `task_status`, `export_layout`, `preview_layout`, `style_categorized`, `style_graduated`, `save_project_safe`, `take_snapshot`, `restore_snapshot`, `utm_epsg`, `cleanup`.
- Canvas-only helpers raise a clear error. Do not use this on a project that an open QGIS window is editing.
- Loading a project with web tile layers (XYZ) can wait a long time. To only check a project, read the `.qgs` XML (`.qgz` is a zip) or load it with the skip-bad-layers flag instead of `QgsProject.read` on the whole project.
