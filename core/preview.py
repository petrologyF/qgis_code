"""Canvas and print-layout preview/export helpers."""
import os
import re
import tempfile

from qgis.core import (
    QgsCoordinateTransform,
    QgsLayoutExporter,
    QgsMapRendererSequentialJob,
    QgsMapSettings,
    QgsProcessingUtils,
    QgsProject,
    QgsRectangle,
)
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


def _resolve_target_extent(settings, extent=None, layer=None):
    if extent is not None:
        xmin, ymin, xmax, ymax = (float(v) for v in extent)
        return QgsRectangle(xmin, ymin, xmax, ymax)
    layer_extent = layer.extent()
    if layer_extent.isNull() or not layer_extent.isFinite():  # a single point has a zero-size extent: padded below
        raise ValueError(f"Layer '{layer.name()}' has an empty extent.")
    dest_crs = settings.destinationCrs()
    src_crs = layer.crs()
    if src_crs.isValid() and dest_crs.isValid() and src_crs != dest_crs:
        xform = QgsCoordinateTransform(src_crs, dest_crs, QgsProject.instance())
        target_rect = xform.transformBoundingBox(layer_extent)
    else:
        target_rect = QgsRectangle(layer_extent)
    if target_rect.width() == 0 and target_rect.height() == 0:
        pad = 0.001 if dest_crs.isValid() and dest_crs.isGeographic() else 10.0
        target_rect.grow(pad)
    else:
        target_rect.scale(1.05)
    return target_rect


def _render_canvas_with_extent(canvas, path, extent=None, layer=None):
    settings = QgsMapSettings(canvas.mapSettings())
    if not settings.outputSize().isValid() or settings.outputSize().isEmpty():
        size = canvas.size()
        settings.setOutputSize(size if size.isValid() and not size.isEmpty() else QtCore.QSize(800, 600))
    settings.setExtent(_resolve_target_extent(settings, extent=extent, layer=layer))
    job = QgsMapRendererSequentialJob(settings)
    job.start()
    job.waitForFinished()
    img = job.renderedImage()
    if img.isNull() or not img.save(path, "PNG"):
        raise RuntimeError("Failed to render canvas preview.")


def preview_canvas(canvas, temp_files, width=None, height=None, max_width=None, extent=None, layer=None):
    """Save the map canvas to a temporary PNG and return its path."""
    if canvas is None:
        raise RuntimeError("No map canvas is available.")
    if extent is not None and layer is not None:
        raise ValueError("Pass either extent or layer, not both.")
    fd, path = tempfile.mkstemp(prefix="qgis_code_preview_", suffix=".png", dir=QgsProcessingUtils.tempFolder())
    os.close(fd)
    try:
        if extent is None and layer is None:
            canvas.saveAsImage(path)
        else:
            _render_canvas_with_extent(canvas, path, extent=extent, layer=layer)
        if width is not None or height is not None:
            resize_image(path, width=width, height=height)
        if max_width:
            shrink_image(path, max_width)
    except Exception:
        try:
            os.remove(path)
        except OSError:
            pass  # best-effort cleanup of failed preview render
        raise
    temp_files.append(path)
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


def _sanitize_layout_name(name):
    safe = re.sub(r"[^\w.-]+", "_", str(name)).strip("._")
    return safe or "layout"


def preview_layout(project, temp_files, name=None, page=0, dpi=DEFAULT_LAYOUT_DPI, max_width=None):
    """Export a print layout page to a predictable PNG in the Processing temp folder and return its path."""
    layout = _resolve_layout(project, name)
    safe_name = _sanitize_layout_name(layout.name())
    path = os.path.join(QgsProcessingUtils.tempFolder(), f"layout_{safe_name}.png")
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
    if path not in temp_files:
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
