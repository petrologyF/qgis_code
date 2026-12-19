"""Tests for shared memory/skills and temporary-layer persistence."""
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

    def test_crlf_skill_non_ascii_and_oversized_fact_guard(self):
        self.k.remember("Keep me")
        with self.assertRaises(ValueError):
            self.k.remember("x" * (MAX_MEMORY_CHARS + 10))
        self.assertIn("Keep me", self.k.read_memory())

        self.k.skills_dir.mkdir(parents=True, exist_ok=True)
        (self.k.skills_dir / "crlf.md").write_bytes(b"description: desc\r\n\r\nline1\r\nline2\r\n")
        self.assertEqual(self.k.load_skill("crlf"), "line1\nline2")

        s1 = self.k.save_skill("露頭観察", "説明", "手順1\r\n手順2")
        self.assertTrue(s1.startswith("skill-"))
        self.assertEqual(self.k.load_skill("露頭観察"), "手順1\n手順2")

        long_a = self.k.save_skill("a" * 65 + "1", "d1", "b1")
        long_b = self.k.save_skill("a" * 65 + "2", "d2", "b2")
        self.assertNotEqual(long_a, long_b)
        self.assertEqual(self.k.load_skill("a" * 65 + "1"), "b1")
        self.assertEqual(self.k.load_skill("a" * 65 + "2"), "b2")

    def test_save_skill_prevents_slug_collision_but_allows_same_name(self):
        self.k.save_skill("My Skill", "desc1", "body1")
        with self.assertRaises(ValueError):
            self.k.save_skill("my-skill", "desc2", "body2")
        self.assertEqual(self.k.load_skill("My Skill"), "body1")

        # Re-saving under the exact same name is allowed.
        self.k.save_skill("My Skill", "desc1 updated", "body1 updated")
        self.assertEqual(self.k.load_skill("My Skill"), "body1 updated")

        # Legacy skill files without a name: header are treated as same-name.
        self.k.skills_dir.mkdir(parents=True, exist_ok=True)
        (self.k.skills_dir / "legacy.md").write_text("description: old\n\nold body\n", encoding="utf-8")
        self.k.save_skill("legacy", "new", "new body")
        self.assertEqual(self.k.load_skill("legacy"), "new body")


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

    def test_case_insensitive_gpkg_table_collision_and_handle_closure(self):
        from qgis_code.core.runtime import _gpkg_layer_names, persist_temporary_layers

        with tempfile.TemporaryDirectory() as tmp:
            project = QgsProject()
            a, b = self._memory_layer("Roads"), self._memory_layer("roads")
            project.addMapLayers([a, b])
            done = persist_temporary_layers(project, set(), Path(tmp))
            self.assertEqual(len(done), 2)
            self.assertNotEqual(a.source(), b.source())
            gpkg = Path(tmp) / "unsaved_project_ai_layers.gpkg"
            self.assertEqual(len(_gpkg_layer_names(gpkg)), 2)
            # Release OGR layer references before TemporaryDirectory cleanup (verifies SQLite handle closed).
            project.clear()

    def test_persist_surfaces_errors_and_rolls_back_invalid_datasource(self):
        from unittest.mock import patch
        from qgis.core import QgsVectorFileWriter
        from qgis_code.core.runtime import persist_temporary_layers

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            project = QgsProject()
            layer = self._memory_layer("bad")
            project.addMapLayer(layer)
            orig_src = layer.source()
            errors = []
            with patch.object(
                QgsVectorFileWriter,
                "writeAsVectorFormatV3",
                return_value=(QgsVectorFileWriter.ErrCreateLayer, "mock write error", "", ""),
            ):
                done = persist_temporary_layers(project, set(), Path(tmp), errors=errors)
            self.assertEqual(done, [])
            self.assertTrue(any("mock write error" in e for e in errors))
            self.assertEqual(layer.source(), orig_src)
            self.assertTrue(layer.isValid())

    def test_unsaved_gpkg_migrates_next_to_saved_project(self):
        from unittest.mock import MagicMock
        from qgis_code.core.runtime import QgisRuntime, persist_temporary_layers

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            project = QgsProject.instance()
            project.clear()
            try:
                rt = QgisRuntime(MagicMock(), layer_dir=Path(tmp) / "fallback")
                layer = self._memory_layer("pts")
                project.addMapLayer(layer)
                persist_temporary_layers(project, set(), rt.layer_dir)
                self.assertIn("unsaved_project_ai_layers.gpkg", layer.source())
                qgz_path = Path(tmp) / "saved_proj.qgz"
                self.assertTrue(project.write(str(qgz_path)))
                self.assertIn("saved_proj_ai_layers.gpkg", layer.source())
                self.assertTrue((Path(tmp) / "saved_proj_ai_layers.gpkg").is_file())
            finally:
                rt.cleanup()
                project.clear()

    def test_migrate_two_memory_layers_no_duplicate_tables(self):
        from unittest.mock import MagicMock
        from qgis_code.core.runtime import QgisRuntime, _gpkg_layer_names, persist_temporary_layers

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            project = QgsProject.instance()
            project.clear()
            rt = QgisRuntime(MagicMock(), layer_dir=Path(tmp) / "fallback")
            try:
                lyr_a = self._memory_layer("A")
                lyr_b = self._memory_layer("B")
                project.addMapLayers([lyr_a, lyr_b])
                persist_temporary_layers(project, set(), rt.layer_dir)
                qgz_path = Path(tmp) / "two_layers.qgz"
                self.assertTrue(project.write(str(qgz_path)))
                target_gpkg = Path(tmp) / "two_layers_ai_layers.gpkg"
                self.assertEqual(_gpkg_layer_names(target_gpkg), {"A", "B"})
                self.assertTrue(lyr_a.isValid())
                self.assertTrue(lyr_b.isValid())
                self.assertIn("two_layers_ai_layers.gpkg|layername=A", lyr_a.source())
                self.assertIn("two_layers_ai_layers.gpkg|layername=B", lyr_b.source())
            finally:
                rt.cleanup()
                project.clear()

    def test_cleanup_disconnects_project_saved_and_removes_snapshots(self):
        from unittest.mock import MagicMock, patch
        from qgis_code.core.runtime import QgisRuntime
        from qgis_code.core.snapshot import cleanup_temp_files

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            project = QgsProject.instance()
            project.clear()
            rt = QgisRuntime(MagicMock(), layer_dir=Path(tmp) / "fallback")
            try:
                snap = rt.take_snapshot()
                self.assertIsNotNone(snap)
                self.assertTrue(Path(snap).is_file())
                rt.cleanup()
                rt.cleanup()  # idempotent
                self.assertFalse(Path(snap).is_file())
                with patch.object(rt, "_on_project_saved") as mock_saved:
                    project.write(str(Path(tmp) / "after_cleanup.qgz"))
                    mock_saved.assert_not_called()
            finally:
                project.clear()

            # Snapshot TTL and max-5 retention in project_dir without touching other files.
            proj_dir = Path(tmp) / "proj"
            proj_dir.mkdir()
            other = proj_dir / "other.qgz"
            other.write_text("keep", encoding="utf-8")
            now = 1_700_000_000.0
            os.utime(other, (now - 100_000, now - 100_000))
            snaps = []
            for i in range(7):
                p = proj_dir / f"qgis_code_snap_{i}.qgz"
                p.write_text(f"s{i}", encoding="utf-8")
                mtime = now - (i * 100) if i < 5 else now - 10_000 - i
                os.utime(p, (mtime, mtime))
                snaps.append(p)
            with patch("qgis_code.core.snapshot.time.time", return_value=now):
                removed = cleanup_temp_files(max_age_sec=3600, temp_dir=Path(tmp) / "empty_tmp", project_dir=proj_dir)
            self.assertEqual(removed, 2)
            self.assertTrue(other.is_file())
            remaining = sorted(p.name for p in proj_dir.glob("qgis_code_snap_*.qgz"))
            self.assertEqual(remaining, [f"qgis_code_snap_{i}.qgz" for i in range(5)])


if __name__ == "__main__":
    unittest.main()
