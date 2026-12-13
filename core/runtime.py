"""Execute generated PyQGIS code on the QGIS GUI thread and capture stdout/errors."""
import difflib
import io
import os
import tempfile
import traceback
from contextlib import redirect_stdout

import processing
import qgis
import qgis.core as qgis_core
from pathlib import Path

from qgis.core import (
    QgsApplication,
    QgsLayoutExporter,
    QgsProcessingAlgRunnerTask,
    QgsProcessingContext,
    QgsProcessingFeedback,
    QgsProcessingUtils,
    QgsProject,
    QgsVectorFileWriter,
    QgsVectorLayer,
    QgsWkbTypes,
)
from qgis.PyQt import QtCore, QtGui

from .safety import enrich_traceback, preflight_check, scrub_secrets
from .tasks import TaskTracker
from .timeout import DEFAULT_TIMEOUT_SEC, Deadline, TimedProcessing

_MAX_OUTPUT_CHARS = 16_000
_COUNTABLE_PROVIDERS = {"ogr", "memory", "delimitedtext", "spatialite", "virtual"}


def _cap_output(text):
    if len(text) <= _MAX_OUTPUT_CHARS:
        return text
    return text[:_MAX_OUTPUT_CHARS] + f"\n... [truncated {len(text) - _MAX_OUTPUT_CHARS} chars]"


def _snapshot_layers(project):
    snap = {}
    for lid, lyr in project.mapLayers().items():
        prov = lyr.providerType() if hasattr(lyr, "providerType") else ""
        count = lyr.featureCount() if hasattr(lyr, "featureCount") and prov in _COUNTABLE_PROVIDERS else None
        snap[lid] = (lyr.name(), count, lyr.crs().authid() if lyr.crs().isValid() else "")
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


def _describe_vector_fields(layer, max_fields):
    names = [field.name() for field in layer.fields()]
    hidden_count = len(names) - max_fields
    suffix = f",+{hidden_count}" if hidden_count > 0 else ""
    return "fields=" + ",".join(names[:max_fields]) + suffix


def _describe_extent(layer):
    e = layer.extent()
    return f"extent={e.xMinimum():.7g},{e.yMinimum():.7g},{e.xMaximum():.7g},{e.yMaximum():.7g}"


def _describe_layer(node, max_fields):
    """Return one summary line for a layer tree node."""
    layer = node.layer()
    if layer is None:
        return f"{node.name()} | missing"

    parts = [layer.name()]
    if isinstance(layer, QgsVectorLayer):
        parts.append(QgsWkbTypes.displayString(layer.wkbType()))
        parts.append(f"n={layer.featureCount()}")
        parts.append(_describe_vector_fields(layer, max_fields))
    else:
        parts.append(type(layer).__name__.replace("Qgs", "").replace("Layer", ""))
    parts.append(layer.crs().authid())

    is_web_tiles = layer.providerType() == "wms"  # covers the world, so its extent says nothing
    if not is_web_tiles:
        parts.append(_describe_extent(layer))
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
        with sqlite3.connect(str(path)) as conn:
            return {r[0] for r in conn.execute("SELECT table_name FROM gpkg_contents")}
    except sqlite3.Error:
        return set()


def persist_temporary_layers(project, known_ids, fallback_dir):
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
        existing = _gpkg_layer_names(gpkg)
        table = base = _safe_name(lyr.name())
        counter = 2
        while table in existing:
            table = f"{base}_{counter}"
            counter += 1
        options = QgsVectorFileWriter.SaveVectorOptions()
        options.driverName = "GPKG"
        options.layerName = table
        options.fileEncoding = "UTF-8"
        options.actionOnExistingFile = (
            QgsVectorFileWriter.CreateOrOverwriteLayer if gpkg.is_file() else QgsVectorFileWriter.CreateOrOverwriteFile
        )
        result = QgsVectorFileWriter.writeAsVectorFormatV3(lyr, str(gpkg), project.transformContext(), options)
        if result[0] != QgsVectorFileWriter.NoError:
            continue
        renderer = lyr.renderer().clone() if lyr.renderer() is not None else None
        labeling = lyr.labeling().clone() if lyr.labeling() is not None else None
        labels_on = lyr.labelsEnabled()
        name = lyr.name()
        lyr.setDataSource(f"{gpkg}|layername={table}", name, "ogr")
        if not lyr.isValid():
            continue
        if renderer is not None:
            lyr.setRenderer(renderer)
        if labeling is not None:
            lyr.setLabeling(labeling)
            lyr.setLabelsEnabled(labels_on)
        lyr.triggerRepaint()
        persisted.append((name, str(gpkg)))
    return persisted


