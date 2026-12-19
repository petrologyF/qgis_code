"""Compact project summary and small canvas previews. Skipped when QGIS is unavailable."""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock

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

    def test_take_snapshot_uses_project_dir_when_saved(self):
        import tempfile
        from qgis_code.core.runtime import QgisRuntime

        with tempfile.TemporaryDirectory() as tmp:
            qgz = Path(tmp) / "proj.qgz"
            QgsProject.instance().setFileName(str(qgz))
            snap = QgisRuntime(None).take_snapshot()
            try:
                self.assertIsNotNone(snap)
                self.assertEqual(Path(snap).parent.resolve(), Path(tmp).resolve())
            finally:
                if snap and os.path.exists(snap):
                    os.remove(snap)


if __name__ == "__main__":
    unittest.main()
