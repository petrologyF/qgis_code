"""Unit tests for pure geodesy helpers."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from qgis_code.core.geoutil import utm_epsg  # noqa: E402


class TestUtm(unittest.TestCase):
    def test_zones(self):
        self.assertEqual(utm_epsg(139.77, 35.68), 32654)  # Tokyo
        self.assertEqual(utm_epsg(137.9, 36.2), 32653)  # Nagano
        self.assertEqual(utm_epsg(-0.1, 51.5), 32630)  # London
        self.assertEqual(utm_epsg(151.2, -33.9), 32756)  # Sydney
        self.assertEqual(utm_epsg(180, 0), 32660)

    def test_out_of_range(self):
        with self.assertRaises(ValueError):
            utm_epsg(200, 0)


if __name__ == "__main__":
    unittest.main()