class QgisRuntime:
    def __init__(self, iface, knowledge=None, layer_dir=None):
        self.iface = iface
        self.knowledge = knowledge
        self.layer_dir = layer_dir or Path(QgsProcessingUtils.tempFolder())
        self.timeout = DEFAULT_TIMEOUT_SEC  # seconds; 0 disables
        self.tasks = TaskTracker()
        self._live_tasks = {}

    def preview_canvas(self, width=800, height=600, max_width=None):
        """Save the current map canvas to a temporary PNG and return its path.

        ``max_width`` shrinks a wider image, which keeps it cheap for a model to read.
        """
        canvas = self.iface.mapCanvas()
        fd, path = tempfile.mkstemp(prefix="qgis_code_preview_", suffix=".png", dir=QgsProcessingUtils.tempFolder())
        os.close(fd)
        canvas.saveAsImage(path)
        if max_width:
            _shrink_image(path, max_width)
        return path

    def summary(self, max_fields=8):
        """Print the project in a few lines: one per layer, top of the layer tree first."""
        project = QgsProject.instance()
        unsaved = " unsaved-changes" if project.isDirty() else ""
        print(f"project={project.fileName() or '(unsaved)'} crs={project.crs().authid()}{unsaved}")
        for node in project.layerTreeRoot().findLayers():
            print("- " + _describe_layer(node, max_fields))

    def preview_layout(self, name=None, page=0, dpi=150):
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
        exporter = QgsLayoutExporter(layout)
        img = exporter.renderPageToImage(page, dpi=dpi)
        if img.isNull() or not img.save(path, "PNG"):
            raise RuntimeError(f"Failed to render layout '{layout.name()}' page {page}.")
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
        return tid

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
        persisted = persist_temporary_layers(project, known, self.layer_dir)
        parts.extend(f"saved '{n}' -> {p}" for n, p in persisted)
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
        fd, path = tempfile.mkstemp(prefix="qgis_code_snap_", suffix=".qgz", dir=QgsProcessingUtils.tempFolder())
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

    def restore_snapshot(self, path):
        """Restore project state from a previously saved .qgz snapshot."""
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

    def execute(self, code):
        """Run code in a fresh namespace and return (ok, output_text)."""
        project = QgsProject.instance()
        known_layers = [l.name() for l in project.mapLayers().values()]
        preflight_err = preflight_check(code, known_layers=known_layers)
        if preflight_err:
            return False, f"Pre-flight check failed: {preflight_err}"

        before = _snapshot_layers(project)
        buf = io.StringIO()
        deadline = Deadline(self.timeout)
        namespace = self._build_namespace(project, deadline)
        try:
            with redirect_stdout(buf), deadline:
                exec(compile(code, "<qgis_code>", "exec"), namespace)  # nosec B102
            changes = self._save_and_describe_changes(project, before)
            output = buf.getvalue().strip() or "(Executed with no stdout)"
            if changes:
                output = output + "\n\n" + changes
            return True, _cap_output(scrub_secrets(output))
        except Exception as exc:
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
            "summary": self.summary,
            "preview_canvas": self.preview_canvas,
            "preview_layout": self.preview_layout,
        }
        if self.knowledge is not None:
            namespace.update({
                "remember": self.knowledge.remember,
                "forget": self.knowledge.forget,
                "skill": self.knowledge.load_skill,
                "save_skill": self.knowledge.save_skill,
            })
        return namespace

    def _save_and_describe_changes(self, project, before):
        """Persist new temporary layers, refresh the map, and return a note on what changed."""
        persisted = persist_temporary_layers(project, set(before), self.layer_dir)
        note = _format_diff(before, _snapshot_layers(project))
        if persisted:
            note += "\n[Saved temporary layers to GeoPackage] " + "; ".join(
                f"{name} -> {path}" for name, path in persisted
            )
        canvas = self._canvas()
        if note and canvas is not None:
            canvas.refresh()
        return note
