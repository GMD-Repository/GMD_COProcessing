# -*- coding: utf-8 -*-
"""Export Deliverables: the job the window runs in its worker thread (no Qt widgets here)."""

import collections
import csv
import os

from .config import deliverable_names
from .layers import city_polygons, gpkg_feature_count, source_key

ISSUE_COLUMNS = ("issue", "ea_geocode", "map_uuid", "detail")


def write_issues(path, issues):
    """The GeoPackage writer's issues as a CSV for staff (Excel opens it); a stale file is removed when none."""
    if not issues:
        if os.path.exists(path):
            os.remove(path)
        return
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=ISSUE_COLUMNS)
        w.writeheader()
        w.writerows(issues)


def write_deliverables(db, picked, targets, geom_sources, args, step, prog, stop):
    """Write the picked deliverables (gpkg / earf / mis / pcd) of each (code, name, folder) target.

    Moved unchanged from the window's Export Deliverables; returns (done, problems)."""
    done, problems, summary = [], [], []
    polys, no_geocode = {}, 0
    if "gpkg" in picked:
        # every EA polygon is read ONCE here and grouped by City/Mun (the outputs are never sources)
        outs = {os.path.normcase(os.path.abspath(os.path.join(f, deliverable_names(c, n)["gpkg"])))
                for c, n, f in targets}
        sources = [s for s in geom_sources if not (isinstance(s, str) and source_key(s)[0] in outs)]
        step(f"Reading the EA polygons of {len(targets)} City/Municipality(ies)…")
        polys, no_geocode = city_polygons(sources, [c for c, _, _ in targets], step)
        if no_geocode:
            step(f"  {no_geocode:,} polygon(s) without a usable geocode skipped.")
    for i, (c, n, folder) in enumerate(targets):
        if stop():
            break
        names = deliverable_names(c, n)
        path = {k: os.path.join(folder, names[k]) for k in ("gpkg", "earf", "mis", "pcd", "issues")}
        issues = []
        step(f"[{i + 1}/{len(targets)}] {n} ({c})")

        def cb(pct, msg="", i=i):
            prog(int(100 * (i + pct / 100 * 0.4) / len(targets)))
            return not stop()

        def drop_output():
            for sfx in ("", "-wal", "-shm"):
                try:
                    os.remove(path["gpkg"] + sfx)
                except OSError:
                    pass
        try:
            if "gpkg" in picked:
                # exactly the EA polygons of this City/Mun, found from each polygon's own codes
                clean, st = polys[c]
                step(f"  {n}: {st['kept']:,} EA polygon(s) of {c} found"
                     + (f", {st['duplicates']:,} exact duplicate(s) left out" if st["duplicates"] else ""))
                if not st["kept"]:
                    why = (f"no EA polygons of {c} in the loaded EA GeoPackages (looked in geocode, "
                           f"ea_geocode, bgy_geocode + ean and the province / city-mun / barangay "
                           f"codes; {no_geocode:,} polygon(s) had no usable geocode)")
                    step(f"  {n}: NOT exported: {why}.")
                    problems.append(f"{n} ({c}): {why}")
                    continue
                cnt, geom = db.export_matched_to_gpkg(
                    out_gpkg_path=path["gpkg"], city_mun=c, geometry_sources=[clean],
                    layer_name=names["layer"], progress_callback=cb, issues=issues, **args)
                write_issues(path["issues"], issues)
                if issues:
                    kinds = collections.Counter(i["issue"] for i in issues)
                    step(f"  {n}: {len(issues):,} issue(s) to check ("
                         + ", ".join(f"{k} {v:,}" for k, v in sorted(kinds.items())) + f") → {names['issues']}")
                written_n = gpkg_feature_count(path["gpkg"])
                if 0 <= written_n < st["kept"]:
                    step(f"  {n}: WARNING: {written_n:,} feature(s) written, {st['kept']:,} EA polygon(s) "
                         f"of {c} loaded. Check the codes of the missing EAs.")
                if written_n > st["kept"] or written_n <= 0:
                    # never deliver extra EAs (or an empty / unreadable GeoPackage)
                    drop_output()
                    why = (f"{written_n:,} feature(s) written but {st['kept']:,} EA polygon(s) of {c} "
                           f"loaded; GeoPackage removed")
                    step(f"  {n}: NOT exported: {why}.")
                    problems.append(f"{n} ({c}): {why}")
                    continue
            else:
                cnt, geom = db.query_matched_records(city_mun=c, limit=1, offset=0, **args)[1], 0
                if not cnt:
                    step(f"  {n}: NOT exported: no matched records with the current filters.")
                    problems.append(f"{n} ({c}): no matched records with the current filters")
                    continue
            gp = path["gpkg"] if "gpkg" in picked and os.path.exists(path["gpkg"]) else None
            if "earf" in picked:
                prog(int(100 * (i + 0.5) / len(targets)))
                db.export_filtered_matched_to_csv(out_csv=path["earf"], city_mun=c, out_gpkg_path=gp,
                                                  **args)
            if "mis" in picked:
                prog(int(100 * (i + 0.7) / len(targets)))
                db.export_filtered_matched_to_mis_excel(out_excel=path["mis"], city_mun=c,
                                                        out_gpkg_path=gp, **args)
            if "pcd" in picked:
                prog(int(100 * (i + 0.85) / len(targets)))
                db.export_filtered_matched_to_pcd_excel(out_excel=path["pcd"], city_mun=c,
                                                        out_gpkg_path=gp, **args)
        except Exception as err:  # noqa: BLE001 - one City/Mun failing must not stop the others
            step(f"  {n}: FAILED: {err}")
            problems.append(f"{n} ({c}): {err}")
            continue
        written = [names[k] for k in picked if os.path.exists(path[k])]
        step(f"  {n}: {cnt:,} record(s), {geom:,} with geometry → {folder}: {', '.join(written)}")
        done.append((c, n, folder, gp))
        st = polys.get(c, (None, {}))[1]
        summary.append(f"  {c}  {n}: {cnt:,} EA(s)"
                       + (f", {len(issues):,} issue(s) in {names['issues']}" if issues else "")
                       + (f", {st.get('duplicates', 0):,} duplicate(s) left out" if st.get("duplicates") else "")
                       + f", {len(written)} file(s)")
    prog(100)
    step("Summary:")
    for line in summary:
        step(line)
    for p_ in problems:
        step(f"  NOT exported: {p_}")
    if no_geocode:
        step(f"  {no_geocode:,} polygon(s) without a usable geocode were skipped.")
    return done, problems
