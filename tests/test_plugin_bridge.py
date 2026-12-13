"""Tests for qgis_code plugin() bridge and geol_route_mapper integration."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_QGIS_PREFIX = os.environ.get("QGIS_PREFIX_PATH", r"C:\Program Files\QGIS 3.44.15\apps\qgis-ltr")
_PLUGINS = os.path.join(_QGIS_PREFIX, "python", "plugins")
if os.path.isdir(_PLUGINS) and _PLUGINS not in sys.path:
    sys.path.append(_PLUGINS)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import qgis.utils
    from qgis.core import QgsApplication, QgsProject

    HAS_QGIS = True
except ImportError:
    HAS_QGIS = False


class PluginPromptTest(unittest.TestCase):
    def test_system_prompt_documents_plugin_and_geol_route_mapper(self):
        from qgis_code.core.protocol import SYSTEM_PROMPT

        self.assertIn("plugin(name)", SYSTEM_PROMPT)
        self.assertIn("geol_route_mapper", SYSTEM_PROMPT)


@unittest.skipUnless(HAS_QGIS, "QGIS Python bindings are not available")
class PluginBridgeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qgs = QgsApplication.instance()
        if cls.qgs is None:
            cls.qgs = QgsApplication([], False)
            cls.qgs.initQgis()

    def setUp(self):
        from qgis_code.core.runtime import QgisRuntime

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        QgsProject.instance().clear()
        self.runtime = QgisRuntime(MagicMock(), layer_dir=Path(self.tmp.name))

    def test_resolve_plugin_and_execute_via_runtime(self):
        fake_api = SimpleNamespace(describe=lambda: {"generate_basemap(...)": "ok"})
        fake_plugin = SimpleNamespace(api=fake_api)
        with patch.object(qgis.utils, "plugins", {"geol_route_mapper": fake_plugin}):
            self.assertIs(self.runtime.resolve_plugin("geol_route_mapper"), fake_plugin)
            self.assertIs(self.runtime.resolve_plugin("Geol_Route_Mapper"), fake_plugin)
            ok, out = self.runtime.execute("print(plugin('geol_route_mapper').api.describe())")
            self.assertTrue(ok, out)
            self.assertIn("generate_basemap", out)

            with self.assertRaises(KeyError) as ctx:
                self.runtime.resolve_plugin("missing_plugin")
            self.assertIn("geol_route_mapper", str(ctx.exception))

    def test_environment_snapshot_includes_active_plugins(self):
        from qgis_code.core.session import environment_snapshot

        with patch.object(qgis.utils, "plugins", {"geol_route_mapper": object(), "qgis_code": object()}):
            snap = environment_snapshot()
        self.assertEqual(snap["environment"]["active_plugins"], ["geol_route_mapper", "qgis_code"])


if __name__ == "__main__":
    unittest.main()
