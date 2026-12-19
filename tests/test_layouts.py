"""Tests for layout_info(), broken reference warnings, and reload_layers(). Skipped when QGIS is unavailable."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_QGIS_PREFIX = os.environ.get("QGIS_PREFIX_PATH", r"C:\Program Files\QGIS 3.44.15\apps\qgis-ltr")
_PLUGINS = os.path.join(_QGIS_PREFIX, "python", "plugins")
if os.path.isdir(_PLUGINS) and _PLUGINS not in sys.path:
    sys.path.append(_PLUGINS)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from qgis.core import (
        QgsApplication,
        QgsLayoutItemLegend,
        QgsLayoutItemMap,
        QgsPrintLayout,
        QgsProject,
        QgsVectorLayer,
    )

    HAS_QGIS = True
except ImportError:
    HAS_QGIS = False


@unittest.skipUnless(HAS_QGIS, "QGIS Python bindings are not available")
class LayoutsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QgsApplication.instance() or QgsApplication([], True)
        cls.app.initQgis()

    def setUp(self):
        QgsProject.instance().clear()

    def tearDown(self):
        QgsProject.instance().clear()

    def _add_layout_with_map_and_legend(self, name="Map A4", layers=None, keep_layer_set=True):
        project = QgsProject.instance()
        layout = QgsPrintLayout(project)
        layout.initializeDefaults()
        layout.setName(name)

        map_item = QgsLayoutItemMap(layout)
        map_item.setId("main_map")
        map_item.setKeepLayerSet(keep_layer_set)
        if layers is not None:
            map_item.setLayers(layers)
        layout.addLayoutItem(map_item)

        legend = QgsLayoutItemLegend(layout)
        legend.setId("main_legend")
        legend.setAutoUpdateModel(False)
        legend.setLinkedMap(map_item)
        layout.addLayoutItem(legend)

        project.layoutManager().addLayout(layout)
        return layout, map_item, legend

    def test_list_and_layout_info_structure(self):
        from qgis_code.core.layouts import layout_info, list_layouts
        from qgis_code.core.runtime import QgisRuntime

        project = QgsProject.instance()
        lyr = QgsVectorLayer("Point?crs=EPSG:4326", "pts", "memory")
        project.addMapLayer(lyr)
        self._add_layout_with_map_and_legend("Map A4", layers=[lyr], keep_layer_set=True)

        self.assertEqual(list_layouts(project), ["Map A4"])
        info = layout_info(project, "Map A4")
        self.assertEqual(info["name"], "Map A4")
        self.assertEqual(info["missing"], [])
        self.assertEqual(len(info["maps"]), 1)
        m = info["maps"][0]
        self.assertEqual(m["id"], "main_map")
        self.assertTrue(m["keep_layer_set"])
        self.assertEqual(m["layers"], [{"id": lyr.id(), "name": "pts"}])
        self.assertFalse(m["follow_canvas"])

        self.assertEqual(len(info["legends"]), 1)
        leg = info["legends"][0]
        self.assertEqual(leg["id"], "main_legend")
        self.assertFalse(leg["auto_update"])
        self.assertTrue(leg["linked_map"])

        ok, out = QgisRuntime(None).execute("layout_info()")
        self.assertTrue(ok, out)
        self.assertIn("Layout: Map A4", out)
        self.assertIn("keepLayerSet=True", out)
        self.assertIn("autoUpdate=False", out)

    def test_unknown_layout_raises_key_error(self):
        from qgis_code.core.layouts import layout_info

        self._add_layout_with_map_and_legend("Existing")
        with self.assertRaises(KeyError) as ctx:
            layout_info(QgsProject.instance(), "MissingLayout")
        self.assertIn("Existing", str(ctx.exception))

    def test_pinned_removed_layer_reported_as_missing(self):
        from qgis_code.core.layouts import layout_info
        from qgis_code.core.runtime import QgisRuntime

        project = QgsProject.instance()
        lyr = QgsVectorLayer("Point?crs=EPSG:4326", "temp_pts", "memory")
        project.addMapLayer(lyr)
        removed_id = lyr.id()
        _, map_item, legend = self._add_layout_with_map_and_legend(
            "BrokenMap", layers=[lyr], keep_layer_set=True
        )
        map_name = map_item.displayName()
        leg_name = legend.displayName()

        project.removeMapLayer(removed_id)

        info = layout_info(project, "BrokenMap")
        self.assertIn(removed_id, info["missing"])

        rt = QgisRuntime(None)
        ok, out = rt.execute("summary()")
        self.assertTrue(ok, out)
        self.assertIn("Layouts: BrokenMap", out)
        self.assertIn(
            f"WARNING: layout 'BrokenMap' legend '{leg_name}' references missing layer id {removed_id}",
            out,
        )

        ok_c, out_c = rt.execute("summary(compact=True)")
        self.assertTrue(ok_c, out_c)
        self.assertIn("Layouts: BrokenMap", out_c)
        self.assertIn(removed_id, out_c)

        # Also verify map-item missing-reference warning path when LayerSet retains a stale ID.
        with patch("qgis_code.core.layouts._map_pinned_layer_ids", return_value=[removed_id]):
            info_m = layout_info(project, "BrokenMap")
            self.assertIn(removed_id, info_m["maps"][0]["missing"])
            ok_m, out_m = rt.execute("summary()")
            self.assertTrue(ok_m, out_m)
            self.assertIn(
                f"WARNING: layout 'BrokenMap' map '{map_name}' references missing layer id {removed_id}",
                out_m,
            )

    def test_no_layouts_adds_nothing_to_summary(self):
        from qgis_code.core.runtime import QgisRuntime

        lyr = QgsVectorLayer("Point?crs=EPSG:4326", "pts", "memory")
        QgsProject.instance().addMapLayer(lyr)
        ok, out = QgisRuntime(None).execute("summary()")
        self.assertTrue(ok, out)
        self.assertNotIn("Layouts:", out)
        self.assertNotIn("WARNING:", out)

    def test_save_project_safe_prints_counts_and_warnings(self):
        from qgis_code.core.runtime import QgisRuntime

        project = QgsProject.instance()
        lyr = QgsVectorLayer("Point?crs=EPSG:4326", "pts", "memory")
        project.addMapLayer(lyr)
        removed_id = lyr.id()
        self._add_layout_with_map_and_legend("Sheet1", layers=[lyr], keep_layer_set=True)
        project.removeMapLayer(removed_id)

        rt = QgisRuntime(None)
        with tempfile.TemporaryDirectory() as tmp:
            proj_path = Path(tmp) / "test.qgz"
            ok, out = rt.execute(f"ret = save_project_safe({str(proj_path)!r})\nprint('RET=' + ret)")
            self.assertTrue(ok, out)
            self.assertIn(f"Saved {proj_path}: 0 layers, 1 layouts", out)
            self.assertIn(f"references missing layer id {removed_id}", out)
            self.assertIn(f"RET={proj_path}", out)

    def test_reload_layers_returns_count(self):
        from qgis_code.core.runtime import QgisRuntime

        project = QgsProject.instance()
        a = QgsVectorLayer("Point?crs=EPSG:4326", "a", "memory")
        b = QgsVectorLayer("Point?crs=EPSG:4326", "b", "memory")
        project.addMapLayers([a, b])

        rt = QgisRuntime(None)
        with patch.object(QgsVectorLayer, "reload") as mock_reload, patch.object(
            QgsVectorLayer, "triggerRepaint"
        ) as mock_repaint:
            ok_all, out_all = rt.execute("print('COUNT=' + str(reload_layers()))")
            self.assertTrue(ok_all, out_all)
            self.assertIn("COUNT=2", out_all)
            self.assertEqual(mock_reload.call_count, 2)
            self.assertEqual(mock_repaint.call_count, 2)

            mock_reload.reset_mock()
            mock_repaint.reset_mock()
            ok_one, out_one = rt.execute("print('COUNT=' + str(reload_layers(['a'])))")
            self.assertTrue(ok_one, out_one)
            self.assertIn("COUNT=1", out_one)
            self.assertEqual(mock_reload.call_count, 1)
            self.assertEqual(mock_repaint.call_count, 1)


if __name__ == "__main__":
    unittest.main()
