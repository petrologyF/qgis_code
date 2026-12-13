"""Tests for shared memory/skills, session carry-over, and temporary-layer persistence."""
import json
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
    from qgis.core import QgsApplication, QgsFeature, QgsGeometry, QgsPointXY, QgsProject, QgsVectorLayer

    HAS_QGIS = True
except ImportError:
    HAS_QGIS = False

from qgis_code.core.knowledge import MAX_MEMORY_CHARS, Knowledge  # noqa: E402
from qgis_code.core.protocol import SYSTEM_PROMPT, build_prompt  # noqa: E402


class KnowledgeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.k = Knowledge(self.tmp.name)

    def test_remember_dedupes_and_forget_removes(self):
        self.assertEqual(self.k.remember("Use EPSG:6677 for Kanto  data"), "Use EPSG:6677 for Kanto data")
        self.assertEqual(self.k.remember("Use EPSG:6677 for Kanto data"), "")
        self.k.remember("Save outputs as GeoPackage")
        self.assertEqual(self.k.forget("epsg:6677"), 1)
        self.assertEqual(self.k.read_memory(), "- Save outputs as GeoPackage")

    def test_memory_is_trimmed_to_budget_keeping_newest(self):
        for i in range(400):
            self.k.remember(f"fact number {i:04d} " + "x" * 40)
        self.assertLessEqual(len(self.k.read_memory()), MAX_MEMORY_CHARS)
        self.assertIn("fact number 0399", self.k.read_memory())
        self.assertNotIn("fact number 0000", self.k.read_memory())

    def test_memory_survives_a_new_instance(self):
        self.k.remember("Reply in Japanese")
        self.assertIn("Reply in Japanese", Knowledge(self.tmp.name).read_memory())

    def test_skill_roundtrip_and_index(self):
        slug = self.k.save_skill("Buffer & Dissolve!", "Buffer then dissolve", "1. native:buffer\n2. native:dissolve")
        self.assertEqual(slug, "buffer-dissolve")
        self.assertEqual(self.k.load_skill("Buffer & Dissolve!"), "1. native:buffer\n2. native:dissolve")
        self.assertEqual(self.k.skills_index(), [{"name": "buffer-dissolve", "description": "Buffer then dissolve"}])
        self.assertTrue(self.k.delete_skill("buffer-dissolve"))
        self.assertEqual(self.k.skills_index(), [])

    def test_missing_skill_lists_available(self):
        self.k.save_skill("a", "d", "body")
        with self.assertRaises(KeyError) as ctx:
            self.k.load_skill("zzz")
        self.assertIn("a", str(ctx.exception))

    def test_files_are_utf8_lf(self):
        self.k.remember("日本語で回答する")
        self.k.save_skill("x", "説明", "本文")
        for path in (self.k.memory_path, self.k.skills_dir / "x.md"):
            raw = path.read_bytes()
            self.assertNotIn(b"\r\n", raw)
            raw.decode("utf-8")


class PromptTest(unittest.TestCase):
    def test_prompt_includes_shared_context_only_when_given(self):
        bare = json.loads(build_prompt([]))
        self.assertNotIn("memory", bare)
        full = json.loads(build_prompt([], memory="- a", skills=[{"name": "s", "description": "d"}], previous_session="User: hi"))
        self.assertEqual(full["memory"], "- a")
        self.assertEqual(full["skills"][0]["name"], "s")
        self.assertEqual(full["previous_session"], "User: hi")

    def test_system_prompt_no_longer_prefers_temporary_outputs(self):
        self.assertIn("remember(", SYSTEM_PROMPT)
        self.assertIn("GeoPackage", SYSTEM_PROMPT)
        self.assertNotIn("Memory-first", SYSTEM_PROMPT)


@unittest.skipUnless(HAS_QGIS, "QGIS Python bindings are not available")
class QgisPersistenceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qgs = QgsApplication.instance()
        if cls.qgs is None:
            cls.qgs = QgsApplication([], False)
            cls.qgs.initQgis()

    def _memory_layer(self, name="result"):
        layer = QgsVectorLayer("Point?crs=EPSG:4326&field=id:integer", name, "memory")
        feat = QgsFeature(layer.fields())
        feat.setAttributes([7])
        feat.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(139.0, 35.0)))
        layer.dataProvider().addFeatures([feat])
        return layer

    def test_memory_layer_is_saved_to_geopackage_next_to_project(self):
        from qgis_code.core.runtime import persist_temporary_layers

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            project = QgsProject()
            project.setFileName(str(Path(tmp) / "survey.qgz"))
            layer = self._memory_layer()
            project.addMapLayer(layer)
            lid = layer.id()
            done = persist_temporary_layers(project, set(), Path(tmp) / "fallback")
            self.assertEqual(len(done), 1)
            kept = project.mapLayer(lid)
            self.assertEqual(kept.providerType(), "ogr")
            self.assertEqual(kept.name(), "result")
            self.assertEqual(kept.featureCount(), 1)
            self.assertTrue((Path(tmp) / "survey_ai_layers.gpkg").is_file())

    def test_same_name_twice_gets_distinct_tables_and_known_layers_are_skipped(self):
        from qgis_code.core.runtime import persist_temporary_layers

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            project = QgsProject()
            old = self._memory_layer("old")
            project.addMapLayer(old)
            a, b = self._memory_layer("dup"), self._memory_layer("dup")
            project.addMapLayers([a, b])
            done = persist_temporary_layers(project, {old.id()}, Path(tmp))
            self.assertEqual(len(done), 2)
            self.assertEqual(old.providerType(), "memory")
            self.assertNotEqual(a.source(), b.source())
            self.assertEqual(a.featureCount(), 1)
            self.assertEqual(b.featureCount(), 1)

    def test_renderer_is_preserved(self):
        from qgis_code.core.runtime import persist_temporary_layers

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            project = QgsProject()
            layer = self._memory_layer()
            layer.renderer().symbol().setColor(layer.renderer().symbol().color().__class__(255, 0, 0))
            project.addMapLayer(layer)
            persist_temporary_layers(project, set(), Path(tmp))
            self.assertEqual(layer.renderer().symbol().color().red(), 255)
            self.assertEqual(layer.renderer().symbol().color().green(), 0)


class SessionDigestTest(unittest.TestCase):
    @unittest.skipUnless(HAS_QGIS, "QGIS Python bindings are not available")
    def test_digest_keeps_conversation_and_skips_bridge_noise(self):
        from qgis_code.core.session import session_digest

        payload = {"messages": [
            {"role": "You", "text": "Buffer the roads by 50 m"},
            {"role": "QGIS output", "text": "added: buffer"},
            {"role": "Claude Code", "text": "Done, layer 'roads_buf' created."},
        ]}
        digest = session_digest(payload)
        self.assertIn("User: Buffer the roads by 50 m", digest)
        self.assertIn("Assistant: Done", digest)
        self.assertNotIn("added: buffer", digest)


if __name__ == "__main__":
    unittest.main()
