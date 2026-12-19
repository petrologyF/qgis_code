"""GeoPackage persistence and temporary-layer migration helpers."""
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from qgis.core import (
    QgsFields,
    QgsProcessingUtils,
    QgsRasterLayer,
    QgsVectorFileWriter,
    QgsVectorLayer,
)

from .logging_util import log_warning


def _safe_name(text):
    cleaned = "".join(c if c.isalnum() or c in "-_" else "_" for c in text).strip("_")
    return cleaned or "layer"


def _gpkg_layer_names(path):
    if not Path(path).is_file():
        return set()
    try:
        with closing(sqlite3.connect(str(path))) as conn:
            return {r[0] for r in conn.execute("SELECT table_name FROM gpkg_contents")}
    except sqlite3.Error as exc:
        log_warning(f"Failed to read GeoPackage contents from {path}: {exc}")
        return set()


def _capture_layer_metadata(lyr):
    expr_origin = getattr(getattr(QgsFields, "FieldOrigin", QgsFields), "Expression", None)
    expr_fields = []
    if expr_origin is not None and hasattr(lyr, "expressionField"):
        fields = lyr.fields()
        for idx in range(fields.count()):
            if fields.fieldOrigin(idx) == expr_origin:
                expr_fields.append((lyr.expressionField(idx), fields.field(idx)))
    return {
        "renderer": lyr.renderer().clone() if lyr.renderer() is not None else None,
        "labeling": lyr.labeling().clone() if lyr.labeling() is not None else None,
        "labels_on": lyr.labelsEnabled(),
        "edit_form": lyr.editFormConfig(),
        "joins": list(lyr.vectorJoins()),
        "expr_fields": expr_fields,
    }


def _restore_layer_metadata(lyr, meta):
    if meta["renderer"] is not None:
        lyr.setRenderer(meta["renderer"])
    if meta["labeling"] is not None:
        lyr.setLabeling(meta["labeling"])
        lyr.setLabelsEnabled(meta["labels_on"])
    lyr.setEditFormConfig(meta["edit_form"])
    for join in meta["joins"]:
        lyr.addJoin(join)
    for expr, fld in meta["expr_fields"]:
        lyr.addExpressionField(expr, fld)


def _unique_gpkg_table(gpkg, name):
    existing_ci = {n.casefold() for n in _gpkg_layer_names(gpkg)}
    table = base = _safe_name(name)
    counter = 2
    while table.casefold() in existing_ci:
        table = f"{base}_{counter}"
        counter += 1
    return table


def _write_gpkg_layer(lyr, gpkg, table, transform_context, overwrite_file=False):
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = table
    options.fileEncoding = "UTF-8"
    if overwrite_file and not gpkg.is_file():
        options.actionOnExistingFile = QgsVectorFileWriter.CreateOrOverwriteFile
    else:
        options.actionOnExistingFile = QgsVectorFileWriter.CreateOrOverwriteLayer
    return QgsVectorFileWriter.writeAsVectorFormatV3(lyr, str(gpkg), transform_context, options)


def persist_temporary_layers(project, known_ids, fallback_dir, errors=None):
    """Write new in-memory vector layers to a GeoPackage and re-point them at it.

    Temporary (memory) layers vanish when the project closes. The GeoPackage sits next to the
    saved project (or in ``fallback_dir`` for an unsaved project). Style and layer id are kept.

    Returns:
        list[tuple[str, str]]: (layer name, GeoPackage path) for each persisted layer.
    """
    project_file = project.fileName()
    if project_file:
        gpkg = Path(project_file).with_name(f"{Path(project_file).stem}_ai_layers.gpkg")
    else:
        gpkg = Path(fallback_dir) / "unsaved_project_ai_layers.gpkg"
    persisted = []
    for lid, lyr in list(project.mapLayers().items()):
        if lid in known_ids or not isinstance(lyr, QgsVectorLayer) or lyr.providerType() != "memory":
            continue
        gpkg.parent.mkdir(parents=True, exist_ok=True)
        table = _unique_gpkg_table(gpkg, lyr.name())
        result = _write_gpkg_layer(lyr, gpkg, table, project.transformContext(), overwrite_file=True)
        if result[0] != QgsVectorFileWriter.NoError:
            if errors is not None:
                errors.append(f"{lyr.name()}: {result[1] or 'GeoPackage export failed'}")
            continue
        meta = _capture_layer_metadata(lyr)
        name = lyr.name()
        orig_source = lyr.source()
        orig_provider = lyr.providerType()
        lyr.setDataSource(f"{gpkg}|layername={table}", name, "ogr")
        if not lyr.isValid():
            lyr.setDataSource(orig_source, name, orig_provider)
            if errors is not None:
                errors.append(f"{name}: persisted GeoPackage layer failed to reload")
            continue
        _restore_layer_metadata(lyr, meta)
        lyr.triggerRepaint()
        persisted.append((name, str(gpkg)))
    return persisted


