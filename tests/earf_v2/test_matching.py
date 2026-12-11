import unittest

from _earf_v2.layers import same_source, source_key
from _earf_v2.matching import _gpkg_geocode, _status, match_sources
from _earf_v2.store import MemoryStore


def popcen_row(gc, level, reg="11", name=""):
    return {"geocode": gc, "geographic_level": level, "geographic_name": name, "region_code": reg,
            "province_code": gc[:3], "city_mun_code": gc[3:5], "barangay_code": gc[5:8], "ean": gc[8:]}


class Helpers(unittest.TestCase):
    def test_status(self):
        self.assertEqual(_status(1, 1, 1), "MATCHED_ALL")
        self.assertEqual(_status(1, 0, 1), "UNMATCHED_POPCEN_GPKG")
        self.assertEqual(_status(0, 1, 1), "UNMATCHED_GPKG_EARF")
        self.assertEqual(_status(0, 0, 1), "UNMATCHED_GPKG")
        self.assertEqual(_status(0, 1, 0), "UNMATCHED_EARF")

    def test_split_ea_keeps_base_geocode(self):
        self.assertEqual(_gpkg_geocode({"geocode": "08603001003002", "ean": "2"}), "08603001002000")
        self.assertEqual(_gpkg_geocode({"bgy_geocode": "08603001", "ean": "1000"}), "08603001001000")

    def test_source_identity(self):
        a = source_key(r"C:\data\x.gpkg|layername=ea")
        self.assertTrue(same_source(a, source_key(r"C:\data\x.gpkg")))
        self.assertFalse(same_source(a, source_key(r"C:\data\x.gpkg|layername=other")))


class MatchSources(unittest.TestCase):
    def setUp(self):
        self.db = MemoryStore()
        self.db.popcen = [popcen_row("08603001000000", "4 - Barangay", name="Bito"),
                          popcen_row("08603001001000", "5 - EA", name="EA 001000")]
        self.db.earf = [{"geocode": "08603001001000", "new_enumeration_area_code": "001000",
                         "household_count": "124", "building_count": "234"}]
        self.db.gpkg = [{"geocode": "08603001001000", "ean": "001000", "map_uuid": "a"},
                        {"geocode": "08603001002000", "ean": "002000", "map_uuid": "b"}]

    def rows(self):
        self.assertEqual(match_sources(self.db, step=lambda m: None), 2)
        return {r["geocode"]: r for r in self.db.matched}

    def test_outer_join_statuses(self):
        rows = self.rows()
        self.assertEqual(rows["08603001001000"]["match_status"], "MATCHED_ALL")
        self.assertEqual(rows["08603001002000"]["match_status"], "UNMATCHED_GPKG")

    def test_region_from_popcen(self):
        rows = self.rows()
        self.assertEqual(rows["08603001001000"]["region_code"], "11")
        # not a POPCEN EA: region from the POPCEN barangay row
        self.assertEqual(rows["08603001002000"]["region_code"], "11")

    def test_no_popcen_no_region(self):
        # Known issue 1: without POPCEN, region_code stays empty even if the polygon carries one.
        # Step 4 of the refactor plan changes this; update this test there.
        self.db.popcen = []
        self.db.gpkg[1]["region_code"] = "11"
        self.assertEqual(self.rows()["08603001002000"]["region_code"], "")

    def test_cancel(self):
        self.assertIsNone(match_sources(self.db, step=lambda m: None, cancelled=lambda: True))

    def test_pso_feature_code_is_not_the_new_ea_code(self):
        # A PSO EA layer: Geocode, name and code = 1004 (feature class). The new EA code is the geocode's.
        import pandas as pd
        from _earf_v2.readers import gpkg_rows_from_frame
        frame = pd.DataFrame([{"Geocode": "08603001002000", "name": "EA 002000", "code": "1004"}])
        self.db.earf, self.db.gpkg = [], gpkg_rows_from_frame(frame, set())
        self.assertEqual(self.db.gpkg[0]["new_ean"], "")
        self.assertEqual(self.rows()["08603001002000"]["new_enumeration_area_code"], "002000")

    def test_pso_source_year_and_2024_estimate(self):
        self.db.earf[0].update({"source_year": "2026", "number_of_households": "120", "number_of_buildings": "230"})
        rows = self.rows()
        r = rows["08603001001000"]
        self.assertEqual((r["ea_type"], r["source_year"]), ("RETAINED", "2026"))  # the PSO's year, not the rule
        self.assertEqual((r["number_of_households"], r["number_of_buildings"]), ("120", "230"))
        self.assertEqual(rows["08603001002000"]["source_year"], "2024")  # no PSO year: the type rule
        self.assertEqual(rows["08603001002000"]["number_of_buildings"], "")  # no EARF row: no 2024 estimate

    def test_feature_class_code_hides_nothing(self):
        from _earf_v2.core.algorithm import ea_code_of
        from _earf_v2.core.gpkg_validator import run_gpkg_validations
        self.assertEqual([ea_code_of(v) for v in ("1004", 1004.0, "005001", None)], ["", "", "005001", ""])
        self.db.earf[0]["ea_type"] = "MERGED"
        self.db.gpkg[0]["code"] = "1004"
        self.assertEqual(self.rows()["08603001001000"]["ea_type"], "MERGED")  # the EARF type, not hidden by 1004
        pso = [{"geocode": f"08603001{e}", "ean": e, "code": "1004", "map_uuid": e} for e in ("001000", "002000")]
        issues = run_gpkg_validations(pso)["issues_by_rule"]
        self.assertEqual((issues.get("inv_new_ean"), issues.get("dup_new_ean")), ([], []))

    def test_prelim_code_is_the_pso_new_code(self):
        # Prelim EA Code = the PSO's new EA code: the EARF's first, else the GPKG's new_ean; never code 1004.
        self.db.earf[0]["new_enumeration_area_code"] = "005001"
        self.db.gpkg[0].update({"new_ean": "007001", "code": "1004"})
        self.db.gpkg[1].update({"new_ean": "006001", "code": "1004"})
        rows = self.rows()
        self.assertEqual(rows["08603001001000"]["new_enumeration_area_code"], "005001")  # EARF wins
        self.assertEqual(rows["08603001002000"]["new_enumeration_area_code"], "006001")  # GPKG only


if __name__ == "__main__":
    unittest.main()
