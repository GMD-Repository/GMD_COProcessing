import unittest

from _earf_v2.config import clean_name, deliverable_names
from _earf_v2.geocode import _ean6, norm_geocode, polygon_geocode


class Ean6(unittest.TestCase):
    def test_short_ean_is_ea_number(self):
        self.assertEqual(_ean6("1"), "001000")
        self.assertEqual(_ean6("12"), "012000")
        self.assertEqual(_ean6(3.0), "003000")

    def test_four_or_more_digits_zero_padded(self):
        self.assertEqual(_ean6("1004"), "001004")
        self.assertEqual(_ean6("001000"), "001000")


class NormGeocode(unittest.TestCase):
    def test_digits_only(self):
        self.assertEqual(norm_geocode("08603001001000.0"), "08603001001000")
        self.assertEqual(norm_geocode(None), "")

    def test_region_prefix_dropped(self):
        # Known issue 1 (missing region_code): the 2 region digits of a 16-digit code are discarded.
        # Step 4 of the refactor plan changes this; update this test there.
        self.assertEqual(norm_geocode("1108603001001000"), "08603001001000")


class PolygonGeocode(unittest.TestCase):
    def test_ea_geocode_field(self):
        self.assertEqual(polygon_geocode({"EA_GEOCODE": "08603001001000"}), "08603001001000")

    def test_bgy_geocode_plus_ean(self):
        self.assertEqual(polygon_geocode({"bgy_geocode": "08603001", "ean": "1000"}), "08603001001000")
        self.assertEqual(polygon_geocode({"bgy_geocode": "1108603001", "ean": "001000"}), "08603001001000")

    def test_nothing_usable(self):
        self.assertEqual(polygon_geocode({"name": "EA 001000"}), "")


class DeliverableNames(unittest.TestCase):
    def test_malita(self):
        self.assertEqual(deliverable_names("08603", "Malita (Capital)"), {
            "gpkg": "08603_ea2026.gpkg", "earf": "08603_final_earf_malita.xlsx", "mis": "08603_MIS_malita.xlsx",
            "pcd": "08603_earf2026_PCD.xlsx", "summary": "08603_malita_summary.xlsx", "layer": "malita",
            "issues": "08603_export_issues.csv"})

    def test_clean_name_fallback(self):
        self.assertEqual(clean_name("City of San Fernando (Capital)"), "city_of_san_fernando")
        self.assertEqual(clean_name(""), "ea2026")


if __name__ == "__main__":
    unittest.main()