def find_temp_rasters(project, known_ids):
    """Return names of newly added temporary raster layers."""
    temp_roots = []
    for folder in (QgsProcessingUtils.tempFolder(), tempfile.gettempdir()):
        if folder:
            try:
                temp_roots.append(Path(folder).resolve())
            except OSError as exc:
                log_warning(f"Failed to resolve temp folder {folder}: {exc}")
    names = []
    for lid, lyr in project.mapLayers().items():
        if lid in known_ids or not isinstance(lyr, QgsRasterLayer):
            continue
        prov = lyr.providerType() if hasattr(lyr, "providerType") else ""
        if prov == "memory":
            names.append(lyr.name())
            continue
        if prov == "gdal":
            src = (lyr.source() or "").split("|")[0]
            try:
                src_path = Path(src).resolve()
            except OSError:
                continue  # ignore virtual/unresolvable GDAL source strings
            if any(root == src_path or root in src_path.parents for root in temp_roots):
                names.append(lyr.name())
    return names


def migrate_temp_gpkgs_on_save(project, layer_dir):
    """Migrate unsaved-project GeoPackage layers next to the newly saved project file."""
    project_file = project.fileName()
    if not project_file:
        return False
    target_gpkg = Path(project_file).with_name(f"{Path(project_file).stem}_ai_layers.gpkg")
    temp_gpkgs = {
        (Path(layer_dir) / "unsaved_project_ai_layers.gpkg").resolve(),
        (Path(QgsProcessingUtils.tempFolder()) / "unsaved_project_ai_layers.gpkg").resolve(),
    }
    migrated = False
    copied_source = None
    for lyr in list(project.mapLayers().values()):
        if not isinstance(lyr, QgsVectorLayer) or lyr.providerType() != "ogr":
            continue
        src = lyr.source()
        gpkg_part, _, rest = src.partition("|")
        try:
            src_path = Path(gpkg_part).resolve()
        except OSError:
            continue  # ignore non-filesystem OGR sources
        if src_path not in temp_gpkgs or not src_path.is_file():
            continue
        target_gpkg.parent.mkdir(parents=True, exist_ok=True)
        meta = _capture_layer_metadata(lyr)
        name = lyr.name()
        table = next((p[len("layername="):] for p in rest.split("|") if p.startswith("layername=")), None)
        if not target_gpkg.exists():
            shutil.copy2(src_path, target_gpkg)
            copied_source = src_path
            new_source = f"{target_gpkg}|layername={table}" if table else str(target_gpkg)
            lyr.setDataSource(new_source, name, "ogr")
        elif src_path == copied_source and (not table or table in _gpkg_layer_names(target_gpkg)):
            new_source = f"{target_gpkg}|layername={table}" if table else str(target_gpkg)
            lyr.setDataSource(new_source, name, "ogr")
        else:
            table = _unique_gpkg_table(target_gpkg, name)
            res = _write_gpkg_layer(lyr, target_gpkg, table, project.transformContext())
            if res[0] != QgsVectorFileWriter.NoError:
                log_warning(f"Failed to migrate layer '{name}' to {target_gpkg}: {res[1]}")
                continue
            lyr.setDataSource(f"{target_gpkg}|layername={table}", name, "ogr")
        if not lyr.isValid():
            lyr.setDataSource(src, name, "ogr")
            log_warning(f"Migrated layer '{name}' failed to reload from {target_gpkg}")
            continue
        _restore_layer_metadata(lyr, meta)
        migrated = True
    return migrated
