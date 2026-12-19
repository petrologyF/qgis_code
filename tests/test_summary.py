"""Compact project summary and small canvas previews. Skipped when QGIS is unavailable."""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_QGIS_PREFIX = os.environ.get("QGIS_PREFIX_PATH", r"C:\Program Files\QGIS 3.44.15\apps\qgis-ltr")
_PLUGINS = os.path.join(_QGIS_PREFIX, "python", "plugins")
if os.path.isdir(_PLUGINS) and _PLUGINS not in sys.path:
    sys.path.append(_PLUGINS)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from qgis.core import QgsApplication, QgsProject, QgsVectorLayer
    from qgis.PyQt.QtGui import QImage

    HAS_QGIS = True
except ImportError:  # pure Python environment
    HAS_QGIS = False


@unittest.skipUnless(HAS_QGIS, "QGIS Python bindings are not available")
class SummaryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QgsApplication.instance() or QgsApplication([], True)
        cls.app.initQgis()

    def setUp(self):
        QgsProject.instance().clear()

    def tearDown(self):
        QgsProject.instance().clear()

    def test_summary_has_one_line_per_layer(self):
        from qgis_code.core.runtime import QgisRuntime

        layer = QgsVectorLayer("Point?crs=EPSG:6676&field=name:string&field=dip:double", "露頭", "memory")
        QgsProject.instance().addMapLayer(layer)
        ok, out = QgisRuntime(None).execute("summary()")
        self.assertTrue(ok, out)
        lines = [line for line in out.splitlines() if line.startswith("- ")]
        self.assertEqual(len(lines), 1, out)
        for part in ("露頭", "Point", "EPSG:6676", "n=0", "name,dip"):
            self.assertIn(part, lines[0])

    def test_summary_flags_unsaved_changes(self):
        from qgis_code.core.runtime import QgisRuntime

        QgsProject.instance().setDirty(True)
        _, out = QgisRuntime(None).execute("summary()")
        self.assertIn("unsaved-changes", out)
        QgsProject.instance().setDirty(False)
        _, out = QgisRuntime(None).execute("summary()")
        self.assertNotIn("unsaved-changes", out)

    def test_summary_omits_extent_of_web_tiles(self):
        from qgis.core import QgsRasterLayer

        from qgis_code.core.runtime import QgisRuntime

        tiles = QgsRasterLayer("type=xyz&url=https://example.invalid/{z}/{x}/{y}.png", "tiles", "wms")
        self.assertTrue(tiles.isValid())
        QgsProject.instance().addMapLayer(tiles)
        _, out = QgisRuntime(None).execute("summary()")
        line = next(line for line in out.splitlines() if line.startswith("- tiles"))
        self.assertNotIn("extent=", line)

    def test_preview_is_scaled_down(self):
        from qgis_code.core.runtime import QgisRuntime

        iface = MagicMock()
        iface.mapCanvas.return_value.saveAsImage.side_effect = lambda p: QImage(
            1200, 800, QImage.Format.Format_RGB32
        ).save(p, "PNG")
        path = QgisRuntime(iface).preview_canvas(max_width=500)
        self.assertEqual(QImage(path).width(), 500)
        os.remove(path)

    def test_style_change_refreshes_canvas_and_marks_dirty(self):
        from qgis.PyQt.QtGui import QColor
        from qgis_code.core.runtime import QgisRuntime

        layer = QgsVectorLayer("Point?crs=EPSG:4326", "pts", "memory")
        QgsProject.instance().addMapLayer(layer)
        QgsProject.instance().setDirty(False)
        iface = MagicMock()
        ok, out = QgisRuntime(iface).execute(
            "layer('pts').renderer().symbol().setColor(qgis.PyQt.QtGui.QColor(255, 0, 0))"
        )
        self.assertTrue(ok, out)
        self.assertIn("modified: pts", out)
        self.assertTrue(QgsProject.instance().isDirty())
        iface.mapCanvas.return_value.refresh.assert_called()

    def test_empty_extent_omitted_and_case_insensitive_ambiguity_raises(self):
        from qgis_code.core.runtime import QgisRuntime

        a = QgsVectorLayer("Point?crs=EPSG:4326", "Roads", "memory")
        b = QgsVectorLayer("Point?crs=EPSG:4326", "roads", "memory")
        QgsProject.instance().addMapLayers([a, b])
        rt = QgisRuntime(None)
        _, out = rt.execute("summary()")
        self.assertNotIn("extent=", out)
        self.assertNotIn("1.797693", out)
        with self.assertRaises(ValueError):
            rt.resolve_layer("ROADS")

    def test_cap_output_preserves_head_and_tail(self):
        from qgis_code.core.runtime import _MAX_OUTPUT_CHARS, _cap_output

        text = "HEAD_" + ("a" * (_MAX_OUTPUT_CHARS + 500)) + "_TAIL"
        capped = _cap_output(text)
        self.assertLessEqual(len(capped), _MAX_OUTPUT_CHARS)
        self.assertTrue(capped.startswith("HEAD_"))
        self.assertTrue(capped.endswith("_TAIL"))
        self.assertIn("truncated", capped)

    def test_preview_canvas_none_iface_and_cleanup_temp_files(self):
        import tempfile
        import time
        from qgis_code.core.runtime import QgisRuntime, cleanup_temp_files

        with self.assertRaises(RuntimeError):
            QgisRuntime(None).preview_canvas()

        with tempfile.TemporaryDirectory() as tmp:
            stale = Path(tmp) / "qgis_code_preview_old.png"
            stale.write_bytes(b"png")
            old_t = time.time() - 7200
            os.utime(stale, (old_t, old_t))
            fresh = Path(tmp) / "qgis_code_preview_new.png"
            fresh.write_bytes(b"png")
            self.assertEqual(cleanup_temp_files(max_age_sec=3600, temp_dir=tmp), 1)
            self.assertFalse(stale.exists())
            self.assertTrue(fresh.exists())

    def test_take_snapshot_stays_out_of_the_project_folder(self):
        import tempfile
        from qgis_code.core.runtime import QgisRuntime

        with tempfile.TemporaryDirectory() as tmp:
            qgz = Path(tmp) / "proj.qgz"
            QgsProject.instance().setFileName(str(qgz))
            snap = QgisRuntime(None).take_snapshot()
            try:
                self.assertIsNotNone(snap)
                from qgis.core import QgsProcessingUtils

                self.assertEqual(Path(snap).parent.resolve(), Path(QgsProcessingUtils.tempFolder()).resolve())
                self.assertNotEqual(Path(snap).parent.resolve(), Path(tmp).resolve())
            finally:
                if snap and os.path.exists(snap):
                    os.remove(snap)

    def test_summary_compact_and_single_layer_detail(self):
        from qgis_code.core.runtime import QgisRuntime

        layer = QgsVectorLayer("Point?crs=EPSG:6676&field=name:string&field=dip:double", "露頭", "memory")
        QgsProject.instance().addMapLayer(layer)
        rt = QgisRuntime(None)
        ok, out_default = rt.execute("summary()")
        self.assertTrue(ok, out_default)
        self.assertIn("provider=memory", out_default)
        self.assertIn("source=", out_default)

        ok, out_compact = rt.execute("summary(compact=True)")
        self.assertTrue(ok, out_compact)
        self.assertIn("露頭", out_compact)
        self.assertNotIn("fields=", out_compact)
        self.assertNotIn("provider=", out_compact)

        ok, out_single = rt.execute("summary(layer='露頭')")
        self.assertTrue(ok, out_single)
        for token in ("layer=露頭", "provider=memory", "editable=False", "fields=name:string, dip:double"):
            self.assertIn(token, out_single)

    def test_preview_canvas_width_height_and_layout_max_width(self):
        from qgis.core import QgsPrintLayout
        from qgis_code.core.runtime import QgisRuntime

        iface = MagicMock()
        iface.mapCanvas.return_value.saveAsImage.side_effect = lambda p: QImage(
            1200, 800, QImage.Format.Format_RGB32
        ).save(p, "PNG")
        rt = QgisRuntime(iface)
        path = rt.preview_canvas(width=320, height=240)
        try:
            img = QImage(path)
            self.assertEqual((img.width(), img.height()), (320, 240))
        finally:
            os.remove(path)

        layout = QgsPrintLayout(QgsProject.instance())
        layout.initializeDefaults()
        layout.setName("MapLayout")
        QgsProject.instance().layoutManager().addLayout(layout)
        lpath = rt.preview_layout("MapLayout", dpi=100, max_width=400)
        try:
            self.assertLessEqual(QImage(lpath).width(), 400)
        finally:
            os.remove(lpath)

    def test_namespace_helpers_and_temp_raster_warning(self):
        import tempfile
        from qgis.core import (
            QgsCategorizedSymbolRenderer,
            QgsFeature,
            QgsGeometry,
            QgsGraduatedSymbolRenderer,
            QgsPrintLayout,
            QgsRasterLayer,
        )
        from qgis_code.core.runtime import QgisRuntime

        rt = QgisRuntime(MagicMock())
        with self.assertRaises(ValueError):
            rt.save_project_safe()

        layer = QgsVectorLayer("Point?crs=EPSG:4326&field=cat:string&field=val:double", "pts", "memory")
        feats = []
        for c, v in [("A", 1.0), ("B", 2.0), ("C", 3.0)]:
            f = QgsFeature(layer.fields())
            f.setAttributes([c, v])
            f.setGeometry(QgsGeometry.fromWkt("POINT(139 35)"))
            feats.append(f)
        layer.dataProvider().addFeatures(feats)
        QgsProject.instance().addMapLayer(layer)

        ok, out = rt.execute(
            "r1 = style_categorized('pts', 'cat')\n"
            "r2 = style_graduated('pts', 'val', classes=2, mode='equal')\n"
            "print(type(r1).__name__, type(r2).__name__, utm_epsg(139.7, 35.6))"
        )
        self.assertTrue(ok, out)
        self.assertIn("QgsCategorizedSymbolRenderer", out)
        self.assertIn("QgsGraduatedSymbolRenderer", out)
        self.assertIn("32654", out)
        self.assertIsInstance(layer.renderer(), QgsGraduatedSymbolRenderer)

        layout = QgsPrintLayout(QgsProject.instance())
        layout.initializeDefaults()
        layout.setName("ExportLayout")
        QgsProject.instance().layoutManager().addLayout(layout)

        with tempfile.TemporaryDirectory() as tmp:
            proj_path = Path(tmp) / "saved.qgz"
            png_path = Path(tmp) / "out.png"
            ok, out = rt.execute(
                f"print(save_project_safe({str(proj_path)!r}))\n"
                f"print(export_layout('ExportLayout', {str(png_path)!r}, dpi=72))"
            )
            self.assertTrue(ok, out)
            self.assertTrue(proj_path.is_file())
            self.assertTrue(png_path.is_file())

            snap = rt.take_snapshot()
            try:
                QgsProject.instance().removeAllMapLayers()
                ok_r, out_r = rt.execute("print(restore_snapshot())")
                self.assertTrue(ok_r, out_r)
                self.assertIn("Project state restored", out_r)
            finally:
                if snap and os.path.exists(snap):
                    os.remove(snap)
                QgsProject.instance().removeAllMapLayers()  # release the GeoPackage before the temp dir goes

        # Temporary raster warning
        fd, tif_path = tempfile.mkstemp(suffix=".tif")
        os.close(fd)
        try:
            with patch.object(QgsRasterLayer, "isValid", return_value=True):
                ok_rst, out_rst = rt.execute(
                    f"r = qgis.core.QgsRasterLayer({tif_path!r}, 'tmp_dem', 'gdal')\n"
                    "project.addMapLayer(r)\n"
                )
            self.assertTrue(ok_rst, out_rst)
            self.assertIn("Temporary raster layer(s) not persisted", out_rst)
        finally:
            if os.path.exists(tif_path):
                os.remove(tif_path)

    def test_preview_canvas_extent_and_layer_preserve_canvas_extent(self):
        from qgis.core import QgsCoordinateReferenceSystem, QgsFeature, QgsGeometry, QgsRectangle
        from qgis.gui import QgsMapCanvas
        from qgis_code.core.runtime import QgisRuntime

        canvas = QgsMapCanvas()
        canvas.resize(400, 300)
        canvas.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
        canvas.setExtent(QgsRectangle(0.0, 0.0, 100.0, 100.0))
        orig_extent = QgsRectangle(canvas.extent())  # the canvas widens it to its own aspect ratio

        layer = QgsVectorLayer("Point?crs=EPSG:4326", "pts", "memory")
        feat = QgsFeature(layer.fields())
        feat.setGeometry(QgsGeometry.fromWkt("POINT(139.7 35.6)"))
        layer.dataProvider().addFeature(feat)
        QgsProject.instance().addMapLayer(layer)
        canvas.setLayers([layer])

        iface = MagicMock()
        iface.mapCanvas.return_value = canvas
        rt = QgisRuntime(iface)

        p_ext = rt.preview_canvas(max_width=200, extent=[1000.0, 2000.0, 3000.0, 4000.0])
        try:
            self.assertTrue(os.path.isfile(p_ext))
            self.assertFalse(QImage(p_ext).isNull())
            self.assertLessEqual(QImage(p_ext).width(), 200)
            self.assertEqual(canvas.extent(), orig_extent)
        finally:
            if os.path.exists(p_ext):
                os.remove(p_ext)

        p_lyr = rt.preview_canvas(max_width=200, layer="pts")
        try:
            self.assertTrue(os.path.isfile(p_lyr))
            self.assertFalse(QImage(p_lyr).isNull())
            self.assertEqual(canvas.extent(), orig_extent)
        finally:
            if os.path.exists(p_lyr):
                os.remove(p_lyr)

        ok_missing, out_missing = rt.execute("preview_canvas(layer='nonexistent_layer')")
        self.assertFalse(ok_missing)
        self.assertIn("not found", out_missing)


if __name__ == "__main__":
    unittest.main()
