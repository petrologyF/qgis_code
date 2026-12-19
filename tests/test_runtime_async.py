"""Headless tests for QgisRuntime.run_async and the execution timeout. Skipped without QGIS."""
import os
import sys
import tempfile
import time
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
    from qgis.core import QgsApplication, QgsFeature, QgsGeometry, QgsProject, QgsVectorLayer
    from qgis.PyQt.QtWidgets import QApplication

    HAS_QGIS = True
except ImportError:
    HAS_QGIS = False


@unittest.skipUnless(HAS_QGIS, "QGIS Python bindings are not available")
class RuntimeAsyncTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qgs = QgsApplication.instance()
        if cls.qgs is None:
            cls.qgs = QgsApplication([], False)
            cls.qgs.initQgis()
        from processing.core.Processing import Processing

        Processing.initialize()

    def setUp(self):
        from qgis_code.core.runtime import QgisRuntime

        self.tmp = tempfile.TemporaryDirectory()
        QgsProject.instance().clear()
        self.runtime = QgisRuntime(MagicMock(), layer_dir=Path(self.tmp.name))

    def tearDown(self):
        QgsProject.instance().clear()
        self.tmp.cleanup()

    def _pump(self, predicate, timeout=20):
        end = time.monotonic() + timeout
        while time.monotonic() < end and not predicate():
            QApplication.processEvents() if QApplication.instance() else self.qgs.processEvents()
            time.sleep(0.02)
        self.assertTrue(predicate(), "timed out waiting for the background task")

    def test_run_async_adds_result_layer(self):
        layer = QgsVectorLayer("Point?crs=EPSG:3857", "pts", "memory")
        feat = QgsFeature()
        feat.setGeometry(QgsGeometry.fromWkt("POINT(0 0)"))
        layer.dataProvider().addFeatures([feat])
        QgsProject.instance().addMapLayer(layer)
        done = []
        tid = self.runtime.run_async("native:buffer", {"INPUT": layer, "DISTANCE": 10, "OUTPUT": "TEMPORARY_OUTPUT"})
        self.runtime.tasks.on_all_done = lambda: done.append(True)
        self._pump(lambda: bool(done))
        ok, report = self.runtime.tasks.take_report()
        self.assertTrue(ok, report)
        self.assertIn(tid, report)
        self.assertEqual(len(QgsProject.instance().mapLayers()), 2)

    def test_unknown_algorithm_raises(self):
        with self.assertRaises(KeyError):
            self.runtime.run_async("nope:nothing", {})

    def test_execute_times_out(self):
        self.runtime.timeout = 1
        ok, out = self.runtime.execute("while True:\n    pass\n")
        self.assertFalse(ok)
        self.assertIn("timed out", out)

    def test_run_async_prints_tid_and_task_status_works_in_namespace(self):
        layer = QgsVectorLayer("Point?crs=EPSG:3857", "pts", "memory")
        feat = QgsFeature()
        feat.setGeometry(QgsGeometry.fromWkt("POINT(0 0)"))
        layer.dataProvider().addFeatures([feat])
        QgsProject.instance().addMapLayer(layer)
        ok, out = self.runtime.execute(
            "tid = run_async('native:buffer', {'INPUT': layer('pts'), 'DISTANCE': 5, 'OUTPUT': 'TEMPORARY_OUTPUT'})\n"
            "print('STATUS', task_status(tid)['state'])"
        )
        self.assertTrue(ok, out)
        self.assertIn("task1", out)
        self.assertIn("STATUS", out)
        self._pump(lambda: self.runtime.tasks.status("task1")["state"] == "ok")
        res = self.runtime.tasks.status("task1", consume=True)
        self.assertEqual(res["state"], "ok")

    def test_collect_task_results_warns_on_temp_raster(self):
        from qgis.core import QgsProcessingContext, QgsRasterLayer

        project = QgsProject.instance()
        context = QgsProcessingContext()
        context.setProject(project)
        temp_tif = Path(self.tmp.name) / "tmp_rast.tif"
        temp_tif.write_bytes(b"")
        rlayer = QgsRasterLayer(str(temp_tif), "tmp_rast", "gdal")
        context.temporaryLayerStore().addMapLayer(rlayer)
        text = self.runtime._collect_task_results(project, context, {"OUTPUT": rlayer.id()})
        self.assertIn("[Warning] Temporary raster layer(s) not persisted to GeoPackage: tmp_rast", text)


if __name__ == "__main__":
    unittest.main()
