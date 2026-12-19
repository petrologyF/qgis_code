"""Execute generated PyQGIS code on the QGIS GUI thread and capture stdout/errors."""
import difflib
import io
import os
import shutil
import tempfile
import time
import traceback
import weakref
from contextlib import closing, redirect_stdout

import processing
import qgis
import qgis.core as qgis_core
from pathlib import Path

from qgis.core import (
    QgsApplication,
    QgsCategorizedSymbolRenderer,
    QgsFields,
    QgsGraduatedSymbolRenderer,
    QgsGradientColorRamp,
    QgsLayoutExporter,
    QgsProcessingAlgRunnerTask,
    QgsProcessingContext,
    QgsProcessingFeedback,
    QgsProcessingUtils,
    QgsProject,
    QgsRasterLayer,
    QgsRendererCategory,
    QgsStyle,
    QgsSymbol,
    QgsVectorFileWriter,
    QgsVectorLayer,
    QgsWkbTypes,
)
from qgis.PyQt import QtCore, QtGui

from .geoutil import utm_epsg
from .processing_provider import collect_layer_info
from .safety import classify_code_risk, enrich_traceback, preflight_check, scrub_secrets
from .tasks import TaskTracker
from .timeout import DEFAULT_TIMEOUT_SEC, Deadline, ExecutionTimeout, TimedProcessing

_MAX_OUTPUT_CHARS = 16_000
_COUNTABLE_PROVIDERS = {"ogr", "memory", "delimitedtext", "spatialite", "virtual"}
_TEMP_PREFIXES = ("qgis_code_preview_", "qgis_code_layout_", "qgis_code_snap_")


def _cap_output(text):
    if len(text) <= _MAX_OUTPUT_CHARS:
        return text
    omitted = len(text) - _MAX_OUTPUT_CHARS
    marker = f"\n... [truncated {omitted} chars] ...\n"
    budget = _MAX_OUTPUT_CHARS - len(marker)
    if budget <= 0:
        return text[:_MAX_OUTPUT_CHARS]
    head = budget // 2
    tail = budget - head
    return text[:head] + marker + text[-tail:]


def _snapshot_layers(project):
    snap = {}
    for lid, lyr in project.mapLayers().items():
        prov = lyr.providerType() if hasattr(lyr, "providerType") else ""
        count = lyr.featureCount() if hasattr(lyr, "featureCount") and prov in _COUNTABLE_PROVIDERS else None
        renderer = lyr.renderer() if hasattr(lyr, "renderer") else None
        renderer_dump = renderer.dump() if renderer is not None and hasattr(renderer, "dump") else ""
        labels_on = lyr.labelsEnabled() if hasattr(lyr, "labelsEnabled") else False
        snap[lid] = (lyr.name(), count, lyr.crs().authid() if lyr.crs().isValid() else "", renderer_dump, labels_on)
    return snap


def _format_diff(before, after):
    added = [after[k][0] for k in after if k not in before]
    removed = [before[k][0] for k in before if k not in after]
    changed = [
        after[k][0]
        for k in after
        if k in before and after[k] != before[k]
    ]
    parts = []
    if added:
        parts.append("added: " + ", ".join(added))
    if removed:
        parts.append("removed: " + ", ".join(removed))
    if changed:
        parts.append("modified: " + ", ".join(changed))
    return "[Project diff] " + "; ".join(parts) if parts else ""


def _shrink_image(path, max_width):
    """Scale the PNG at ``path`` down in place if it is wider than ``max_width``."""
    image = QtGui.QImage(path)
    if image.width() <= max_width:
        return
    smooth = QtCore.Qt.TransformationMode.SmoothTransformation
    image.scaledToWidth(max_width, smooth).save(path, "PNG")


def _resize_image(path, width=None, height=None):
    """Resize the PNG at ``path`` in place to honor explicit width/height."""
    image = QtGui.QImage(path)
    if image.isNull():
        return
    smooth = QtCore.Qt.TransformationMode.SmoothTransformation
    if width is not None and height is not None:
        aspect = QtCore.Qt.AspectRatioMode.IgnoreAspectRatio
        image = image.scaled(int(width), int(height), aspect, smooth)
    elif width is not None:
        image = image.scaledToWidth(int(width), smooth)
    elif height is not None:
        image = image.scaledToHeight(int(height), smooth)
    image.save(path, "PNG")


