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


if __name__ == "__main__":
    unittest.main()
