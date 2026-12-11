# -*- coding: utf-8 -*-
"""Match Sources: outer join of the POPCEN, Preliminary EARF and EA GeoPackage rows on geocode."""

import collections

from .core.algorithm import ea_code_of, to_whole_number_str
from .db.database import (
    audit_matched_flags,
    compute_recoded_enumeration_areas,
    is_summary_header_record,
)

from .geocode import _ean6

def _clean_count(value):
    s = str(value or "").strip()
    if s.endswith(".0"):
        s = s[:-2]
    return "" if s.lower() in ("nan", "none", "null") else s


def _first_by_key(row, keys):
    for k in keys:
        for rk, rv in row.items():
            if str(rk).strip().lower() == k and rv is not None and str(rv).strip() not in ("", "nan"):
                return str(rv).strip()
    return ""


def _status(in_p, in_e, in_g):
    if in_p and in_e and in_g:
        return "MATCHED_ALL"
    if in_p and in_g:
        return "UNMATCHED_POPCEN_GPKG"
    if in_p and in_e:
        return "UNMATCHED_POPCEN_EARF"
    if in_g and in_e:
        return "UNMATCHED_GPKG_EARF"
    if in_p:
        return "UNMATCHED_POPCEN"
    if in_g:
        return "UNMATCHED_GPKG"
    return "UNMATCHED_EARF"


def _gpkg_geocode(r):
    bgy_gc = str(r.get("bgy_geocode", "") or "").strip()
    ean_val = str(r.get("ean", "") or "").strip()
    gc = f"{bgy_gc}{ean_val.zfill(6)}" if bgy_gc and ean_val else str(r.get("geocode", "") or "").strip()
    # A split EA (e.g. geocode ...003002 with ean 002000) keeps its base EA geocode.
    if len(gc) >= 14 and gc[:8].isdigit() and ean_val.isdigit():
        ean_std = f"{int(ean_val):03d}000" if len(ean_val) <= 3 else f"{int(ean_val):06d}"
        if not gc.endswith(ean_std):
            gc = f"{gc[:8]}{ean_std}"
    if not gc:
        new_ean = str(r.get("new_ean", "") or "").strip()
        if bgy_gc and new_ean:
            gc = f"{bgy_gc}{new_ean.zfill(6)}"
        else:
            for k in ("map_uuid", "fid", "id"):
                if r.get(k):
                    gc = f"GPKG_UNMATCHED_{r.get(k)}"
                    break
    return gc


def _hh_diff(counts, popcen_hh):
    """Sum of the 2026 household counts minus the 2024 POPCEN households, as '+n' / '-n' / '0'; '' if unknown."""
    counts = [c for c in counts if str(c).strip()]
    try:
        if not counts:
            return ""
        d = int(round(sum(float(c) for c in counts) - float(popcen_hh)))
    except (TypeError, ValueError):
        return ""
    return f"{d:+d}" if d else "0"


def _entry_code(entry):
    c = str(entry.get("new_enumeration_area_code") or entry.get("new_ean") or ea_code_of(entry.get("code"))
            or entry.get("ean") or "").strip().replace(".0", "")
    return c.zfill(6) if c.isdigit() and len(c) < 6 else c