def _describe_vector_fields(layer, max_fields):
    names = [field.name() for field in layer.fields()]
    hidden_count = len(names) - max_fields
    suffix = f",+{hidden_count}" if hidden_count > 0 else ""
    return "fields=" + ",".join(names[:max_fields]) + suffix


def _describe_extent(layer):
    e = layer.extent()
    if e is None or e.isNull() or e.isEmpty():
        return ""
    return f"extent={e.xMinimum():.7g},{e.yMinimum():.7g},{e.xMaximum():.7g},{e.yMaximum():.7g}"


def _describe_layer(node, max_fields, compact=False):
    """Return one summary line for a layer tree node."""
    layer = node.layer()
    if layer is None:
        return f"{node.name()} | missing"

    parts = [layer.name()]
    if isinstance(layer, QgsVectorLayer):
        parts.append(QgsWkbTypes.displayString(layer.wkbType()))
        if layer.providerType() in _COUNTABLE_PROVIDERS:
            parts.append(f"n={layer.featureCount()}")
        if not compact:
            parts.append(_describe_vector_fields(layer, max_fields))
    else:
        parts.append(type(layer).__name__.replace("Qgs", "").replace("Layer", ""))
    parts.append(layer.crs().authid())

    if not compact:
        prov = layer.providerType() if hasattr(layer, "providerType") else ""
        if prov:
            parts.append(f"provider={prov}")
        src = layer.source() if hasattr(layer, "source") else ""
        if src:
            parts.append(f"source={src}")
        if hasattr(layer, "isEditable") and layer.isEditable():
            parts.append("editable")
        if hasattr(layer, "subsetString"):
            subset = layer.subsetString()
            if subset:
                parts.append(f"subset={subset}")
        is_web_tiles = prov == "wms"  # covers the world, so its extent says nothing
        if not is_web_tiles:
            ext = _describe_extent(layer)
            if ext:
                parts.append(ext)
    if not node.isVisible():
        parts.append("hidden")
    return " | ".join(parts)


def _safe_name(text):
    cleaned = "".join(c if c.isalnum() or c in "-_" else "_" for c in text).strip("_")
    return cleaned or "layer"


def _gpkg_layer_names(path):
    import sqlite3

    if not Path(path).is_file():
        return set()
    try:
        with closing(sqlite3.connect(str(path))) as conn:
            return {r[0] for r in conn.execute("SELECT table_name FROM gpkg_contents")}
    except sqlite3.Error:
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
        options = QgsVectorFileWriter.SaveVectorOptions()
        options.driverName = "GPKG"
        options.layerName = table
        options.fileEncoding = "UTF-8"
        options.actionOnExistingFile = (
            QgsVectorFileWriter.CreateOrOverwriteLayer if gpkg.is_file() else QgsVectorFileWriter.CreateOrOverwriteFile
        )
        result = QgsVectorFileWriter.writeAsVectorFormatV3(lyr, str(gpkg), project.transformContext(), options)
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


def _find_temp_rasters(project, known_ids):
    """Return names of newly added temporary raster layers."""
    temp_roots = []
    for folder in (QgsProcessingUtils.tempFolder(), tempfile.gettempdir()):
        if folder:
            try:
                temp_roots.append(Path(folder).resolve())
            except OSError:
                pass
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
                continue
            if any(root == src_path or root in src_path.parents for root in temp_roots):
                names.append(lyr.name())
    return names


def cleanup_temp_files(max_age_sec=86400, temp_dir=None):
    """Delete stale qgis_code_* temporary files older than ``max_age_sec``."""
    base = Path(temp_dir or QgsProcessingUtils.tempFolder())
    if not base.is_dir():
        return 0
    cutoff = time.time() - max_age_sec
    removed = 0
    for entry in base.iterdir():
        if not entry.is_file() or not entry.name.startswith(_TEMP_PREFIXES):
            continue
        try:
            if entry.stat().st_mtime < cutoff:
                entry.unlink()
                removed += 1
        except OSError:
            pass
    return removed


