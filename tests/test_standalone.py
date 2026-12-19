"""Tests for headless standalone helpers without QGIS iface or UI."""
import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_QGIS_PREFIX = os.environ.get("QGIS_PREFIX_PATH", r"C:\Program Files\QGIS 3.44.15\apps\qgis-ltr")
_PLUGINS = os.path.join(_QGIS_PREFIX, "python", "plugins")
if os.path.isdir(_PLUGINS) and _PLUGINS not in sys.path:
    sys.path.append(_PLUGINS)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from qgis.core import (
        QgsApplication,
        QgsFeature,
        QgsGeometry,
        QgsLayoutItemLabel,
        QgsLayoutPoint,
        QgsLayoutSize,
        QgsPointXY,
        QgsPrintLayout,
        QgsProject,
        QgsUnitTypes,
        QgsVectorLayer,
    )

    HAS_QGIS = True
except ImportError:  # pure Python environment
    HAS_QGIS = False


@unittest.skipUnless(HAS_QGIS, "QGIS Python bindings are not available")
class StandaloneTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QgsApplication.instance() or QgsApplication([], True)
        cls.app.initQgis()

    def setUp(self):
        QgsProject.instance().clear()

    def tearDown(self):
        from qgis_code.core.standalone import helpers

        helpers.cleanup()
        QgsProject.instance().clear()

    def _write_tiny_project(self, directory):
        project = QgsProject.instance()
        project.clear()

        layer = QgsVectorLayer("Point?crs=EPSG:4326&field=cat:string&field=val:double", "points", "memory")
        feats = []
        for idx, (cat, val) in enumerate([("a", 1.0), ("b", 2.0), ("a", 3.0)]):
            feat = QgsFeature(layer.fields())
            feat.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(139.7 + idx * 0.01, 35.7)))
            feat.setAttributes([cat, val])
            feats.append(feat)
        layer.dataProvider().addFeatures(feats)
        project.addMapLayer(layer)

        layout = QgsPrintLayout(project)
        layout.initializeDefaults()
        layout.setName("Test Layout")
        label = QgsLayoutItemLabel(layout)
        label.setText("Standalone")
        label.attemptMove(QgsLayoutPoint(10, 10, QgsUnitTypes.LayoutMillimeters))
        label.attemptResize(QgsLayoutSize(40, 15, QgsUnitTypes.LayoutMillimeters))
        layout.addLayoutItem(label)
        project.layoutManager().addLayout(layout)

        qgz_path = Path(directory) / "tiny.qgz"
        self.assertTrue(project.write(str(qgz_path)))
        project.clear()
        return qgz_path

    def test_open_project_summary_and_export_layout(self):
        from qgis_code.core.standalone import helpers, open_project

        with tempfile.TemporaryDirectory() as tmp:
            qgz_path = self._write_tiny_project(tmp)
            self.assertEqual(len(QgsProject.instance().mapLayers()), 0)

            proj = open_project(qgz_path)
            self.assertIs(proj, QgsProject.instance())
            self.assertEqual(len(proj.mapLayers()), 1)

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                helpers.summary()
            out = buf.getvalue()
            self.assertIn("tiny.qgz", out)
            self.assertIn("points", out)

            out_png = Path(tmp) / "exported.png"
            result_path = helpers.export_layout("Test Layout", str(out_png), dpi=72)
            self.assertEqual(result_path, str(out_png))
            self.assertTrue(out_png.is_file())
            self.assertGreater(out_png.stat().st_size, 0)

    def test_pure_helpers_and_canvas_errors(self):
        from qgis_code.core.standalone import helpers, open_project

        with self.assertRaises(FileNotFoundError):
            open_project("nonexistent_project_file.qgz")

        self.assertEqual(helpers.utm_epsg(139.7, 35.7), 32654)
        info = helpers.alg_info("native:buffer")
        self.assertEqual(info["id"], "native:buffer")

        with tempfile.TemporaryDirectory() as tmp:
            qgz_path = self._write_tiny_project(tmp)
            open_project(qgz_path)
            lyr = helpers.layer("points")
            self.assertEqual(lyr.name(), "points")
            helpers.style_categorized("points", "cat")
            helpers.style_graduated("points", "val", classes=2, mode="equal")

        with self.assertRaises(RuntimeError) as ctx_canvas:
            helpers.preview_canvas()
        self.assertIn("standalone", str(ctx_canvas.exception))

        with self.assertRaises(RuntimeError) as ctx_plugin:
            helpers.plugin("qgis_code")
        self.assertIn("standalone", str(ctx_plugin.exception))
