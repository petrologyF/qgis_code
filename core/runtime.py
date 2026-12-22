"""Execute generated PyQGIS code on the QGIS GUI thread and capture stdout/errors."""
import difflib
import io
import os
import traceback
import weakref
from contextlib import redirect_stdout
from pathlib import Path

import processing
import qgis
import qgis.core as qgis_core
from qgis.core import (
    QgsApplication,
    QgsCategorizedSymbolRenderer,
    QgsGraduatedSymbolRenderer,
    QgsGradientColorRamp,
    QgsProcessingAlgRunnerTask,
    QgsProcessingContext,
    QgsProcessingFeedback,
    QgsProcessingUtils,
    QgsProject,
    QgsRendererCategory,
    QgsStyle,
    QgsSymbol,
    QgsVectorLayer,
)
from qgis.PyQt import QtCore, QtGui

from .constants import (
    COUNTABLE_PROVIDERS as _COUNTABLE_PROVIDERS,
    DEFAULT_GRADUATED_CLASSES,
    DEFAULT_LAYOUT_DPI,
    DEFAULT_SUMMARY_MAX_FIELDS,
    MAX_OUTPUT_CHARS as _MAX_OUTPUT_CHARS,
    TEMP_PREFIXES as _TEMP_PREFIXES,
)
from .geoutil import utm_epsg
from .layerinfo import (
    describe_extent as _describe_extent,
    describe_layer as _describe_layer,
    describe_vector_fields as _describe_vector_fields,
    format_diff as _format_diff,
    format_layer_summary,
    snapshot_layers as _snapshot_layers,
)
from .layouts import (
    format_layout_info as _format_layout_info,
    format_missing_layout_warnings as _format_missing_layout_warnings,
    layout_info as _layout_info,
    list_layouts as _list_layouts,
)
from .logging_util import log_warning
from .persistence import (
    _gpkg_layer_names,  # noqa: F401 - re-exported for callers and tests
    find_temp_rasters as _find_temp_rasters,
    migrate_temp_gpkgs_on_save,
    persist_temporary_layers,
)
from .preview import (
    export_layout as _export_layout,
    preview_canvas as _preview_canvas,
    preview_layout as _preview_layout,
    resize_image as _resize_image,
    shrink_image as _shrink_image,
)
from .safety import classify_code_risk, enrich_traceback, preflight_check, scrub_secrets
from .snapshot import (
    cleanup_temp_files,
    latest_snapshot as _latest_snapshot_for_project,
    restore_snapshot as _restore_snapshot,
    save_project_safe as _save_project_safe,
    take_snapshot as _take_snapshot,
)
from .tasks import TaskTracker
from .timeout import DEFAULT_TIMEOUT_SEC, EXEC_FILENAME, Deadline, ExecutionTimeout, TimedProcessing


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
        self._project_saved_slot = lambda: (r := weak_self()) and r._on_project_saved()
        QgsProject.instance().projectSaved.connect(self._project_saved_slot)

    def cleanup(self):
        slot = getattr(self, "_project_saved_slot", None)
        if slot is not None:
            self._project_saved_slot = None
            try:
                QgsProject.instance().projectSaved.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        for path in self._temp_files:
            try:
                os.remove(path)
            except OSError as exc:
                log_warning(f"Failed to remove temp file {path}: {exc}")
        self._temp_files.clear()

    def _on_project_saved(self):
        if self._saving_migrated:
            return
        project = QgsProject.instance()
        if migrate_temp_gpkgs_on_save(project, self.layer_dir):
            self._saving_migrated = True
            try:
                project.write()
            finally:
                self._saving_migrated = False

    def preview_canvas(self, width=None, height=None, max_width=None, extent=None, layer=None):
        """Save the current map canvas to a temporary PNG and return its path.

        ``width``/``height`` resize the output image; ``max_width`` shrinks a wider image.
        ``extent`` ([xmin, ymin, xmax, ymax] in project CRS) or ``layer`` (name or ID)
        renders that view without altering the canvas extent.
        """
        resolved_layer = self.resolve_layer(layer) if isinstance(layer, str) else layer
        return _preview_canvas(
            self._canvas(),
            self._temp_files,
            width=width,
            height=height,
            max_width=max_width,
            extent=extent,
            layer=resolved_layer,
        )

    def summary(self, max_fields=DEFAULT_SUMMARY_MAX_FIELDS, compact=False, layer=None):
        """Print the project in a few lines, or detailed metadata for one ``layer``."""
        project = QgsProject.instance()
        if layer is not None:
            lyr = self.resolve_layer(layer)
            root = project.layerTreeRoot()
            node = root.findLayer(lyr.id()) if root is not None else None
            print(format_layer_summary(lyr, node=node, max_fields=max_fields))
            return
        unsaved = " unsaved-changes" if project.isDirty() else ""
        print(f"project={project.fileName() or '(unsaved)'} crs={project.crs().authid()}{unsaved}")
        for node in project.layerTreeRoot().findLayers():
            print("- " + _describe_layer(node, max_fields, compact=compact))
        layout_names = _list_layouts(project)
        if layout_names:
            print("Layouts: " + ", ".join(layout_names))
            for warning in _format_missing_layout_warnings(project):
                print(warning)

    def layout_info(self, name=None):
        """Print and return metadata for one print layout or all layouts."""
        project = QgsProject.instance()
        if name is None:
            names = _list_layouts(project)
            if not names:
                print("(No print layouts)")
                return []
            infos = [_layout_info(project, n) for n in names]
            print("\n".join(_format_layout_info(info) for info in infos))
            return infos
        info = _layout_info(project, name)
        print(_format_layout_info(info))
        return info

    def reload_layers(self, names=None):
        """Reload data providers and repaint the given layers (or all project layers)."""
        project = QgsProject.instance()
        if names is None:
            layers = list(project.mapLayers().values())
        else:
            targets = [names] if isinstance(names, str) else list(names)
            layers = [self.resolve_layer(n) for n in targets]
        for lyr in layers:
            lyr.reload()
            lyr.triggerRepaint()
        return len(layers)

    def repoint_layer(self, name_or_id, path, provider=None):
        """Point an existing layer at a new data source; restore the old source if invalid."""
        lyr = self.resolve_layer(name_or_id)
        old_source = lyr.source()
        old_provider = lyr.providerType()
        target_path = str(path)
        target_provider = provider or old_provider
        lyr.setDataSource(target_path, lyr.name(), target_provider)
        if not lyr.isValid():
            lyr.setDataSource(old_source, lyr.name(), old_provider)
            raise RuntimeError(
                f"Failed to repoint layer '{lyr.name()}' from '{old_source}' to '{target_path}'."
            )
        root = QgsProject.instance().layerTreeRoot()
        node = root.findLayer(lyr.id()) if root is not None else None
        visible = bool(node.isVisible()) if node is not None else False
        print(f"Repointed '{lyr.name()}': {lyr.source()} valid={lyr.isValid()} visible={visible}")
        return lyr

    def preview_layout(self, name=None, page=0, dpi=DEFAULT_LAYOUT_DPI, max_width=None):
        """Export a print layout page to a temporary PNG and return its path."""
        return _preview_layout(
            QgsProject.instance(), self._temp_files, name=name, page=page, dpi=dpi, max_width=max_width
        )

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
        temp_rasters = _find_temp_rasters(project, known)
        if temp_rasters:
            parts.append(
                "[Warning] Temporary raster layer(s) not persisted to GeoPackage: " + ", ".join(temp_rasters)
            )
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
        return _take_snapshot(QgsProject.instance(), temp_files=self._temp_files)

    def _latest_snapshot(self):
        return _latest_snapshot_for_project(QgsProject.instance())

    def restore_snapshot(self, path=None):
        """Restore project state from a previously saved .qgz snapshot (latest if ``path`` is None)."""
        return _restore_snapshot(QgsProject.instance(), self.iface, path=path)

    def save_project_safe(self, path=None):
        """Save the current project without opening a modal Save dialog."""
        project = QgsProject.instance()
        target = _save_project_safe(project, path=path)
        n_layers = len(project.mapLayers())
        m_layouts = len(_list_layouts(project))
        print(f"Saved {target}: {n_layers} layers, {m_layouts} layouts")
        for warning in _format_missing_layout_warnings(project):
            print(warning)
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

    def style_graduated(self, layer, field, classes=DEFAULT_GRADUATED_CLASSES, mode="quantile", ramp="Spectral"):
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

    def export_layout(self, name, path, dpi=DEFAULT_LAYOUT_DPI):
        """Export a print layout to PDF or image at ``path``."""
        return _export_layout(QgsProject.instance(), name, path, dpi=dpi)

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
                exec(compile(code, EXEC_FILENAME, "exec"), namespace)  # nosec B102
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
            "layout_info": self.layout_info,
            "reload_layers": self.reload_layers,
            "repoint_layer": self.repoint_layer,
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
