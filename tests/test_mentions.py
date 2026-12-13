"""Unit tests for composer @-mentions (pure Python)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from qgis_code.core.mentions import (  # noqa: E402
    build_context,
    current_mention_prefix,
    find_mentions,
    format_area,
    format_point,
    quote_if_needed,
)


class TestMentions(unittest.TestCase):
    def test_find_mentions(self):
        text = '@rivers と @"land use" を重ね、@rivers、@point(1, 2 EPSG:4326) mail me@example.com'
        self.assertEqual(find_mentions(text), ["rivers", "land use"])

    def test_current_prefix(self):
        self.assertEqual(current_mention_prefix("buffer @riv"), (7, "riv"))
        self.assertEqual(current_mention_prefix("@"), (0, ""))
        self.assertIsNone(current_mention_prefix("buffer @riv "))
        self.assertIsNone(current_mention_prefix("me@example"))

    def test_quote(self):
        self.assertEqual(quote_if_needed("a b"), '@"a b"')
        self.assertEqual(quote_if_needed("河川"), "@河川")

    def test_format(self):
        self.assertEqual(format_point(1, 2, "EPSG:4326"), "@point(1.000000, 2.000000 EPSG:4326)")
        self.assertIn("@area(", format_area(0, 1, 2, 3, "EPSG:3857"))

    def test_build_context(self):
        infos = {"Rivers": {"id": "r1", "name": "Rivers", "kind": "vector", "geometry": "LineString",
                            "crs": "EPSG:4326", "count": 12, "fields": ["name", "len"]}}
        ctx = build_context("clip @rivers by @nothing", infos)
        self.assertIn('id=r1', ctx)
        self.assertIn("12 features", ctx)
        self.assertIn("@nothing: no layer", ctx)
        self.assertEqual(build_context("no mentions", infos), "")


if __name__ == "__main__":
    unittest.main()
