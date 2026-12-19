"""Canvas and print-layout preview/export helpers."""
import os
import tempfile

from qgis.core import QgsLayoutExporter, QgsProcessingUtils
from qgis.PyQt import QtCore, QtGui

from .constants import DEFAULT_LAYOUT_DPI


def shrink_image(path, max_width):
    """Scale the PNG at ``path`` down in place if it is wider than ``max_width``."""
    image = QtGui.QImage(path)
    if image.width() <= max_width:
        return
    smooth = QtCore.Qt.TransformationMode.SmoothTransformation
    image.scaledToWidth(max_width, smooth).save(path, "PNG")


def resize_image(path, width=None, height=None):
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


def preview_canvas(canvas, temp_files, width=None, height=None, max_width=None):
    """Save the map canvas to a temporary PNG and return its path."""
    if canvas is None:
        raise RuntimeError("No map canvas is available.")
    fd, path = tempfile.mkstemp(prefix="qgis_code_preview_", suffix=".png", dir=QgsProcessingUtils.tempFolder())
    os.close(fd)
    temp_files.append(path)
    canvas.saveAsImage(path)
    if width is not None or height is not None:
        resize_image(path, width=width, height=height)
    if max_width:
        shrink_image(path, max_width)
    return path


def _resolve_layout(project, name):
    mgr = project.layoutManager()
    layouts = mgr.printLayouts() if mgr is not None else []
    if not layouts:
        raise ValueError("No print layouts exist in the current project.")
    layout = mgr.layoutByName(name) if name else layouts[0]
    if layout is None:
        names = [lt.name() for lt in layouts]
        raise ValueError(f"Layout '{name}' not found. Available: {names}")
    return layout


def preview_layout(project, temp_files, name=None, page=0, dpi=DEFAULT_LAYOUT_DPI, max_width=None):
    """Export a print layout page to a temporary PNG and return its path."""
    layout = _resolve_layout(project, name)
    fd, path = tempfile.mkstemp(prefix="qgis_code_layout_", suffix=".png", dir=QgsProcessingUtils.tempFolder())
    os.close(fd)
    try:
        exporter = QgsLayoutExporter(layout)
        img = exporter.renderPageToImage(page, dpi=dpi)
        if img.isNull() or not img.save(path, "PNG"):
            raise RuntimeError(f"Failed to render layout '{layout.name()}' page {page}.")
        if max_width:
            shrink_image(path, max_width)
    except Exception:
        try:
            os.remove(path)
        except OSError:
            pass  # best-effort cleanup of failed layout render
        raise
    temp_files.append(path)
    return path


def export_layout(project, name, path, dpi=DEFAULT_LAYOUT_DPI):
    """Export a print layout to PDF or image at ``path``."""
    layout = _resolve_layout(project, name)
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
