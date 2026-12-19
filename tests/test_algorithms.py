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

    def test_prepare_metric_layer_converts_feet_crs_and_rejects_empty_auto_utm(self):
        from qgis.core import QgsProcessingException

        feet_layer = _polygon_layer(
            ["POLYGON((6000000 2000000, 6000100 2000000, 6000100 2000100, 6000000 2000100, 6000000 2000000))"],
            crs="EPSG:2227",
        )
        res = self.processing.run("qgis_code:prepare_metric_layer", {"INPUT": feet_layer, "OUTPUT": "memory:"})
        self.assertNotEqual(res["CRS"], "EPSG:2227")
        self.assertTrue(res["OUTPUT"].crs().authid().startswith("EPSG:326"))

        empty_layer = _polygon_layer([], crs="EPSG:4326")
        with self.assertRaises(QgsProcessingException):
            self.processing.run("qgis_code:prepare_metric_layer", {"INPUT": empty_layer, "OUTPUT": "memory:"})

    def test_validate_layer_canceled_sets_ok_false(self):
        from qgis.core import QgsProcessingFeedback

        layer = _polygon_layer(["POLYGON((139 35, 139 36, 140 36, 140 35, 139 35))"])
        fb = QgsProcessingFeedback()
        fb.cancel()
        res = self.processing.run("qgis_code:validate_layer", {"INPUT": layer}, feedback=fb)
        report = json.loads(res["REPORT"])
        self.assertTrue(report["canceled"])
        self.assertFalse(report["ok"])

    def test_prepare_metric_layer_bowtie_is_multipolygon_and_skips_non_matching_collection(self):
        from qgis.core import QgsProcessingException, QgsProcessingFeedback, QgsWkbTypes

        bowtie = "POLYGON((139 35, 140 36, 140 35, 139 36, 139 35))"
        collapsed_line = "POLYGON((139 35, 140 35, 140 35, 139 35))"
        spike_poly = "POLYGON((139 35, 140 35, 140 36, 139.5 36, 139.5 37, 139.5 36, 139 36, 139 35))"
        layer = _polygon_layer([bowtie, collapsed_line, spike_poly])
        warnings = []
        fb = QgsProcessingFeedback()
        fb.pushWarning = lambda msg: warnings.append(msg)
        res = self.processing.run(
            "qgis_code:prepare_metric_layer",
            {"INPUT": layer, "FIX_GEOMETRIES": True, "OUTPUT": "memory:"},
            feedback=fb,
        )
        out = res["OUTPUT"]
        self.assertEqual(QgsWkbTypes.geometryType(out.wkbType()), QgsWkbTypes.PolygonGeometry)
        self.assertTrue(QgsWkbTypes.isMultiType(out.wkbType()))
        self.assertEqual(out.featureCount(), 2)
        self.assertEqual(res["SKIPPED_FEATURES"], 1)
        self.assertTrue(any("Skipped 1" in w for w in warnings))
        for feat in out.getFeatures():
            self.assertTrue(feat.geometry().isGeosValid())
            self.assertTrue(feat.geometry().isMultipart())

        fb_cancel = QgsProcessingFeedback()
        fb_cancel.cancel()
        with self.assertRaises(QgsProcessingException):
            self.processing.run("qgis_code:prepare_metric_layer", {"INPUT": layer, "OUTPUT": "memory:"}, feedback=fb_cancel)


if __name__ == "__main__":
    unittest.main()
