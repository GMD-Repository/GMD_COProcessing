"""Step D rules of the GeoPackage writer: region_code source fields, deterministic map_uuid, geometry repair."""
import unittest

from qgis.core import QgsGeometry

from _earf_v2.db.gpkg_manager import derived_map_uuid, repaired_polygon, source_region_code


class RegionCodeTest(unittest.TestCase):
    def test_source_field_names_any_case(self):
        self.assertEqual(source_region_code({"region_code": "08"}), "08")
        self.assertEqual(source_region_code({"REG_CODE": 6.0}), "6")
        self.assertEqual(source_region_code({"RegCode": "13"}), "13")

    def test_empty_or_null_is_no_code(self):
        self.assertEqual(source_region_code({"region_code": None, "region": "Region VI"}), "")
        self.assertEqual(source_region_code({"region_code": "NULL"}), "")
        self.assertEqual(source_region_code({}), "")


class MapUuidTest(unittest.TestCase):
    def test_same_inputs_same_id(self):
        a = derived_map_uuid("u-1", "00401013003000", 1)
        self.assertEqual(a, derived_map_uuid("u-1", "00401013003000", 1))
        self.assertNotEqual(a, derived_map_uuid("u-1", "00401013004000", 1))
        self.assertNotEqual(a, derived_map_uuid("u-1", "00401013003000", 2))


class GeometryRepairTest(unittest.TestCase):
    def test_valid_polygon_unchanged(self):
        g = QgsGeometry.fromWkt("POLYGON((0 0,10 0,10 10,0 10,0 0))")
        out, kind, _ = repaired_polygon(g)
        self.assertEqual(kind, "")
        self.assertTrue(out.equals(g))

    def test_small_self_intersection_repaired(self):
        g = QgsGeometry.fromWkt("POLYGON((0 0,10 0,10 10,5.1 10,4.9 10.1,4.9 9.9,5.1 10.1,0 10,0 0))")
        out, kind, detail = repaired_polygon(g)
        self.assertEqual(kind, "GEOMETRY_REPAIRED")
        self.assertTrue(out.isGeosValid())
        self.assertIn("area change", detail)

    def test_large_area_change_keeps_original(self):
        bowtie = QgsGeometry.fromWkt("POLYGON((0 0,2 2,2 0,0 2,0 0))")
        out, kind, _ = repaired_polygon(bowtie)
        self.assertEqual(kind, "INVALID_GEOMETRY_NOT_REPAIRED")
        self.assertTrue(out.equals(bowtie))


if __name__ == "__main__":
    unittest.main()
