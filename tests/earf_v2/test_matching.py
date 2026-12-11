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
        # Prelim EA Code = the PSO's new EA code: the GPKG feature's first, else the EARF's; never code 1004.
        self.db.earf[0]["new_enumeration_area_code"] = "005001"
        self.db.gpkg[0].update({"new_ean": "007001", "code": "1004", "hh_count": "130"})
        self.db.gpkg[1].update({"new_ean": "006001", "code": "1004"})
        rows = self.rows()
        r = rows["08603001001000"]
        self.assertEqual(r["new_enumeration_area_code"], "007001")  # GPKG wins, the EARF is flagged
        self.assertIn("FLAG-06", r["validation_flags"])
        self.assertIn("New EA Code EARF 005001 vs GPKG 007001; HH EARF 124 vs GPKG 130", r["flag_notes"])
        self.assertEqual(rows["08603001002000"]["new_enumeration_area_code"], "006001")  # GPKG only
        self.assertNotIn("FLAG-06", rows["08603001002000"]["validation_flags"])
        self.db.gpkg[0]["new_ean"] = ""
        self.assertEqual(self.rows()["08603001001000"]["new_enumeration_area_code"], "005001")  # no GPKG code

    def test_split_pieces_follow_the_gpkg(self):
        # Atok: the EARF was not made from the GPKG. Each GPKG piece stays one row, with its own code.
        self.db.popcen[1]["no_of_households"] = "300"
        self.db.earf = [{"geocode": "08603001001000", "new_enumeration_area_code": c, "household_count": h}
                        for c, h in (("001000", "100"), ("006001", "150"))]
        self.db.gpkg = [{"geocode": "08603001001000", "ean": "001000", "new_ean": c, "map_uuid": c, "hh_count": h}
                        for c, h in (("007001", "160"), ("001000", "100"))]
        self.assertEqual(match_sources(self.db, step=lambda m: None), 2)
        first, second = self.db.matched
        self.assertEqual((first["new_enumeration_area_code"], second["new_enumeration_area_code"]), ("001000", "007001"))
        self.assertEqual((first["match_status"], second["match_status"]), ("MATCHED_ALL", "UNMATCHED_GPKG_EARF"))  # the daughter has no POPCEN
        self.assertEqual((first["household_diff"], second["household_diff"]), ("-40", ""))  # 100 + 160 - 300
        self.assertEqual(first["validation_flags"], "")  # split pieces are not duplicate geocodes
        self.assertEqual(second["validation_flags"], "FLAG-06")
        self.assertIn("New EA Code EARF 006001 vs GPKG 007001; HH EARF 150 vs GPKG 160", second["flag_notes"])

    def test_real_duplicate_geocode_still_flagged(self):
        self.db.earf = []
        self.db.gpkg = [{"geocode": "08603001002000", "ean": "002000", "new_ean": "002000", "map_uuid": u}
                        for u in "xy"]
        match_sources(self.db, step=lambda m: None)
        dup = [r for r in self.db.matched if r["geocode"] == "08603001002000"]
        self.assertEqual([("FLAG-05" in r["validation_flags"]) for r in dup], [True, True])

    def test_daughters_follow_their_mother(self):
        # Atok, Cattubo: EA 002000 -> 002000 + 005002, EA 003000 -> 003000 + 004003 (user decision 2026-12-11)
        from _earf_v2.db.database import compute_recoded_enumeration_areas, split_families
        recs = [{"province_code": "011", "city_mun_code": "01", "barangay_code": "003", "ean": ean,
                 "new_enumeration_area_code": new, "ea_type": t, "geocode": f"01101003{ean}"}
                for ean, new, t in (("001000", "001000", "RETAINED"), ("002000", "002000", "DELINEATED"),
                                    ("002000", "005002", "DELINEATED"), ("003000", "003000", "DELINEATED"),
                                    ("003000", "004003", "DELINEATED"))]
        compute_recoded_enumeration_areas(recs)
        self.assertEqual([r["recoded_ean"] for r in recs], ["001000", "002000", "004000", "003000", "005000"])
        fam = split_families(recs)
        order = sorted(recs, key=lambda r: fam[id(r)][:2] if id(r) in fam else (r["geocode"][:8] + r["recoded_ean"], 0))
        self.assertEqual([r["recoded_ean"] for r in order], ["001000", "002000", "004000", "003000", "005000"])
        self.assertEqual(fam[id(recs[1])][2], "Delineated from EA 002000 into 002000, 004000")
        self.assertEqual(fam[id(recs[2])][2], "Delineated from EA 002000 (Prelim 005002)")
        self.assertNotIn(id(recs[0]), fam)


if __name__ == "__main__":
    unittest.main()
