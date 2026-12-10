# -*- coding: utf-8 -*-
"""MemoryStore: the loaded sources and matched rows, with the query methods the original's writers call."""

import collections

from .core.gpkg_validator import (
    generate_gpkg_validation_excel_report,
    run_gpkg_validations,
)
from .core.prelim_earf_validator import (
    generate_validation_excel_report,
    run_prelim_earf_validations,
)
from .db.database import POPCENDatabase, is_valid_mun_name


class MemoryStore(POPCENDatabase):
    """Sources and matched rows held in memory, with the query methods the original's writers call."""

    ALL_CITIES = ("All Records", "All City/Mun", "All Uploaded City/Mun", "")

    def __init__(self):  # noqa: D107 - deliberately no database set-up
        self.popcen, self.earf, self.gpkg, self.matched = [], [], [], []
        self.qa_results = {}
        # Geometry for the GeoPackage deliverable: ONLY the EA sources loaded in the EA GeoPackages box
        # (file paths / layer URIs, or a layer object for memory / scratch layers). The writer exports every
        # polygon of these sources in the City/Mun, so nothing else may be in this list.
        self.geom_sources = []

    def export_output_summary_to_excel(self, out_excel, search=None, status=None, ea_lifecycle=None,
                                       flag_filter=None, discrepancy_only=False, city_mun=None, metadata=None):
        # Full place names up front: the shared writer fails when the province or city name is missing.
        meta = dict(metadata or {})
        if city_mun:
            hier = self.get_citymun_hierarchy(city_mun)
            meta.setdefault("province_code", hier["province_code"])
            meta.setdefault("city_mun_code", str(city_mun)[3:5])
            meta["province"] = meta.get("province") or hier["province"] or "PROVINCE"
            meta["city_mun"] = meta.get("municipality") or hier["city_mun"] or "MUNICIPALITY"
            meta["region"] = meta.get("region") or hier["region"]
        return super().export_output_summary_to_excel(out_excel, search, status, ea_lifecycle, flag_filter,
                                                      discrepancy_only, city_mun, meta)

    # ── counts ──
    def record_count(self):
        return len(self.popcen)

    def earf_record_count(self):
        return len(self.earf)

    def gpkg_record_count(self):
        return len(self.gpkg)

    def matched_record_count(self):
        return len(self.matched)

    def is_populated(self):
        return bool(self.popcen)

    def is_earf_populated(self):
        return bool(self.earf)

    def is_gpkg_populated(self):
        return bool(self.gpkg)

    def is_matched_populated(self):
        return bool(self.matched)

    def clear_matched_records(self):
        self.matched = []

    def store_qa_result(self, city_mun_code, summary):
        self.qa_results[city_mun_code] = summary

    def get_qa_result(self, city_mun_code):
        return self.qa_results.get(city_mun_code)

    # ── matched rows ──
    @staticmethod
    def _is_header(r):
        gc = str(r.get("geocode") or "")
        if gc.endswith("00000000"):
            return True
        empty = lambda k: str(r.get(k) or "") == ""  # noqa: E731
        return (gc.endswith("000000") and not int(r.get("in_popcen") or 0) and not int(r.get("has_geometry") or 0)
                and str(r.get("new_enumeration_area_code") or "") in ("", "000000")
                and empty("household_count") and empty("building_count"))

    def _in_city(self, r, city_mun):
        return not city_mun or city_mun in self.ALL_CITIES or str(r.get("geocode") or "")[:5] == str(city_mun)[:5]

    def filter_matched(self, search=None, status=None, ea_lifecycle=None, flag_filter=None,
                       discrepancy_only=False, city_mun=None):
        """Same filters as the original's query_matched_records, on the in-memory rows."""
        s = (search or "").strip().lower()
        keys = ("areaname", "geographic_name", "geocode", "ean", "new_ean", "new_enumeration_area_code",
                "recoded_ean", "ea_type", "remarks", "popcen_remarks", "earf_remarks")
        out = []
        for r in self.matched:
            if self._is_header(r) or not self._in_city(r, city_mun):
                continue
            if s and not any(s in str(r.get(k) or "").lower() for k in keys):
                continue
            st = r.get("match_status")
            if status and status != "All Records":
                if status == "Discrepancies Only" and st == "MATCHED_ALL":
                    continue
                if status != "Discrepancies Only" and st != status:
                    continue
            life, typ = str(r.get("ea_lifecycle") or "").upper(), str(r.get("ea_type") or "").upper()
            if ea_lifecycle and ea_lifecycle != "All EA Types":
                if ea_lifecycle == "Retained Only":
                    ok = life == "RETAINED" or "RETAIN" in typ
                elif ea_lifecycle in ("Delineated / Split Only", "Reset / Delineated Only", "Split EAs Only"):
                    ok = (int(r.get("is_reset") or 0) == 1 or life in ("RESET", "DELINEATED", "SPLIT")
                          or "DELIN" in typ or "SPLIT" in typ)
                elif ea_lifecycle == "Merged EAs Only":
                    ok = "MERG" in life or "MERG" in typ
                else:
                    ok = ea_lifecycle.upper() in life or ea_lifecycle.upper() in typ
                if not ok:
                    continue
            if discrepancy_only and st == "MATCHED_ALL" and not int(r.get("is_reset") or 0) \
                    and str(r.get("household_diff") or "") in ("", "0"):
                continue
            flags = str(r.get("validation_flags") or "")
            if flag_filter and flag_filter != "All Records":
                if flag_filter in ("Any Flag / Issue", "Any Flag", "Has Flag"):
                    if not flags:
                        continue
                elif flag_filter.split(":")[0].strip() not in flags:
                    continue
            out.append(r)
        out.sort(key=lambda r: (str(r.get("geocode") or ""), r.get("id", 0)))
        return out

    def query_matched_records(self, search=None, status=None, ea_lifecycle=None, flag_filter=None,
                              discrepancy_only=False, city_mun=None, limit=1000, offset=0):
        rows = self.filter_matched(search, status, ea_lifecycle, flag_filter, discrepancy_only, city_mun)
        return [dict(r) for r in rows[offset:offset + limit]], len(rows)

    def get_matched_kpis(self, city_mun=None):
        rows = [r for r in self.matched if not self._is_header(r) and self._in_city(r, city_mun)]
        st = collections.Counter(r.get("match_status") for r in rows)
        return {
            "total_geocodes": len(rows), "matched_all": st["MATCHED_ALL"],
            "popcen_gpkg": st["UNMATCHED_POPCEN_GPKG"], "popcen_earf": st["UNMATCHED_POPCEN_EARF"],
            "gpkg_earf": st["UNMATCHED_GPKG_EARF"],
            "single_source": st["UNMATCHED_POPCEN"] + st["UNMATCHED_GPKG"] + st["UNMATCHED_EARF"],
            "reset_eas": sum(1 for r in rows if int(r.get("is_reset") or 0) == 1
                             or str(r.get("ea_lifecycle") or "").upper() in ("RESET", "DELINEATED")
                             or (r.get("new_ean") and r.get("ean") != r.get("new_ean"))),
            "hh_diffs": sum(1 for r in rows if str(r.get("household_diff") or "") not in ("", "0")),
            "with_geom": sum(1 for r in rows if int(r.get("has_geometry") or 0) == 1),
        }

    def get_processed_citymuns(self):
        codes = sorted({str(r.get("geocode") or "")[:5] for r in self.matched
                        if len(str(r.get("geocode") or "")) >= 8 and str(r.get("geocode"))[:5].isdigit()
                        and str(r.get("geocode"))[:5] != "00000"})
        out = []
        for c in codes:
            name = self.get_citymun_hierarchy(c).get("city_mun")
            name = name if is_valid_mun_name(name) else f"City/Mun {c}"
            out.append({"code": c, "name": name, "display": f"{c} - {name}"})
        return out

    def get_citymun_hierarchy(self, city_mun_code):
        cm = str(city_mun_code or "").strip()[:5]
        reg = prov = mun = reg_code = prov_code = ""
        for r in self.gpkg:
            if str(r.get("geocode") or "")[:5] == cm and r.get("region") and r.get("province") \
                    and is_valid_mun_name(r.get("city_mun")):
                reg, prov, mun = r["region"], r["province"], r["city_mun"]
                break
        for r in self.popcen:
            level, gc = str(r.get("geographic_level") or ""), str(r.get("geocode") or "")
            if gc[:5] == cm:
                reg_code = reg_code or r.get("region_code", "")
                prov_code = prov_code or r.get("province_code", "")
                if not mun and ("3" in level or "City" in level or "Mun" in level) \
                        and is_valid_mun_name(r.get("geographic_name") or r.get("areaname")):
                    mun = r.get("geographic_name") or r.get("areaname")
        for r in self.popcen:
            level = str(r.get("geographic_level") or "")
            if not prov and "2 - Prov" in level and r.get("province_code") == prov_code and prov_code:
                prov = r.get("geographic_name", "")
            if not reg and "1 - Reg" in level and r.get("region_code") == reg_code and reg_code:
                reg = r.get("geographic_name", "")
        return {"region": reg, "province": prov, "city_mun": mun, "region_code": reg_code,
                "province_code": prov_code or cm[:3], "city_mun_code": cm}

    # ── validation reports ──
    def _city_rows(self, rows, city_mun_code, prov_key=None, mun_key=None):
        if not city_mun_code:
            return [dict(r, id=i) for i, r in enumerate(rows, 1)]
        out = []
        for i, r in enumerate(rows, 1):
            if str(r.get("geocode") or "")[:5] == city_mun_code or (
                    prov_key and r.get(prov_key) == city_mun_code[:3] and r.get(mun_key) == city_mun_code[3:5]):
                out.append(dict(r, id=i))
        return out

    def export_prelim_earf_validation_excel(self, output_path, city_mun_code=None, progress_callback=None):
        earf = self._city_rows(self.earf, city_mun_code, "prov", "mun")
        out = run_prelim_earf_validations(earf_records=earf, popcen_records=self._city_rows(self.popcen,
                                          city_mun_code), progress_callback=progress_callback)
        return generate_validation_excel_report(output_path, {"summary": out.get("summary", []),
                                                              "issues_by_rule": out.get("issues_by_rule", {})})

    def export_gpkg_validation_excel(self, output_path, city_mun_code=None, progress_callback=None):
        out = run_gpkg_validations(
            gpkg_records=self._city_rows(self.gpkg, city_mun_code),
            earf_records=self._city_rows(self.earf, city_mun_code, "prov", "mun"),
            popcen_records=self._city_rows(self.popcen, city_mun_code), progress_callback=progress_callback)
        return generate_gpkg_validation_excel_report(output_path, {"summary": out.get("summary", []),
                                                                   "issues_by_rule": out.get("issues_by_rule", {})})
