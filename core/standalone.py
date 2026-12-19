"""Headless standalone helpers for running qgis_code utilities without a QGIS GUI.

Usage from QGIS's own Python (``python-qgis`` / ``python-qgis-ltr``)::

    import sys
    sys.path.insert(0, "/path/to/qgis/python/plugins")  # parent directory of qgis_code

    from qgis.core import QgsApplication
    app = QgsApplication([], False)
    app.initQgis()

    from qgis_code.core.standalone import open_project, helpers
    project = open_project("path/to/project.qgz")
    helpers.summary()
    helpers.export_layout("Layout 1", "output.png")
"""
from pathlib import Path

from qgis.core import QgsProject

from .constants import DEFAULT_GRADUATED_CLASSES, DEFAULT_LAYOUT_DPI, DEFAULT_SUMMARY_MAX_FIELDS
from .geoutil import utm_epsg


def open_project(path):
    """Load a ``.qgz`` or ``.qgs`` file into a fresh ``QgsProject`` without UI or iface."""
    project_path = Path(path)
    if not project_path.is_file():
        raise FileNotFoundError(f"Project file not found: {project_path}")
    project = QgsProject.instance()
    project.clear()
    if not project.read(str(project_path)):
        raise RuntimeError(f"Failed to read project: {project_path}")
    return project


class StandaloneHelpers:
    """Headless namespace exposing runtime helpers that do not require ``iface`` or a map canvas."""

    def __init__(self):
        self._runtime = None

    def _rt(self):
        if self._runtime is None:
            from .runtime import QgisRuntime

            self._runtime = QgisRuntime(None)
        return self._runtime

    def cleanup(self):
        """Clean up temporary files created by standalone helper calls."""
        if self._runtime is not None:
            self._runtime.cleanup()

    def summary(self, max_fields=DEFAULT_SUMMARY_MAX_FIELDS, compact=False, layer=None):
        """Print the project in a few lines, or detailed metadata for one ``layer``."""
        return self._rt().summary(max_fields=max_fields, compact=compact, layer=layer)

    def layer(self, name_or_id):
        """Resolve a layer by ID, exact name, or case-insensitive name."""
        return self._rt().resolve_layer(name_or_id)

    def alg_info(self, alg_id):
        """Return compact parameter/output schema for a QGIS Processing algorithm."""
        return self._rt().alg_info(alg_id)

    def run_async(self, alg_id, params, description=None):
        """Run a Processing algorithm in a background QgsTask and return its task id."""
        return self._rt().run_async(alg_id, params, description=description)

    def task_status(self, tid, consume=False):
        """Return ``{"id", "state", "text"}`` for a background task id."""
        return self._rt().task_status(tid, consume=consume)

    def export_layout(self, name, path, dpi=DEFAULT_LAYOUT_DPI):
        """Export a print layout to PDF or image at ``path``."""
        return self._rt().export_layout(name, path, dpi=dpi)

    def preview_layout(self, name=None, page=0, dpi=DEFAULT_LAYOUT_DPI, max_width=None):
        """Export a print layout page to a PNG and return its path."""
        return self._rt().preview_layout(name=name, page=page, dpi=dpi, max_width=max_width)

    def style_categorized(self, layer, field, palette=None):
        """Apply a categorized symbol renderer to ``layer`` on ``field``."""
        return self._rt().style_categorized(layer, field, palette=palette)

    def style_graduated(self, layer, field, classes=DEFAULT_GRADUATED_CLASSES, mode="quantile", ramp="Spectral"):
        """Apply a graduated symbol renderer to ``layer`` on numeric ``field``."""
        return self._rt().style_graduated(layer, field, classes=classes, mode=mode, ramp=ramp)

    def save_project_safe(self, path=None):
        """Save the current project without opening a modal Save dialog."""
        return self._rt().save_project_safe(path=path)

    def take_snapshot(self):
        """Save a temporary ``.qgz`` snapshot of the project."""
        return self._rt().take_snapshot()

    def restore_snapshot(self, path=None):
        """Restore project state from a previously saved ``.qgz`` snapshot."""
        return self._rt().restore_snapshot(path=path)

    def open_edit_layers(self):
        """Return names of layers that currently have an open manual edit buffer."""
        return self._rt().open_edit_layers()

    @staticmethod
    def utm_epsg(lon, lat):
        """EPSG code of the WGS 84 UTM zone containing ``(lon, lat)`` in degrees."""
        return utm_epsg(lon, lat)

    @staticmethod
    def preview_canvas(*_args, **_kwargs):
        """Unavailable in standalone mode because it requires a QGIS map canvas."""
        raise RuntimeError("preview_canvas requires a QGIS map canvas and is not available in standalone mode.")

    @staticmethod
    def plugin(*_args, **_kwargs):
        """Unavailable in standalone mode because it requires a running QGIS GUI session."""
        raise RuntimeError("plugin() requires a running QGIS GUI session and is not available in standalone mode.")


helpers = StandaloneHelpers()
