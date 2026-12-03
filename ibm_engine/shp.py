"""Step 13: shapefiles (WGS 84 geographic, .prj GCS_WGS_1984, .cpg UTF-8, outer rings clockwise).

Lease_Boundary, Lease_Pillars, Working_YearN (derived year working area of plate N) and
Dump_YearN (hatched mineral-reject area of plate N). Every zip is read back and checked.
"""
from __future__ import annotations

import os
import tempfile
import zipfile

import shapefile
from shapely.geometry import Point, Polygon

from .util import GEOD, ROMAN, dd2dms, poly_area_ha, polygons_of, safe_union

PRJ_WGS84 = ('GEOGCS["GCS_WGS_1984",DATUM["D_WGS_1984",SPHEROID["WGS_1984",6378137.0,298.257223563]],'
             'PRIMEM["Greenwich",0.0],UNIT["Degree",0.0174532925199433]]')
EXTS = (".shp", ".shx", ".dbf", ".prj", ".cpg")


def _orient(ring, cw):
    a = sum((x2 - x1) * (y2 + y1) for (x1, y1), (x2, y2) in zip(ring, ring[1:]))
    if (a > 0) != cw:
        ring = ring[::-1]
    if ring[0] != ring[-1]:
        ring = ring + [ring[0]]
    out = [ring[0]]
    for q in ring[1:]:
        if q != out[-1]:
            out.append(q)
    return out