class QgisRuntime:
    def __init__(self, iface, knowledge=None, layer_dir=None):
        self.iface = iface
        self.knowledge = knowledge
        self.layer_dir = layer_dir or Path(QgsProcessingUtils.tempFolder())
        self.timeout = DEFAULT_TIMEOUT_SEC  # seconds; 0 disables
        self.tasks = TaskTracker()
        self._live_tasks = {}
        self._temp_files = []
        self._saving_migrated = False
        cleanup_temp_files()
        weak_self = weakref.ref(self)
        QgsProject.instance().projectSaved.connect(lambda: (r := weak_self()) and r._on_project_saved())

    def cleanup(self):
        for path in self._temp_files:
            try:
                os.remove(path)
            except OSError:
                pass
        self._temp_files.clear()

    def _on_project_saved(self):
        if self._saving_migrated:
            return
        project = QgsProject.instance()
        project_file = project.fileName()
        if not project_file:
            return
        target_gpkg = Path(project_file).with_name(f"{Path(project_file).stem}_ai_layers.gpkg")
        temp_gpkgs = {
            (Path(self.layer_dir) / "unsaved_project_ai_layers.gpkg").resolve(),
            (Path(QgsProcessingUtils.tempFolder()) / "unsaved_project_ai_layers.gpkg").resolve(),
        }
        migrated = False
        for lyr in list(project.mapLayers().values()):
            if not isinstance(lyr, QgsVectorLayer) or lyr.providerType() != "ogr":
                continue
            src = lyr.source()
            gpkg_part, _, rest = src.partition("|")
            try:
                src_path = Path(gpkg_part).resolve()
            except OSError:
                continue
            if src_path not in temp_gpkgs or not src_path.is_file():
                continue
            target_gpkg.parent.mkdir(parents=True, exist_ok=True)
            meta = _capture_layer_metadata(lyr)
            name = lyr.name()
            orig_source = src
            table = None
            for part in rest.split("|"):
                if part.startswith("layername="):
                    table = part[len("layername="):]
                    break
            if not target_gpkg.exists():
                shutil.copy2(src_path, target_gpkg)
                new_source = f"{target_gpkg}|layername={table}" if table else str(target_gpkg)
                lyr.setDataSource(new_source, name, "ogr")
            else:
                table = _unique_gpkg_table(target_gpkg, name)
                options = QgsVectorFileWriter.SaveVectorOptions()
                options.driverName = "GPKG"
                options.layerName = table
                options.fileEncoding = "UTF-8"
                options.actionOnExistingFile = QgsVectorFileWriter.CreateOrOverwriteLayer
                res = QgsVectorFileWriter.writeAsVectorFormatV3(lyr, str(target_gpkg), project.transformContext(), options)
                if res[0] != QgsVectorFileWriter.NoError:
                    continue
                lyr.setDataSource(f"{target_gpkg}|layername={table}", name, "ogr")
            if not lyr.isValid():
                lyr.setDataSource(orig_source, name, "ogr")
                continue
            _restore_layer_metadata(lyr, meta)
            migrated = True
        if migrated:
            self._saving_migrated = True
            try:
                project.write()
            finally:
                self._saving_migrated = False

    def preview_canvas(self, width=None, height=None, max_width=None):
        """Save the current map canvas to a temporary PNG and return its path.

        ``width``/``height`` resize the output image; ``max_width`` shrinks a wider image.
        """
        canvas = self._canvas()
        if canvas is None:
            raise RuntimeError("No map canvas is available.")
        fd, path = tempfile.mkstemp(prefix="qgis_code_preview_", suffix=".png", dir=QgsProcessingUtils.tempFolder())
        os.close(fd)
        self._temp_files.append(path)
        canvas.saveAsImage(path)
        if width is not None or height is not None:
            _resize_image(path, width=width, height=height)
        if max_width:
            _shrink_image(path, max_width)
        return path

    def summary(self, max_fields=8, compact=False, layer=None):
        """Print the project in a few lines, or detailed metadata for one ``layer``."""
        project = QgsProject.instance()
        if layer is not None:
            lyr = self.resolve_layer(layer)
            root = project.layerTreeRoot()
            node = root.findLayer(lyr.id()) if root is not None else None
            info = collect_layer_info(lyr, node=node, max_fields=max_fields)
            info["editable"] = bool(lyr.isEditable()) if hasattr(lyr, "isEditable") else False
            info["subset_string"] = lyr.subsetString() if hasattr(lyr, "subsetString") else ""
            lines = [
                f"layer={info['name']} id={info['id']}",
                f"type={info['type']} provider={info['provider']} crs={info['crs'] or '(none)'}",
                f"source={info['source']}",
                f"editable={info['editable']} visible={info['visible']}",
            ]
            if info.get("geometry"):
                count = info.get("feature_count")
                count_str = f" n={count}" if count is not None else ""
                lines.append(f"geometry={info['geometry']}{count_str}")
            if info["subset_string"]:
                lines.append(f"subset={info['subset_string']}")
            if info.get("extent"):
                lines.append("extent=" + ",".join(str(v) for v in info["extent"]))
            if info.get("fields"):
                extra = f" (+{info['fields_truncated']} more)" if info.get("fields_truncated") else ""
                lines.append("fields=" + ", ".join(info["fields"]) + extra)
            print("\n".join(lines))
            return
        unsaved = " unsaved-changes" if project.isDirty() else ""
        print(f"project={project.fileName() or '(unsaved)'} crs={project.crs().authid()}{unsaved}")
        for node in project.layerTreeRoot().findLayers():
            print("- " + _describe_layer(node, max_fields, compact=compact))

    def preview_layout(self, name=None, page=0, dpi=150, max_width=None):
        """Export a print layout page to a temporary PNG and return its path."""
        mgr = QgsProject.instance().layoutManager()
        layouts = mgr.printLayouts() if mgr is not None else []
        if not layouts:
            raise ValueError("No print layouts exist in the current project.")
        layout = mgr.layoutByName(name) if name else layouts[0]
        if layout is None:
            names = [lt.name() for lt in layouts]
            raise ValueError(f"Layout '{name}' not found. Available: {names}")
        fd, path = tempfile.mkstemp(prefix="qgis_code_layout_", suffix=".png", dir=QgsProcessingUtils.tempFolder())
        os.close(fd)
        try:
            exporter = QgsLayoutExporter(layout)
            img = exporter.renderPageToImage(page, dpi=dpi)
            if img.isNull() or not img.save(path, "PNG"):
                raise RuntimeError(f"Failed to render layout '{layout.name()}' page {page}.")
            if max_width:
                _shrink_image(path, max_width)
        except Exception:
            try:
                os.remove(path)
            except OSError:
                pass
            raise
        self._temp_files.append(path)
        return path

    def resolve_layer(self, name_or_id):
        """Resolve a layer by ID, exact name, or case-insensitive name."""
        project = QgsProject.instance()
        by_id = project.mapLayer(name_or_id)
        if by_id is not None:
            return by_id
        exact = project.mapLayersByName(name_or_id)
        if len(exact) == 1:
            return exact[0]
        if len(exact) > 1:
            ids = ", ".join(f"{l.name()} ({l.id()})" for l in exact)
            raise ValueError(f"Ambiguous layer name '{name_or_id}'; pass ID instead: {ids}")
        lowered = name_or_id.casefold()
        ci = [l for l in project.mapLayers().values() if l.name().casefold() == lowered]
        if len(ci) == 1:
            return ci[0]
        if len(ci) > 1:
            ids = ", ".join(f"{l.name()} ({l.id()})" for l in ci)
            raise ValueError(f"Ambiguous layer name '{name_or_id}'; pass ID instead: {ids}")
        names = [l.name() for l in project.mapLayers().values()]
        close = difflib.get_close_matches(name_or_id, names, n=3, cutoff=0.4)
        hint = f" Did you mean: {', '.join(close)}?" if close else ""
        raise KeyError(f"Layer '{name_or_id}' not found.{hint}")

    def resolve_plugin(self, name):
        """Return an active QGIS plugin instance from qgis.utils.plugins by name."""
        import qgis.utils

        plugins = getattr(qgis.utils, "plugins", None) or {}
        if name in plugins:
            return plugins[name]
        lowered = str(name).casefold()
        for key, inst in plugins.items():
            if key.casefold() == lowered:
                return inst
        active = ", ".join(sorted(plugins)) or "none"
        raise KeyError(f"Plugin '{name}' is not active. Active plugins: {active}")

    def run_async(self, alg_id, params, description=None):
        """Run a Processing algorithm in a background QgsTask and return its task id.

        The GUI stays responsive. New result layers are added to the project when the job ends,
        and the outcome is sent back to the assistant after every started job has finished.
        """
        reg = QgsApplication.processingRegistry()
        alg = reg.algorithmById(alg_id) if reg is not None else None
        if alg is None:
            raise KeyError(f"Algorithm '{alg_id}' not found. Use alg_info() to look it up.")
        project = QgsProject.instance()
        context = QgsProcessingContext()
        context.setProject(project)
        feedback = QgsProcessingFeedback()
        task = QgsProcessingAlgRunnerTask(alg.create(), dict(params), context, feedback)
        desc = description or alg_id
        tid = self.tasks.start(desc, cancel=task.cancel)
        # The task keeps raw pointers to the context and feedback: hold them until it finishes.
        self._live_tasks[tid] = (task, context, feedback)

        def done(ok, results=None):
            text = ""
            try:
                if ok:
                    text = self._collect_task_results(project, context, results or {})
                else:
                    text = "The algorithm failed or was canceled."
            except Exception as exc:  # noqa: BLE001 - always report back
                ok, text = False, f"Collecting results failed: {exc}"
            self._live_tasks.pop(tid, None)
            self.tasks.finish(tid, ok, _cap_output(scrub_secrets(text)))

        task.executed.connect(done)
        task.taskTerminated.connect(lambda: done(False))
        QgsApplication.taskManager().addTask(task)
        print(tid)
        return tid

    def task_status(self, tid, consume=False):
        """Return {"id", "state", "text"} for a background task id."""
        return self.tasks.status(tid, consume=consume)

    def _collect_task_results(self, project, context, results):
        known = set(project.mapLayers())
        parts = []
        for key, value in results.items():
            layer_obj = context.takeResultLayer(value) if isinstance(value, str) else None
            if layer_obj is not None:
                project.addMapLayer(layer_obj)
                parts.append(f"{key}: added layer '{layer_obj.name()}'")
            else:
                parts.append(f"{key}: {value!r}")
        errors = []
        persisted = persist_temporary_layers(project, known, self.layer_dir, errors=errors)
        parts.extend(f"saved '{n}' -> {p}" for n, p in persisted)
        parts.extend(f"warning: {e}" for e in errors)
        return chr(10).join(parts)

    def alg_info(self, alg_id):
        """Return compact parameter/output schema for a QGIS Processing algorithm."""
        reg = QgsApplication.processingRegistry()
        alg = reg.algorithmById(alg_id) if reg is not None else None
        if alg is None:
            all_ids = [a.id() for a in reg.algorithms()] if reg is not None else []
            close = difflib.get_close_matches(alg_id, all_ids, n=5, cutoff=0.4)
            return {"error": f"Algorithm '{alg_id}' not found", "suggestions": close}
        params = []
        for p in alg.parameterDefinitions():
            params.append({
                "name": p.name(),
                "type": p.type(),
                "description": p.description(),
                "optional": bool(p.flags() & p.FlagOptional) if hasattr(p, "FlagOptional") else False,
                "default": p.defaultValue(),
            })
        outputs = [{"name": o.name(), "type": o.type()} for o in alg.outputDefinitions()]
        return {"id": alg.id(), "display_name": alg.displayName(), "parameters": params, "outputs": outputs}

    def open_edit_layers(self):
        """Return names of layers that currently have an open manual edit buffer."""
        return [l.name() for l in QgsProject.instance().mapLayers().values() if hasattr(l, "isEditable") and l.isEditable()]

    def take_snapshot(self):
        """Save a temporary .qgz snapshot of the project (without altering project fileName/dirty state)."""
        project = QgsProject.instance()
        snap_dir = str(Path(project.fileName()).parent) if project.fileName() else QgsProcessingUtils.tempFolder()
        fd, path = tempfile.mkstemp(prefix="qgis_code_snap_", suffix=".qgz", dir=snap_dir)
        os.close(fd)
        orig_name = project.fileName()
        orig_dirty = project.isDirty()
        try:
            ok = project.write(path)
        finally:
            project.setFileName(orig_name)
            project.setDirty(orig_dirty)
        if not ok:
            try:
                os.remove(path)
            except OSError:
                pass
            return None
        return path

    def _latest_snapshot(self):
        dirs = [Path(QgsProcessingUtils.tempFolder())]
        project_file = QgsProject.instance().fileName()
        if project_file:
            dirs.append(Path(project_file).parent)
        snaps = [p for d in dirs if d.is_dir() for p in d.glob("qgis_code_snap_*.qgz")]
        if not snaps:
            return None
        return str(max(snaps, key=lambda p: p.stat().st_mtime))

    def restore_snapshot(self, path=None):
        """Restore project state from a previously saved .qgz snapshot (latest if ``path`` is None)."""
        if path is None:
            path = self._latest_snapshot()
            if path is None:
                return False, "No snapshot available to restore."
        if not path or not os.path.isfile(path):
            return False, "Snapshot file no longer exists."
        project = QgsProject.instance()
        orig_name = project.fileName()
        if not project.read(path):
            return False, "Failed to read snapshot .qgz."
        project.setFileName(orig_name)
        project.setDirty(True)
        if self.iface is not None and self.iface.mapCanvas() is not None:
            self.iface.mapCanvas().refresh()
        return True, "Project state restored from snapshot."

    def save_project_safe(self, path=None):
        """Save the current project without opening a modal Save dialog."""
        project = QgsProject.instance()
        target = str(path) if path else project.fileName()
        if not target:
            raise ValueError("Project has no file name; pass a path to save_project_safe(path).")
        if not project.write(target):
            raise RuntimeError(f"Failed to save project to '{target}'.")
        return target

    def _refresh_layer_symbology(self, layer):
        layer.triggerRepaint()
        if self.iface is not None and hasattr(self.iface, "layerTreeView"):
            view = self.iface.layerTreeView()
            if view is not None and hasattr(view, "refreshLayerSymbology"):
                view.refreshLayerSymbology(layer.id())

    def style_categorized(self, layer, field, palette=None):
        """Apply a categorized symbol renderer to ``layer`` on ``field``."""
        lyr = self.resolve_layer(layer) if isinstance(layer, str) else layer
        if not isinstance(lyr, QgsVectorLayer):
            raise TypeError("style_categorized requires a vector layer.")
        idx = lyr.fields().lookupField(field)
        if idx < 0:
            raise KeyError(f"Field '{field}' not found on layer '{lyr.name()}'.")
        values = sorted((v for v in lyr.uniqueValues(idx) if v is not None), key=str)
        ramp = QgsStyle.defaultStyle().colorRamp(palette) if isinstance(palette, str) and palette else None
        categories = []
        total = max(1, len(values))
        for i, val in enumerate(values):
            symbol = QgsSymbol.defaultSymbol(lyr.geometryType())
            if ramp is not None:
                color = ramp.color(i / max(1, total - 1))
            else:
                color = QtGui.QColor.fromHsv(int(360 * i / total) % 360, 180, 220)
            symbol.setColor(color)
            categories.append(QgsRendererCategory(val, symbol, str(val)))
        renderer = QgsCategorizedSymbolRenderer(field, categories)
        lyr.setRenderer(renderer)
        self._refresh_layer_symbology(lyr)
        return renderer

    def style_graduated(self, layer, field, classes=5, mode="quantile", ramp="Spectral"):
        """Apply a graduated symbol renderer to ``layer`` on numeric ``field``."""
        lyr = self.resolve_layer(layer) if isinstance(layer, str) else layer
        if not isinstance(lyr, QgsVectorLayer):
            raise TypeError("style_graduated requires a vector layer.")
        idx = lyr.fields().lookupField(field)
        if idx < 0:
            raise KeyError(f"Field '{field}' not found on layer '{lyr.name()}'.")
        mode_map = {
            "quantile": QgsGraduatedSymbolRenderer.Quantile,
            "equal_interval": QgsGraduatedSymbolRenderer.EqualInterval,
            "equal": QgsGraduatedSymbolRenderer.EqualInterval,
            "jenks": QgsGraduatedSymbolRenderer.Jenks,
            "natural_breaks": QgsGraduatedSymbolRenderer.Jenks,
            "stddev": QgsGraduatedSymbolRenderer.StdDev,
            "pretty": QgsGraduatedSymbolRenderer.Pretty,
        }
        key = str(mode).casefold()
        if key not in mode_map:
            raise ValueError(f"Unknown classification mode '{mode}'. Choose from: {', '.join(mode_map)}")
        renderer = QgsGraduatedSymbolRenderer(field)
        color_ramp = QgsStyle.defaultStyle().colorRamp(ramp) if isinstance(ramp, str) and ramp else None
        if color_ramp is None:
            color_ramp = QgsGradientColorRamp(QtGui.QColor(240, 240, 255), QtGui.QColor(8, 48, 107))
        renderer.updateClasses(lyr, mode_map[key], int(classes))
        renderer.updateColorRamp(color_ramp)
        lyr.setRenderer(renderer)
        self._refresh_layer_symbology(lyr)
        return renderer

    def export_layout(self, name, path, dpi=150):
        """Export a print layout to PDF or image at ``path``."""
        mgr = QgsProject.instance().layoutManager()
        layouts = mgr.printLayouts() if mgr is not None else []
        if not layouts:
            raise ValueError("No print layouts exist in the current project.")
        layout = mgr.layoutByName(name) if name else layouts[0]
        if layout is None:
            names = [lt.name() for lt in layouts]
            raise ValueError(f"Layout '{name}' not found. Available: {names}")
        out_path = str(path)
        exporter = QgsLayoutExporter(layout)
        if out_path.lower().endswith(".pdf"):
            settings = QgsLayoutExporter.PdfExportSettings()
            settings.dpi = int(dpi)
            res = exporter.exportToPdf(out_path, settings)
        else:
            settings = QgsLayoutExporter.ImageExportSettings()
            settings.dpi = int(dpi)
            res = exporter.exportToImage(out_path, settings)
        success = getattr(QgsLayoutExporter, "Success", None)
        if success is None:
            success = QgsLayoutExporter.ExportResult.Success
        if res != success:
            raise RuntimeError(f"Failed to export layout '{layout.name()}' to '{out_path}'.")
        return out_path

    def execute(self, code):
        """Run code in a fresh namespace and return (ok, output_text)."""
        project = QgsProject.instance()
        known_layers = [l.name() for l in project.mapLayers().values()]
        preflight_err = preflight_check(code, known_layers=known_layers)
        if preflight_err:
            return False, f"Pre-flight check failed: {preflight_err}"

        before = _snapshot_layers(project)
        mutating = bool(classify_code_risk(code))
        buf = io.StringIO()
        deadline = Deadline(self.timeout)
        namespace = self._build_namespace(project, deadline)
        try:
            with redirect_stdout(buf), deadline:
                exec(compile(code, "<qgis_code>", "exec"), namespace)  # nosec B102
            changes = self._save_and_describe_changes(project, before, mutating=mutating)
            output = buf.getvalue().strip() or "(Executed with no stdout)"
            if changes:
                output = output + "\n\n" + changes
            return True, _cap_output(scrub_secrets(output))
        except (ExecutionTimeout, Exception) as exc:
            printed = buf.getvalue().strip()
            error = enrich_traceback(traceback.format_exc(), exc, extra_modules=(qgis_core, QtCore))
            output = (printed + "\n" + error).strip() if printed else error
            return False, _cap_output(scrub_secrets(output))

    def _canvas(self):
        return self.iface.mapCanvas() if self.iface is not None else None

    def _build_namespace(self, project, deadline):
        """Return the names that executed code can use without importing."""
        namespace = {
            "iface": self.iface,
            "project": project,
            "canvas": self._canvas(),
            "active_layer": self.iface.activeLayer() if self.iface is not None else None,
            "processing": TimedProcessing(processing, deadline, QgsProcessingFeedback),
            "qgis": qgis,
            "layer": self.resolve_layer,
            "plugin": self.resolve_plugin,
            "alg_info": self.alg_info,
            "run_async": self.run_async,
            "task_status": self.task_status,
            "summary": self.summary,
            "preview_canvas": self.preview_canvas,
            "preview_layout": self.preview_layout,
            "restore_snapshot": self.restore_snapshot,
            "save_project_safe": self.save_project_safe,
            "style_categorized": self.style_categorized,
            "style_graduated": self.style_graduated,
            "export_layout": self.export_layout,
            "utm_epsg": utm_epsg,
        }
        if self.knowledge is not None:
            namespace.update({
                "remember": self.knowledge.remember,
                "forget": self.knowledge.forget,
                "skill": self.knowledge.load_skill,
                "save_skill": self.knowledge.save_skill,
            })
        return namespace

    def _save_and_describe_changes(self, project, before, mutating=False):
        """Persist new temporary layers, refresh the map, and return a note on what changed."""
        errors = []
        persisted = persist_temporary_layers(project, set(before), self.layer_dir, errors=errors)
        note = _format_diff(before, _snapshot_layers(project))
        if persisted:
            note += "\n[Saved temporary layers to GeoPackage] " + "; ".join(
                f"{name} -> {path}" for name, path in persisted
            )
        if errors:
            note += "\n[Warning: layer persistence errors] " + "; ".join(errors)
        temp_rasters = _find_temp_rasters(project, before)
        if temp_rasters:
            note += "\n[Warning] Temporary raster layer(s) not persisted to GeoPackage: " + ", ".join(
                temp_rasters
            )
        canvas = self._canvas()
        if (note or mutating) and canvas is not None:
            canvas.refresh()
        if note or mutating:
            project.setDirty(True)
        return note