def match_sources(db, step=print, progress=None, cancelled=lambda: False):
    """Outer-join the three loaded sources (MemoryStore) on geocode; the result goes to db.matched.

    Same rules as EARF Post-Processing's Match Sources Now. Returns the number of matched rows,
    or None when cancelled.
    """
    progress = progress or (lambda pct: None)

    # 1. Preliminary EARF (summary header rows left out)
    earf = collections.defaultdict(list)
    if db.earf:
        for r in db.earf:
            gc = str(r.get("geocode", "")).strip()
            if not gc or gc.endswith("00000000"):
                continue
            new_e = str(r.get("new_enumeration_area_code", "") or r.get("new_ean", "") or "").strip()
            hh = str(r.get("household_count", "") or r.get("number_of_households", "") or "").strip()
            bl = str(r.get("building_count", "") or r.get("number_of_buildings", "") or "").strip()
            if gc.endswith("000000") and (not new_e or new_e == "000000") and not hh and not bl:
                continue
            earf[gc].append(r)
    step(f"Preliminary EARF: {sum(map(len, earf.values())):,} row(s), {len(earf):,} geocode(s).")
    progress(10)

    # 2. EA GeoPackages
    gpkg = collections.defaultdict(list)
    for r in db.gpkg:
        gc = _gpkg_geocode(r)
        if gc and not gc.endswith("00000000"):
            gpkg[gc].append(r)
    step(f"EA GeoPackages: {sum(map(len, gpkg.values())):,} feature(s), {len(gpkg):,} geocode(s).")
    progress(20)

    # 3. POPCEN, only for the City/Municipalities found in EARF / GeoPackages
    citymuns = {gc[:5] for gc in list(earf) + list(gpkg)
                if len(gc) >= 5 and gc[:5].isdigit() and not gc[:5].endswith("00")}
    popcen = collections.defaultdict(list)
    bgy_rows = {}

    def _take(r):
        gc = str(r.get("geocode", "")).strip()
        level = str(r.get("geographic_level", "")).strip()
        if "5 - EA" in level and gc:
            popcen[gc].append(r)
        elif "4 - Barangay" in level:
            bgy_rows[gc[:8]] = r

    for r in db.popcen:
        if not citymuns or str(r.get("geocode", ""))[:5] in citymuns:
            _take(r)
    step(f"2024 POPCEN: {sum(map(len, popcen.values())):,} EA row(s) in {len(citymuns) or 'all'} City/Mun.")
    progress(30)

    if not (popcen or earf or gpkg):
        raise ValueError("All three sources are empty: load at least one source first.")

    geocodes = sorted(set(popcen) | set(earf) | set(gpkg))
    records = []
    for i, gc in enumerate(geocodes):
        if i % 500 == 0:
            if cancelled():
                return None
            progress(30 + int(55 * i / max(1, len(geocodes))))
        p_rows, e_rows, g_rows = popcen.get(gc, []), earf.get(gc, []), gpkg.get(gc, [])

        # Pair split rows of EARF and GeoPackage by their new EA code, then the rest in file order, so each
        # GeoPackage piece stays one row even when the EARF was not made from the GeoPackage.
        if e_rows and g_rows and max(len(e_rows), len(g_rows)) > 1:
            used, hits = set(), []
            for e in e_rows:
                code = _entry_code(e)
                hit = next((j for j, g in enumerate(g_rows) if j not in used and _entry_code(g) == code), None)
                hits.append(hit)
                if hit is not None:
                    used.add(hit)
            rest = iter([j for j in range(len(g_rows)) if j not in used])
            order = [j if j is not None else next(rest, None) for j in hits]
            g_rows = [g_rows[j] if j is not None else {} for j in order] + [g_rows[j] for j in rest]

        start = len(records)

        n = max(len(p_rows), len(e_rows), len(g_rows), 1)
        for k in range(n):
            p = p_rows[k] if k < len(p_rows) else {}
            e = e_rows[k] if k < len(e_rows) else {}
            g = g_rows[k] if k < len(g_rows) else {}
            status = _status(bool(p), bool(e), bool(g))  # a daughter piece (e.g. 005002) is a new EA: no POPCEN

            if p:
                geo_name = str(p.get("geographic_name", "") or "").strip()
                geo_level = str(p.get("geographic_level", "") or "5 - EA").strip()
                reg, prov = str(p.get("region_code", "") or "").strip(), str(p.get("province_code", "") or "").strip()
                mun, brgy = str(p.get("city_mun_code", "") or "").strip(), str(p.get("barangay_code", "") or "").strip()
                old_ean = _ean6(p.get("ean", "") or "")
                no_eas = str(p.get("no_of_eas", "") or "").strip()
                an = str(p.get("areaname", "") or "").strip()
                hh_pop = str(p.get("household_population", "") or "").strip()
                phh = str(p.get("no_of_households", "") or "").strip()
                src = p
            else:
                # Not in POPCEN as an EA: codes and names from its POPCEN barangay row.
                b = bgy_rows.get(gc[:8], {})
                reg, prov = str(b.get("region_code", "") or "").strip(), str(b.get("province_code", "") or "").strip()
                mun, brgy = str(b.get("city_mun_code", "") or "").strip(), str(b.get("barangay_code", "") or "").strip()
                geo_name = str(b.get("geographic_name", "") or g.get("barangay", "") or "").strip()
                geo_level = "5 - EA" if geo_name else ""
                if len(gc) == 14 and gc.isdigit():
                    prov, mun, brgy = prov or gc[:3], mun or gc[3:5], brgy or gc[5:8]
                elif len(gc) == 16 and gc.isdigit():
                    reg, prov, mun, brgy = reg or gc[:2], prov or gc[2:5], mun or gc[5:7], brgy or gc[7:10]
                cand = gc[-6:] if len(gc) >= 14 and gc[-6:].isdigit() and gc[-6:] != "000000" else \
                    str(e.get("ea") or g.get("ean") or "").strip().replace(".0", "")
                old_ean = _ean6(cand)
                no_eas = "1" if old_ean else ""
                an = f"{geo_name} - EA {old_ean}" if geo_name and old_ean else \
                    str(e.get("areaname") or g.get("name") or geo_name or "").strip()
                hh_pop = phh = ""
                src = b
            delin = str(src.get("ea_subject_for_delineation", "") or "").strip()
            merge = str(src.get("ea_subject_for_merging", "") or "").strip()
            gap = str(src.get("ea_with_gap_overlap", "") or "").strip()
            p_rem = str(src.get("remarks", "") or "").strip()

            ehh = str(e.get("household_count") or e.get("number_of_households") or g.get("hhcount")
                      or g.get("hh_count") or "").strip()
            e_hh = _clean_count(e.get("household_count") or e.get("earf_household_count")
                                or _first_by_key(e, ("household count (2026)", "household count",
                                                     "household_count_2026", "hh_count", "hhcount")))
            e_bl = _clean_count(e.get("building_count") or e.get("earf_building_count")
                                or _first_by_key(e, ("building count (2026)", "building count",
                                                     "building_count_2026", "bldg_count", "bldgcount")))
            # the GeoPackage piece's own code first, so code, polygon and 2026 counts come from one feature
            new_raw = g.get("new_ean") or e.get("new_enumeration_area_code") or e.get("new_ean") or ""
            if not new_raw and g.get("code"):
                g_code = str(g.get("code", "")).strip().replace(".0", "")
                if len(g_code) == 6 and g_code.isdigit():
                    new_raw = g_code
            if not new_raw:
                cand = to_whole_number_str(str(e.get("ea") or g.get("ean") or g.get("new_ean") or "")
                                           .strip().replace(".0", ""))
                new_raw = cand if cand and cand != "1004" else (gc[-6:] if len(gc) >= 6 and gc[-6:].isdigit() else "")
            new_ean = _ean6(new_raw)
            is_reset = 1 if new_ean and old_ean and new_ean != old_ean else 0

            ea_t = str(e.get("ea_type") or g.get("ea_type") or "").strip()
            rem = str(e.get("remarks") or g.get("remarks") or (p.get("remarks") if p else "") or "").strip()
            low_t, low_r = ea_t.lower(), rem.lower()
            if n > 1 or "split" in low_t or "delineat" in low_t or "split" in low_r or "delineat" in low_r:
                lifecycle = "DELINEATED"
            elif "merg" in low_t or "merg" in low_r:
                lifecycle = "MERGED"
            elif is_reset:
                lifecycle = "RESET"
            elif "retain" in low_t:
                lifecycle = "RETAINED"
            elif p and not e and not g:
                lifecycle = "BASELINE"
            else:
                lifecycle = "RETAINED"

            has_geom = 1 if g and str(g.get("geom_status", "")).lower() != "no geometry" else 0
            g_hh = _clean_count(g.get("hh_count") or g.get("hhcount"))
            g_bl = _clean_count(g.get("bldg_count") or g.get("bldgcount"))
            hh_cnt = g_hh or e_hh or ehh
            bl_cnt = _clean_count(g_bl or e_bl or e.get("building_count"))
            diff = _hh_diff([hh_cnt], phh)  # the HH Count the list shows, against POPCEN
            g_code = str(g.get("code") or "").strip()
            g_code = "" if g_code.replace(".", "").isdigit() else g_code  # 1004 is a feature class, not a type
            raw_type = str(g.get("ea_type") or g.get("type") or g_code or e.get("ea_type")
                           or ea_t or lifecycle or "").strip().upper()
            if "DELIN" in raw_type or "SPLIT" in raw_type:
                ea_type, year = "DELINEATED", "2026"
            elif "MERG" in raw_type:
                ea_type, year = "MERGED", "2026"
            else:
                ea_type, year = "RETAINED", "2024"
            # the PSO's own Source Year (EARF, else GeoPackage); the type rule above only when it is blank
            sy_in = to_whole_number_str(str(e.get("source_year") or g.get("sy") or "")).replace(".0", "").strip()
            sy_in = sy_in if len(sy_in) == 4 and sy_in.isdigit() else ""
            year = sy_in or year
            e_rem =str(e.get("remarks") or g.get("remarks") or "").strip()

            rec = {
                "geocode": gc, "geographic_name": geo_name, "geographic_level": geo_level,
                "region_code": reg, "province_code": prov, "city_mun_code": mun, "barangay_code": brgy,
                "ean": old_ean, "no_of_eas": no_eas, "areaname": an, "household_population": hh_pop,
                "no_of_households": phh, "ea_subject_for_delineation": delin, "ea_subject_for_merging": merge,
                "popcen_remarks": p_rem, "new_enumeration_area_code": new_ean, "household_count": hh_cnt,
                "building_count": bl_cnt, "ea_type": ea_type, "source_year": year, "earf_remarks": e_rem,
                "recoded_ean": "", "match_status": status, "in_popcen": int(bool(p)), "in_earf": int(bool(e)),
                "in_gpkg": int(bool(g)), "popcen_households": phh, "earf_households": ehh, "household_diff": diff,
                "earf_household_count": hh_cnt, "earf_building_count": bl_cnt, "popcen_delineation": delin,
                "popcen_merging": merge, "popcen_gap_overlap": gap, "new_ean": new_ean, "is_reset": is_reset,
                "ea_lifecycle": lifecycle, "remarks": e_rem or p_rem or rem,
                "gpkg_layers": str(g.get("layer_source") or g.get("source_file") or ""),
                "has_geometry": has_geom,
                "geom_type": str(g.get("geom_status") or ("Polygon" if has_geom else "No Geometry")),
                "gpkg_hh_count": g_hh, "gpkg_bldg_count": g_bl, "input_source_year": sy_in,
                # the EARF's 2024 estimate; blank for a split piece, where the PSO leaves it blank
                "number_of_households": str(e.get("number_of_households") or "").strip(),
                "number_of_buildings": str(e.get("number_of_buildings") or "").strip(),
                # each file's own values, for FLAG-06 (EARF vs GeoPackage)
                "earf_new_ean": _ean6(e.get("new_enumeration_area_code") or e.get("new_ean") or ""),
                "gpkg_new_ean": _ean6(g.get("new_ean") or ""), "earf_hh_count": e_hh, "earf_bldg_count": e_bl,
            }
            if not is_summary_header_record(rec):
                records.append(rec)

        pieces = records[start:]
        if len(pieces) > 1:  # a split EA: its 2024 households against the sum of its pieces, on the first piece
            phh0 = next((r["popcen_households"] for r in pieces if r["popcen_households"]), "")
            for r in pieces:
                r["household_diff"] = ""
            pieces[0]["household_diff"] = _hh_diff([r["household_count"] for r in pieces], phh0)

    if cancelled():
        return None
    progress(88)
    compute_recoded_enumeration_areas(records)
    audit_matched_flags(records)  # FLAG-01 to FLAG-06, as when the original stores its match
    for i, r in enumerate(records, 1):
        r["id"] = i
    db.matched = records
    progress(100)
    return len(records)