def write_shp_zip(out_dir, base, shapetype, fields, records):
    os.makedirs(out_dir, exist_ok=True)
    tmp = tempfile.mkdtemp(dir=out_dir, prefix="_tmp_")
    p = os.path.join(tmp, base)
    w = shapefile.Writer(p, shapeType=shapetype, encoding="utf-8")
    for f in fields:
        w.field(*f)
    for geom, rec in records:
        if shapetype == shapefile.POINT:
            w.point(*geom)
        else:
            w.poly(geom)
        w.record(*rec)
    w.close()
    with open(p + ".prj", "w") as fh:
        fh.write(PRJ_WGS84)
    with open(p + ".cpg", "w") as fh:
        fh.write("UTF-8")
    z = os.path.join(out_dir, base + ".zip")
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zz:
        for ext in EXTS:
            zi = zipfile.ZipInfo(base + ext, date_time=(2000, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            with open(p + ext, "rb") as fh:
                data = bytearray(fh.read())
            if ext == ".dbf" and len(data) > 4:
                data[1:4] = bytes([100, 1, 1])        # fixed DBF "last update" date -> byte-identical reruns
            zz.writestr(zi, bytes(data))
    for ext in EXTS:
        os.remove(p + ext)
    os.rmdir(tmp)
    return z


def poly_rings_ll(D, pk, poly):
    rings = []
    for q in polygons_of(poly):
        rings.append(_orient([tuple(x) for x in D.to_lonlat(pk, list(q.exterior.coords))], True))
        for h in q.interiors:
            rings.append(_orient([tuple(x) for x in D.to_lonlat(pk, list(h.coords))], False))
    return rings


def ll_poly(D, pk, poly):
    return safe_union([Polygon(D.to_lonlat(pk, list(q.exterior.coords)), [D.to_lonlat(pk, list(h.coords)) for h in q.interiors])
                       for q in polygons_of(poly)])


def build_shp(D, C, B, out, skip=frozenset(), strict_years=frozenset()):
    """strict_years: year plates whose shapefiles this run does not build on purpose (strict batches); other plates in
    skip were not exported."""
    # year_status: why each Working_YearN file exists or not — "written"; "no_recognised_working" (no line on the year's
    # plate was recognised as that year's working: it may be drawn but not recognised — review); "no_new_area" (the
    # recognised lines enclose no new area — review); "plate_not_exported"; "not_produced_strict". Neither of the review
    # states is evidence that the year has no working, and neither is a failed export.
    res = {"zips": {}, "areas": {}, "year_status": {}}
    ref = D.reference
    m = D.mine
    lv = Polygon(D.ref_plate()["lease_ring"])
    llp = ll_poly(D, ref, lv)
    area = poly_area_ha(llp)
    _, perim = GEOD.geometry_area_perimeter(llp)
    res["zips"]["Lease_Boundary"] = write_shp_zip(out, "Lease_Boundary", shapefile.POLYGON,
        [("NAME", "C", 40), ("ML_NO", "C", 20), ("AREA_HA", "N", 12, 4), ("PERIM_M", "N", 12, 2)],
        [(poly_rings_ll(D, ref, lv), ["LEASE BOUNDARY", m.get("ml_no", ""), round(area, 4), round(abs(perim), 2)])])
    res["areas"]["Lease_Boundary"] = area
    inv = {v: k for k, v in D.corr.items()}
    recs = []
    for name, s in D.supplied.items():
        if "utm" not in s:
            continue
        recs.append(((s["lon"], s["lat"]), [name, round(s["lat"], 8), round(s["lon"], 8), dd2dms(s["lat"], "N", "S"),
                                            dd2dms(s["lon"], "E", "W"), round(s["utm"][0], 3), round(s["utm"][1], 3), str(inv.get(name, ""))[:5]]))
    if recs:
        res["zips"]["Lease_Pillars"] = write_shp_zip(out, "Lease_Pillars", shapefile.POINT,
            [("PILLAR", "C", 10), ("LAT_DD", "N", 14, 8), ("LON_DD", "N", 14, 8), ("LAT_DMS", "C", 20), ("LON_DMS", "C", 20),
             ("UTM_E", "N", 14, 3), ("UTM_N", "N", 14, 3), ("DXF_LETTER", "C", 5)], recs)
    for pk in sorted([k for k, p in D.plates.items() if p["kind"] == "year" and p.get("year") and k in skip], key=lambda k: D.plates[k]["year"]):
        p = D.plates[pk]
        res["year_status"][f"Working_Year{p['year']}"] = (
            {"status": "not_produced_strict", "plate": p["plate_no"] or pk,
             "detail": "not produced: strict batches (--strict-batches) leave out the year shapefiles"} if pk in strict_years else
            {"status": "plate_not_exported", "plate": p["plate_no"] or pk,
             "detail": f"plate {p['plate_no'] or pk} was not exported (see the plate failures)"})
    years = sorted([k for k, p in D.plates.items() if p["kind"] == "year" and p.get("year") and k not in skip], key=lambda k: D.plates[k]["year"])
    for pk in years:
        p = D.plates[pk]
        y = p["year"]
        w = B.working_polygons(pk).get(y)
        info = B.derived[pk].get("working_info", {}).get(y)
        pno = p["plate_no"] or pk
        if w is None or w.is_empty:
            if info is None:
                yc = dict(getattr(D, "year_colours", {}) or {})
                idx = ", ".join(f"{ROMAN[v]} = ACI {k}" for k, v in sorted(yc.items(), key=lambda kv: kv[1]))
                res["year_status"][f"Working_Year{y}"] = {
                    "status": "no_recognised_working", "plate": pno, "review": True,
                    "detail": f"no line on plate {pno} was recognised as year {ROMAN[y]} working, so no Working_Year{y} file"
                              + ("" if y in yc.values() else f"; the year-wise colour index read from the drawing has no colour "
                                                             f"for year {ROMAN[y]} ({idx or 'no index'})")
                              + f". Year {ROMAN[y]} working may be drawn but not recognised (see the unresolved lines of plate "
                                f"{pno}): review required. This does not show that there is no year {ROMAN[y]} working."}
            else:
                res["year_status"][f"Working_Year{y}"] = {
                    "status": "no_new_area", "plate": pno, "review": True,
                    "detail": f"the {len(info['handles'])} line(s) recognised as year {ROMAN[y]} working on plate {pno} enclose no "
                              f"new area ({info['faces']} enclosed face(s)), so no Working_Year{y} file. They may be unclosed or "
                              f"lie inside earlier years: review required. This does not show that there is no year {ROMAN[y]} working."}
        if w is not None and not w.is_empty:
            res["year_status"][f"Working_Year{y}"] = {"status": "written", "plate": pno, "detail": ""}
            a = poly_area_ha(ll_poly(D, pk, w))
            hs = B.derived[pk]["working_info"][y]["handles"]
            res["zips"][f"Working_Year{y}"] = write_shp_zip(out, f"Working_Year{y}", shapefile.POLYGON,
                [("NAME", "C", 40), ("YEAR", "C", 5), ("YEAR_NO", "N", 3, 0), ("PLATE", "C", 6), ("AREA_HA", "N", 12, 4),
                 ("AREA_SQM", "N", 14, 2), ("DXF_LINES", "C", 254)],
                [(poly_rings_ll(D, pk, w), [C.fname(pk, "WORKING")[0][:40], ROMAN[y], y, p["plate_no"][:6], round(a, 4), round(a * 10000, 2), " ".join(hs)[:254]])])
            res["areas"][f"Working_Year{y}"] = a
        hatches = [it for it in C.items[pk] if it["feat"] == "REJECT" and it["t"] == "HATCH" and it["year"] == y and it.get("hpoly") is not None]
        labs = [l for l in C.labels[pk] if l["feat"] == "REJECT" and l["year"] == y]
        recs, tot = [], 0.0
        for it in hatches:
            a = poly_area_ha(ll_poly(D, pk, it["hpoly"]))
            tot += a
            recs.append((poly_rings_ll(D, pk, it["hpoly"]), [C.fname(pk, "REJECT")[0][:40], ROMAN[y], y, p["plate_no"][:6], round(a, 4), round(a, 4),
                                                             "HATCH", it["h"], (labs[0]["s"] if labs else "")[:80]]))
        if recs:
            res["zips"][f"Dump_Year{y}"] = write_shp_zip(out, f"Dump_Year{y}", shapefile.POLYGON,
                [("NAME", "C", 40), ("YEAR", "C", 5), ("YEAR_NO", "N", 3, 0), ("PLATE", "C", 6), ("AREA_HA", "N", 12, 4),
                 ("TOP_HA", "N", 12, 4), ("OUTLINE", "C", 8), ("DXF_HANDLE", "C", 12), ("LABEL", "C", 80)], recs)
            res["areas"][f"Dump_Year{y}"] = tot
    return res


def shp_shape_to_shapely(sh):
    parts = list(sh.parts) + [len(sh.points)]
    rings = [sh.points[parts[i]:parts[i + 1]] for i in range(len(parts) - 1)]
    polys = []
    for rg in rings:
        a = sum((x2 - x1) * (y2 + y1) for (x1, y1), (x2, y2) in zip(rg, rg[1:]))
        if a > 0:
            polys.append([rg, []])
        elif polys:
            polys[-1][1].append(rg)
    return safe_union([Polygon(o, h) for o, h in polys])


def _read_zip(d, z):
    tmp = tempfile.mkdtemp()
    with zipfile.ZipFile(os.path.join(d, z)) as zz:
        names = zz.namelist()
        zz.extractall(tmp)
    return names, os.path.join(tmp, z[:-4])


def check_shp(D, d):
    rows = []
    lease = ll_poly(D, D.reference, Polygon(D.ref_plate()["lease_ring"])).buffer(1e-6)
    for z in sorted(f for f in os.listdir(d) if f.endswith(".zip")):
        names, base = _read_zip(d, z)
        r = shapefile.Reader(base)
        nshp, nrec = len(r.shapes()), len(r.records())
        with open(base + ".shx", "rb") as fh:
            nshx = (len(fh.read()) - 100) // 8
        ok = all(any(n.endswith(e) for n in names) for e in EXTS)
        inside, area = True, 0.0
        for sh in r.shapes():
            if sh.shapeType == shapefile.POLYGON:
                parts = list(sh.parts) + [len(sh.points)]
                rings = [sh.points[parts[i]:parts[i + 1]] for i in range(len(parts) - 1)]
                for i, rg in enumerate(rings):
                    if rg[0] != rg[-1]:
                        ok = False
                    a = sum((x2 - x1) * (y2 + y1) for (x1, y1), (x2, y2) in zip(rg, rg[1:]))
                    if i == 0 and a <= 0:
                        ok = False
                g = shp_shape_to_shapely(sh)
                if not g.is_valid:
                    ok = False
                if not lease.contains(g):
                    inside = False
                area += poly_area_ha(g)
            elif not lease.buffer(1e-5).contains(Point(sh.points[0])):
                inside = False
        rows.append((z, f"{nshp}/{nshx}/{nrec}", "yes" if ok else "NO", "yes" if inside else "NO (see note)",
                     f"{area:.4f}" if area else "—", ", ".join(f[0] for f in r.fields[1:])))
        r.close()
    return rows


def shp_preview(D, d, fypl_ll=None, unassigned_ll=None):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from ezdxf import colors
    from matplotlib.patches import Patch
    ycol = {}
    for aci, y in sorted(D.year_colours.items()):
        r, g, b = colors.aci2rgb(aci)
        ycol.setdefault(y, (r / 255, g / 255, b / 255))
    fig, ax = plt.subplots(figsize=(11, 10))
    for z in sorted(f for f in os.listdir(d) if f.endswith(".zip")):
        _, base = _read_zip(d, z)
        r = shapefile.Reader(base)
        for sh, rec in zip(r.shapes(), r.records()):
            if sh.shapeType == shapefile.POINT:
                x, y = D.to_utm.transform(*sh.points[0])
                ax.plot(x, y, "ro")
                ax.annotate(rec["PILLAR"], (x, y), xytext=(5, 5), textcoords="offset points", color="red", weight="bold")
                continue
            for q in polygons_of(shp_shape_to_shapely(sh)):
                xs, ys = D.to_utm.transform(*zip(*q.exterior.coords))
                if z.startswith("Lease"):
                    ax.plot(xs, ys, "k-", lw=2)
                elif z.startswith("Working"):
                    c = ycol.get(rec["YEAR_NO"], (0.5, 0.5, 0.5))
                    ax.fill(xs, ys, color=c, alpha=0.35, lw=0)
                    ax.plot(xs, ys, color=c, lw=1.2)
                else:
                    ax.fill(xs, ys, color=ycol.get(rec["YEAR_NO"], (0.5, 0.5, 0.5)), alpha=0.8, hatch="///", ec="k", lw=0.8)
        r.close()
    for g, kw in ((fypl_ll, dict(color="k", ls="--", lw=1.2)),):
        if g is not None:
            for q in polygons_of(g):
                xs, ys = D.to_utm.transform(*zip(*q.exterior.coords))
                ax.plot(xs, ys, **kw)
    if unassigned_ll is not None:
        for q in polygons_of(unassigned_ll):
            if q.area < 1e-10:
                continue
            xs, ys = D.to_utm.transform(*zip(*q.exterior.coords))
            ax.fill(xs, ys, facecolor="none", edgecolor="orange", hatch="xx", lw=0.8)
    leg = [Patch(color=c, alpha=0.5, label=f"Working year {ROMAN[y]}") for y, c in sorted(ycol.items())]
    if fypl_ll is not None:
        leg.append(Patch(facecolor="none", edgecolor="k", ls="--", label="FIVE YEAR PIT LIMIT — not a shapefile"))
    if unassigned_ll is not None:
        leg.append(Patch(facecolor="none", edgecolor="orange", hatch="xx", label="inside the limit, not enclosed by any year line — QP to check"))
    leg.append(Patch(facecolor="w", edgecolor="k", hatch="///", label="Dump (hatched area) — fill colour = year"))
    ax.legend(handles=leg, loc="lower left", fontsize=8)
    ax.set_aspect("equal")
    ax.ticklabel_format(useOffset=False, style="plain")
    ax.tick_params(labelsize=7)
    ax.set_title(f"Shapefile preview (read back from the zips) — UTM {D.zone}N", fontsize=10)
    fig.savefig(os.path.join(d, "SHAPEFILES_preview.png"), dpi=110, bbox_inches="tight")
    plt.close(fig)
