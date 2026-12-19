"""Tests for the repoint_layer namespace helper. Skipped when QGIS is unavailable."""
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
        QgsProject,
        QgsVectorFileWriter,
        QgsVectorLayer,
    )

    HAS_QGIS = True
except ImportError:  # pure Python environment
    HAS_QGIS = False


@unittest.skipUnless(HAS_QGIS, "QGIS Python bindings are not available")
class RepointLayerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QgsApplication.instance() or QgsApplication([], True)
        cls.app.initQgis()

    def setUp(self):
        QgsProject.instance().clear()

    def tearDown(self):
        QgsProject.instance().clear()

    @staticmethod
    def _make_point_layer(name="pts"):
        layer = QgsVectorLayer("Point?crs=EPSG:4326&field=name:string", name, "memory")
        feat = QgsFeature(layer.fields())
        feat.setAttributes(["a"])
        feat.setGeometry(QgsGeometry.fromWkt("POINT(139.7 35.6)"))
        layer.dataProvider().addFeature(feat)
        QgsProject.instance().addMapLayer(layer)
        return layer

    def test_repoint_memory_to_gpkg_success(self):
        from qgis_code.core.runtime import QgisRuntime

        layer = self._make_point_layer("pts")
        with tempfile.TemporaryDirectory() as tmp:
            gpkg_path = Path(tmp) / "pts.gpkg"
            opts = QgsVectorFileWriter.SaveVectorOptions()
            opts.driverName = "GPKG"
            opts.layerName = "pts"
            err, _ = QgsVectorFileWriter.writeAsVectorFormatV3(
                layer, str(gpkg_path), QgsProject.instance().transformContext(), opts
            )[:2]
            self.assertEqual(err, QgsVectorFileWriter.NoError)

            gpkg_src = f"{gpkg_path}|layername=pts"
            rt = QgisRuntime(None)
            ok, out = rt.execute(f"repoint_layer('pts', {gpkg_src!r}, provider='ogr')")
            self.assertTrue(ok, out)
            self.assertIn("Repointed 'pts':", out)
            self.assertIn("valid=True", out)
            self.assertIn("visible=True", out)
            self.assertEqual(layer.providerType(), "ogr")
            self.assertTrue(layer.isValid())
            self.assertEqual(layer.featureCount(), 1)
            QgsProject.instance().clear()

    def test_repoint_failure_restores_old_source_and_raises(self):
        from qgis_code.core.runtime import QgisRuntime

        mem_layer = self._make_point_layer("pts")
        with tempfile.TemporaryDirectory() as tmp:
            gpkg_path = Path(tmp) / "pts.gpkg"
            opts = QgsVectorFileWriter.SaveVectorOptions()
            opts.driverName = "GPKG"
            opts.layerName = "pts"
            err, _ = QgsVectorFileWriter.writeAsVectorFormatV3(
                mem_layer, str(gpkg_path), QgsProject.instance().transformContext(), opts
            )[:2]
            self.assertEqual(err, QgsVectorFileWriter.NoError)

            QgsProject.instance().clear()
            gpkg_src = f"{gpkg_path}|layername=pts"
            layer = QgsVectorLayer(gpkg_src, "pts", "ogr")
            self.assertTrue(layer.isValid())
            QgsProject.instance().addMapLayer(layer)

            old_source = layer.source()
            old_provider = layer.providerType()
            rt = QgisRuntime(None)

            bad_path = str(Path(tmp) / "nonexistent.gpkg")
            with self.assertRaises(RuntimeError) as ctx:
                rt.repoint_layer("pts", bad_path, provider="ogr")
            msg = str(ctx.exception)
            self.assertIn(old_source, msg)
            self.assertIn(bad_path, msg)

            self.assertTrue(layer.isValid())
            self.assertEqual(layer.source(), old_source)
            self.assertEqual(layer.providerType(), old_provider)
            self.assertEqual(layer.featureCount(), 1)
            QgsProject.instance().clear()

    def test_repoint_unknown_layer_raises_key_error(self):
        from qgis_code.core.runtime import QgisRuntime

        rt = QgisRuntime(None)
        with self.assertRaises(KeyError):
            rt.repoint_layer("missing_layer", "anything.gpkg", provider="ogr")


if __name__ == "__main__":
    unittest.main()
