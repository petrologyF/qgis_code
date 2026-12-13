"""Headless tests for the qgis_code Processing algorithms. Skipped when QGIS is unavailable."""
import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_QGIS_PREFIX = os.environ.get("QGIS_PREFIX_PATH", r"C:\Program Files\QGIS 3.44.15\apps\qgis-ltr")
_PLUGINS = os.path.join(_QGIS_PREFIX, "python", "plugins")
if os.path.isdir(_PLUGINS) and _PLUGINS not in sys.path:
    sys.path.append(_PLUGINS)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from qgis.core import QgsApplication, QgsFeature, QgsGeometry, QgsVectorLayer

    HAS_QGIS = True
except ImportError:
    HAS_QGIS = False


def _polygon_layer(wkts, crs="EPSG:4326"):
    layer = QgsVectorLayer(f"Polygon?crs={crs}", "test", "memory")
    feats = []
    for wkt in wkts:
        f = QgsFeature()
        f.setGeometry(QgsGeometry.fromWkt(wkt))
        feats.append(f)
    layer.dataProvider().addFeatures(feats)
    return layer


@unittest.skipUnless(HAS_QGIS, "QGIS Python bindings are not available")
class AlgorithmTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qgs = QgsApplication.instance()
        if cls.qgs is None:
            cls.qgs = QgsApplication([], False)
            cls.qgs.initQgis()
        import processing
        from processing.core.Processing import Processing

        Processing.initialize()
        from qgis_code.core.processing_provider import QgisCodeProcessingProvider

        cls.provider = QgisCodeProcessingProvider()
        QgsApplication.processingRegistry().addProvider(cls.provider)
        cls.processing = processing

    def test_validate_reports_problems(self):
        bowtie = "POLYGON((139 35, 140 36, 140 35, 139 36, 139 35))"
        good = "POLYGON((139 35, 139 36, 140 36, 140 35, 139 35))"
        res = self.processing.run("qgis_code:validate_layer", {"INPUT": _polygon_layer([good, bowtie])})
        report = json.loads(res["REPORT"])
        self.assertEqual(report["feature_count"], 2)
        self.assertEqual(report["invalid_geometry"], 1)
        self.assertTrue(report["is_geographic"])
        self.assertFalse(report["ok"])

    def test_prepare_metric_layer_reprojects_to_utm_and_fixes(self):
        bowtie = "POLYGON((139 35, 140 36, 140 35, 139 36, 139 35))"
        layer = _polygon_layer([bowtie])
        res = self.processing.run(
            "qgis_code:prepare_metric_layer",
            {"INPUT": layer, "FIX_GEOMETRIES": True, "OUTPUT": "memory:"},
        )
        self.assertEqual(res["CRS"], "EPSG:32654")
        out = res["OUTPUT"]
        self.assertEqual(out.crs().authid(), "EPSG:32654")
        self.assertTrue(all(f.geometry().isGeosValid() for f in out.getFeatures()))

    def test_prepare_metric_layer_keeps_projected_crs(self):
        layer = _polygon_layer(["POLYGON((0 0, 0 10, 10 10, 10 0, 0 0))"], crs="EPSG:3857")
        res = self.processing.run("qgis_code:prepare_metric_layer", {"INPUT": layer, "OUTPUT": "memory:"})
        self.assertEqual(res["CRS"], "EPSG:3857")


if __name__ == "__main__":
    unittest.main()
