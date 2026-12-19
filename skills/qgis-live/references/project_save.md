# Save, snapshot, restore

## Save the project

```python
print(save_project_safe())                      # current file name; raises if the project is unsaved
print(save_project_safe("<folder>/work.qgz"))   # Save As
```

Never call `iface.actionSaveProject().trigger()`: it can open a modal dialog and stall the run.

## Snapshots

- Risky code gets an automatic `.qgz` snapshot before it runs. The client prints `[Project snapshot before this run] <path>`.
- No snapshot is taken while a layer has an open edit buffer (the run output warns).
- Restore:

```python
print(restore_snapshot())              # latest snapshot -> (True, "Project state restored from snapshot.")
print(restore_snapshot("<folder>/qgis_code_snap_xxx.qgz"))
```

- From the shell, `--auto-restore` restores the snapshot when the run fails.
- Snapshots restore the project, not data files you wrote or edited.

## Persistence rules

- New vector memory layers are written to `<project>_ai_layers.gpkg` after the run and repointed to it; names with clashes get a suffix.
- Temporary raster layers are not persisted. Export before the run ends:

```python
from qgis.core import QgsRasterFileWriter, QgsRasterPipe

rl = layer("temp_raster")
writer = QgsRasterFileWriter("<folder>/out.tif")
pipe = QgsRasterPipe()
pipe.set(rl.dataProvider().clone())
err = writer.writeRaster(pipe, rl.width(), rl.height(), rl.extent(), rl.crs(), project.transformContext())
print(err)  # 0 = NoError
```

  Or write the algorithm output directly to a `.tif` path.
- After changes, tell the user the project is unsaved unless you saved it.

## Renaming a layer's data file
Windows cannot rename a file that an open layer uses.
1. Copy the file to the new name (for a shapefile copy `.shp .shx .dbf .prj .cpg`; for a GeoPackage the single file).
2. `repoint_layer(name, "<new path>")`; check the printed `valid=True`.
3. `save_project_safe()` (ask the user first).
4. Move the old file aside (do not delete it) once nothing refers to it.
