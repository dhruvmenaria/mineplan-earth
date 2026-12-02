"""Streamed KML writing and streamed read-back checks.

The streamed writer (KMLWriter.write_kmz_stream) must produce byte-identical KMZs to document() + write_kmz() with the
same writer side effects (styles, stats, source-invalid list, decisions). The read-back (iter_kmz / KmzGeoms,
validate_kmz, written_output) reads the saved archive, never the writer's records, and must give the same results
as the previous whole-text implementations, kept here as the reference. Temporary body files and partial KMZs are
removed on failure and cancellation, and a failed or cancelled run never replaces the last successful output."""
from __future__ import annotations

import collections
import dataclasses
import hashlib
import json
import re
import sys
import zipfile
from pathlib import Path

import pytest
from shapely.geometry import Polygon

sys.path.insert(0, str(Path(__file__).parent))
import ibm_synth as SYN  # noqa: E402
from ibm_engine import kml as K  # noqa: E402
from ibm_engine import pipeline  # noqa: E402
from ibm_engine.checks import written_output  # noqa: E402
from ibm_engine.combined import build_combined  # noqa: E402
from ibm_engine.features import Builder  # noqa: E402
from ibm_engine.params import DEFAULT  # noqa: E402
from ibm_engine.source import Cancelled  # noqa: E402

NS = K.NS


# ------------------------------------------------------------------ reference: the whole-text implementations
def ref_validate_kmz(path, tree_count_src, lease_name="LEASE BOUNDARY"):
    chk = collections.OrderedDict()
    issues = []
    names, txt = K.read_kmz(path)
    chk["19 KMZ valid"] = "doc.kml" in names
    root, geoms = K.kml_geoms(txt)
    styles = {s.get("id"): s for s in root.iter(NS + "Style")}
    poly_ok = True
    for name, tag, rings, tess, desc, st in geoms:
        if tag == "Polygon":
            s = styles.get(st.lstrip("#"))
            ls = s.find(NS + "LineStyle") if s is not None else None
            ps = s.find(NS + "PolyStyle") if s is not None else None
            if ls is None or ps is None or float(ls.findtext(NS + "width")) < 2 or ps.findtext(NS + "outline") != "1" \
                    or not ls.findtext(NS + "color").startswith("ff"):
                poly_ok = False
    chk["18 polygon outline visible"] = poly_ok
    chk["19 ≥7 decimals"] = all(len(c.split(",")[0].split(".")[-1]) >= 7 for _, _, rings, _, _, _ in geoms for r in rings for c in r.split()[:2])
    chk["19 tessellate=1"] = all(t == "1" for _, tag, _, t, _, _ in geoms if tag in ("LineString", "Polygon"))
    bad = npoly = 0
    for name, tag, rings, _, _, _ in geoms:
        if tag == "Polygon":
            npoly += 1
            if not Polygon(K.parse_coords(rings[0]), [K.parse_coords(r) for r in rings[1:]]).is_valid:
                bad += 1
                issues.append(f'invalid polygon "{name}"')
    chk["3 polygons valid"] = (bad == 0, f"{npoly - bad}/{npoly} valid")
    seen = collections.Counter((n, tag, rings[0]) for n, tag, rings, _, _, _ in geoms if tag == "Polygon")
    dups = [k for k, v in seen.items() if v > 1]
    dup_src = []
    for k in dups:
        hs = sorted({h for n, tag, r, _, d, _ in geoms if tag == "Polygon" and (n, tag, r[0]) == k for h in re.findall(r"handle (\w+)", d)})
        dup_src.append((k[0], hs))
    chk["4 no duplicate polygons"] = (len(dups) == 0 or all(len(h) > 1 for _, h in dup_src),
                                      f"{len(dups)} identical pairs" + (" — duplicated entities in the DXF itself (kept, zero loss): "
                                                                        + "; ".join(f"{n} {'='.join(h)}" for n, h in dup_src) if dups else ""))
    untr = [n for n, tag, _, _, d, _ in geoms if not re.search(r"handle|DERIVED|printed on plate|Source", d)]
    chk["6 zero invented (every placemark traceable)"] = (len(untr) == 0, f"{len(untr)} untraceable")
    labs = [n for n, tag, _, _, _, st in geoms if st.startswith("#label")]
    badl = [l for l in labs if K.FMT_CODES.search(l)]
    chk["8 labels clean"] = (len(badl) == 0, f"{len(labs)} labels, {len(badl)} with codes")
    chk["9 no UNMAPPED folder"] = "UNMAPPED" not in txt
    trees = sum(1 for _, _, _, _, _, st in geoms if st.startswith("#tree"))
    chk["10 plantation count"] = (trees == tree_count_src, f"source {tree_count_src} = output {trees}")
    chk["14 lease present"] = f">{K.xesc(lease_name)}<" in txt
    cbad = cn = 0
    for name, tag, rings, _, desc, st in geoms:
        m = re.search(r"RGB \((\d+), (\d+), (\d+)\)", desc)
        if not m:
            continue
        s = styles.get(st.lstrip("#"))
        col = None
        for sub in ("LineStyle", "IconStyle"):
            el = s.find(NS + sub)
            if el is not None and el.findtext(NS + "color"):
                col = el.findtext(NS + "color")
                break
        if col is None:
            continue
        cn += 1
        if K.kml_decode(col)[0] != tuple(int(v) for v in m.groups()):
            cbad += 1
    chk["16 colours = source (aabbggrr decoded)"] = (cbad == 0, f"{cn - cbad}/{cn} match")
    return chk, issues, geoms


def ref_written_output(D, kmz_path, pk):
    import math as _m
    names, txt = K.read_kmz(kmz_path)
    root, geoms = K.kml_geoms(txt)
    ids = {e.get("id") for e in root.iter() if e.get("id")}
    p = D.plates[pk]
    c = p["lease_poly"].centroid
    lon0, lat0 = D.to_lonlat(pk, [(c.x, c.y)])[0]
    out = {"placemarks": len(geoms), "nonfinite": 0, "out_of_region": 0, "open_rings": 0, "short_rings": 0, "holes_outside": 0,
           "bad_style_refs": 0, "lease": None}
    for name, tag, rings, _, desc, st in geoms:
        if st and st.lstrip("#") not in ids:
            out["bad_style_refs"] += 1
        for r in rings:
            pts = [tuple(float(v) for v in t.split(",")[:2]) for t in r.split()]
            if any(not (_m.isfinite(x) and _m.isfinite(y)) for x, y in pts):
                out["nonfinite"] += 1
                continue
            if any(abs(x - lon0) > 0.5 or abs(y - lat0) > 0.5 for x, y in pts):
                out["out_of_region"] += 1
            if tag == "Polygon":
                if pts[0] != pts[-1]:
                    out["open_rings"] += 1
                if len(pts) < 4:
                    out["short_rings"] += 1
        if tag == "Polygon" and len(rings) > 1:
            outer = Polygon(K.parse_coords(rings[0]))
            for h in rings[1:]:
                if not outer.buffer(1e-9).contains(Polygon(K.parse_coords(h))):
                    out["holes_outside"] += 1
    lease = [g for g in geoms if g[1] == "Polygon" and g[0] == "LEASE BOUNDARY"]
    if lease:
        kp = K.parse_coords(lease[0][2][0])[:-1]
        src = D.to_lonlat(pk, p["lease_ring"])
        to = D.to_utm
        ku = [to.transform(x, y) for x, y in kp]
        su = [to.transform(x, y) for x, y in src]
        dmax = max(min(_m.dist(a, b) for b in ku) for a in su) if ku else float("inf")
        ak, as_ = Polygon(ku).area, Polygon(su).area
        lk, ls = Polygon(ku).length, Polygon(su).length
        out["lease"] = {"vertices_source": len(src), "vertices_kmz": len(kp), "same_vertex_count": len(kp) == len(src), "max_vertex_m": dmax,
                        "area_diff_pct": (ak - as_) / as_ * 100 if as_ else float("nan"),
                        "perimeter_diff_pct": (lk - ls) / ls * 100 if ls else float("nan")}
    lz = out["lease"] or {}
    out["ok"] = (not any(out[k] for k in ("nonfinite", "out_of_region", "open_rings", "short_rings", "holes_outside", "bad_style_refs"))
                 and bool(lz) and lz["same_vertex_count"] and lz["max_vertex_m"] <= 0.001 and abs(lz["area_diff_pct"]) <= 0.001)
    return out


# ------------------------------------------------------------------ fixtures
def _plan_with_extras(tmp_path):
    """The synthetic plan plus attributed block INSERTs, a degenerate ring and the certificate text."""
    import ezdxf
    dxf = SYN.make_plan(str(tmp_path / "p.dxf"), index_furniture=True)
    doc = ezdxf.readfile(dxf)
    blk = doc.blocks.new("WELLSYM")
    blk.add_circle((0, 0), 2.0)
    blk.add_attdef("NAME", (3, 3), dxfattribs={"height": 1.5})
    cx, cy = Polygon(SYN.LEASE).centroid.coords[0]
    for i in range(3):
        doc.modelspace().add_blockref("WELLSYM", (i * 900.0 + cx, cy)).add_auto_attribs({"NAME": f"W{i}"})
        doc.modelspace().add_lwpolyline([(i * 900.0 + cx + 12, cy + 7), (i * 900.0 + cx + 26, cy + 10)], close=True)
    doc.saveas(dxf)
    return dxf


@pytest.fixture(scope="module")
def analysed(tmp_path_factory):
    out = []
    for name, make in (("plan", _plan_with_extras), ("large", lambda d: SYN.make_large_plan(str(d / "l.dxf"), contours_per_plate=60))):
        d = tmp_path_factory.mktemp(name)
        dxf = make(d)
        D, C = pipeline.analyse(dxf, log=lambda s: None)
        out.append((name, d, D, C))
    return out


def _lookat(D, pk):
    c = D.plates[pk]["lease_poly"].centroid
    return D.to_lonlat(pk, [(c.x, c.y)])[0]


# ------------------------------------------------------------------ writer
def test_streamed_writer_is_byte_identical(analysed):
    for name, d, D, C in analysed:
        B = Builder(D, C)
        for pk in D.plates:
            a, b = d / f"{pk}_text.kmz", d / f"{pk}_stream.kmz"
            n_dec = len(D.decisions)
            W1 = K.KMLWriter(D)
            K.write_kmz(a, W1.document(B.plate_tree(pk), _lookat(D, pk)))
            dec1 = D.decisions[n_dec:]
            n_dec = len(D.decisions)
            W2 = K.KMLWriter(D)
            W2.write_kmz_stream(B.plate_tree(pk), _lookat(D, pk), b)
            dec2 = D.decisions[n_dec:]
            assert a.read_bytes() == b.read_bytes(), (name, pk)
            assert W1.stats == W2.stats and list(W1.styles.items()) == list(W2.styles.items())
            assert W1.source_invalid == W2.source_invalid and dec1 == dec2
            assert not list(d.glob("*.tmp"))
        comb, _ = build_combined(D, C, B, DEFAULT)
        if comb is not None:
            W1, W2 = K.KMLWriter(D), K.KMLWriter(D)
            K.write_kmz(d / "comb_text.kmz", W1.document(comb, _lookat(D, D.reference)))
            comb2, _ = build_combined(D, C, B, DEFAULT)
            W2.write_kmz_stream(comb2, _lookat(D, D.reference), d / "comb_stream.kmz")
            assert (d / "comb_text.kmz").read_bytes() == (d / "comb_stream.kmz").read_bytes()


def test_empty_folders_and_root_placemarks_stream_like_document(tmp_path, analysed):
    """Folder emptiness (nested empty folders vanish), root-level placemarks and descriptions."""
    from ibm_engine.features import F
    name, d, D, C = analysed[0]
    pk = next(iter(D.plates))
    full = Builder(D, C).plate_tree(pk)
    some_pms = [pm for f in full["children"] for pm in f["pms"]][:3]
    tree = F("ROOT", [("Plan", "x")], children=[F("empty", children=[F("deeper empty")]), F("one", children=[F("inner", pms=some_pms[:1])]),
                                                F("nodesc", pms=some_pms[1:2])], pms=some_pms[2:3])
    tree2 = F("ROOT", [("Plan", "x")], children=[F("empty", children=[F("deeper empty")]), F("one", children=[F("inner", pms=some_pms[:1])]),
                                                 F("nodesc", pms=some_pms[1:2])], pms=some_pms[2:3])
    K.write_kmz(tmp_path / "a.kmz", K.KMLWriter(D).document(tree, _lookat(D, pk)))
    K.KMLWriter(D).write_kmz_stream(tree2, _lookat(D, pk), tmp_path / "b.kmz")
    assert (tmp_path / "a.kmz").read_bytes() == (tmp_path / "b.kmz").read_bytes()


# ------------------------------------------------------------------ read-back
def test_streamed_readback_matches_whole_text(analysed):
    for name, d, D, C in analysed:
        for kmz in sorted(d.glob("*_stream.kmz")):
            assert list(K.KmzGeoms(kmz)) == K.kml_geoms(K.read_kmz(kmz)[1])[1]
            pk = kmz.name[:-len("_stream.kmz")]
            if pk not in D.plates:
                continue
            a = K.validate_kmz(kmz, len([1]), "LEASE BOUNDARY")
            b = ref_validate_kmz(kmz, len([1]), "LEASE BOUNDARY")
            assert a[0] == b[0] and a[1] == b[1]
            assert list(a[2]) == b[2]
            assert written_output(D, kmz, pk) == ref_written_output(D, kmz, pk)


def _kmz(path, doc):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("doc.kml", doc.encode("utf-8"))
    return path


STY = ('<Style id="poly_ff0000"><LineStyle><color>ff0000ff</color><width>2.5</width></LineStyle><PolyStyle><color>330000ff</color>'
       '<fill>1</fill><outline>1</outline></PolyStyle></Style><Style id="thin"><LineStyle><color>ff00ff00</color><width>1</width></LineStyle>'
       '<PolyStyle><outline>1</outline></PolyStyle></Style><Style id="label_x"><IconStyle><scale>0</scale></IconStyle>'
       '<LabelStyle><color>ff00ff00</color></LabelStyle></Style>')


def _pm(name, geom, style="#poly_ff0000", desc="DXF handle 1A, RGB (255, 0, 0)"):
    return f"<Placemark><name>{name}</name><description><![CDATA[{desc}]]></description><styleUrl>{style}</styleUrl>{geom}</Placemark>"


def _poly(coords, holes=(), tess="1"):
    inner = "".join(f"<innerBoundaryIs><LinearRing><coordinates>{h}</coordinates></LinearRing></innerBoundaryIs>" for h in holes)
    return (f"<Polygon><tessellate>{tess}</tessellate><outerBoundaryIs><LinearRing><coordinates>{coords}</coordinates></LinearRing>"
            f"</outerBoundaryIs>{inner}</Polygon>")


SQ = "80.12345670,24.12345670,0 80.12355670,24.12345670,0 80.12355670,24.12355670,0 80.12345670,24.12345670,0"
BOW = "80.12345670,24.12345670,0 80.12355670,24.12355670,0 80.12355670,24.12345670,0 80.12345670,24.12355670,0 80.12345670,24.12345670,0"


@pytest.mark.parametrize("case", ["ok", "duplicates", "unmapped_nolease", "colour_mismatch_label_codes", "invalid_and_thin",
                                  "styles_after_placemarks", "short_decimals_no_tessellate", "missing_style_ref"])
def test_validate_kmz_matches_reference_on_crafted_files(tmp_path, case):
    pms = [_pm("LEASE BOUNDARY", _poly(SQ)), _pm("Pit", _poly(SQ.replace("670", "671")), desc="DXF handle 2B, RGB (255, 0, 0)")]
    styles = STY
    if case == "duplicates":
        pms += [_pm("Dump", _poly(SQ.replace("670", "672")), desc="DXF handle 3C"), _pm("Dump", _poly(SQ.replace("670", "672")), desc="DXF handle 4D"),
                _pm("Dump", _poly(SQ.replace("670", "673")), desc="DXF handle 5E"), _pm("Dump", _poly(SQ.replace("670", "673")), desc="DXF handle 5E")]
    if case == "unmapped_nolease":
        pms = pms[1:] + ['<Folder><name>UNMAPPED</name>' + _pm("x", _poly(SQ.replace("670", "674"))) + "</Folder>"]
    if case == "colour_mismatch_label_codes":
        pms += [_pm("Road", _poly(SQ.replace("670", "675")), desc="DXF handle 6F, RGB (0, 0, 255)"),
                _pm("\\PLabel", "<Point><coordinates>80.12345670,24.12345670,0</coordinates></Point>", "#label_x", "printed on plate, RGB (0, 255, 0)"),
                _pm("Tree 1", "<Point><coordinates>80.12345670,24.12345670,0</coordinates></Point>", "#tree_1", "Source tree")]
    if case == "invalid_and_thin":
        pms += [_pm("Bow", _poly(BOW), "#thin"), _pm("Ghost", _poly(SQ.replace("670", "676")), "#thin", "no source at all")]
    if case == "short_decimals_no_tessellate":
        pms += [_pm("Short", _poly("80.1,24.1,0 80.2,24.1,0 80.2,24.2,0 80.1,24.1,0", tess="0"))]
    if case == "missing_style_ref":
        pms += [_pm("Nostyle", _poly(SQ.replace("670", "677")), "#does_not_exist", "DXF handle 7A")]
    body = "".join(pms)
    doc = ('<?xml version="1.0" encoding="UTF-8"?>\n<kml xmlns="http://www.opengis.net/kml/2.2"><Document><name>t</name>'
           + (f"{body}{styles}" if case == "styles_after_placemarks" else f"{styles}{body}") + "</Document></kml>")
    p = _kmz(tmp_path / f"{case}.kmz", doc)
    a = K.validate_kmz(p, 1)
    b = ref_validate_kmz(p, 1)
    assert a[0] == b[0] and a[1] == b[1] and list(a[2]) == b[2]


def test_readback_releases_placemarks(tmp_path):
    """iter_kmz does not keep finished placemarks: memory follows one placemark, not the file."""
    import tracemalloc
    body = "".join(_pm(f"P{i}", _poly(SQ), desc=f"DXF handle {i:X}, " + "x" * 2000) for i in range(3000))
    p = _kmz(tmp_path / "big.kmz", '<?xml version="1.0" encoding="UTF-8"?>\n<kml xmlns="http://www.opengis.net/kml/2.2"><Document>'
             + STY + "<Folder><name>F</name>" + body + "</Folder></Document></kml>")
    tracemalloc.start()
    n = 0
    for _ in K.iter_kmz(p):
        n += 1
    cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert n == 3000
    assert peak < 2 * 2 ** 20, peak                      # the text alone is ~6 MB


# ------------------------------------------------------------------ cleanup on failure and cancellation
def test_writer_removes_temp_and_partial_kmz(tmp_path, analysed, monkeypatch):
    """Cancelled while the body is streamed, failing in a placemark, failing while the archive member is written:
    no temporary body file and no partial KMZ are left."""
    name, d, D, C = analysed[1]
    pk = next(iter(D.plates))
    B = Builder(D, C)
    out = tmp_path / "x.kmz"
    monkeypatch.setattr(K.KMLWriter, "CHECK_EVERY", 1)

    def cancel():
        raise Cancelled("cancelled by the test")
    with pytest.raises(Cancelled):
        K.KMLWriter(D).write_kmz_stream(B.plate_tree(pk), _lookat(D, pk), out, check=cancel)
    assert not list(tmp_path.iterdir())
    real = K.KMLWriter.pm_xml
    calls = {"n": 0}

    def failing(self, pm):
        calls["n"] += 1
        if calls["n"] == 25:
            raise RuntimeError("injected placemark failure")
        return real(self, pm)
    monkeypatch.setattr(K.KMLWriter, "pm_xml", failing)
    with pytest.raises(RuntimeError):
        K.KMLWriter(D).write_kmz_stream(B.plate_tree(pk), _lookat(D, pk), out)
    assert not list(tmp_path.iterdir())
    monkeypatch.setattr(K.KMLWriter, "pm_xml", real)
    seen = {}

    def half_copy(src, dst, length=0):                         # the archive exists, half written, when it fails
        dst.write(src.read(1000))
        seen["kmz_existed"] = out.exists()
        raise OSError("disk full (injected)")
    monkeypatch.setattr(K.shutil, "copyfileobj", half_copy)
    with pytest.raises(OSError):
        K.KMLWriter(D).write_kmz_stream(B.plate_tree(pk), _lookat(D, pk), out)
    assert seen["kmz_existed"] and not list(tmp_path.iterdir())


def _tree_files(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in Path(root).rglob("*") if p.is_file()}


def _interrupt_writes(monkeypatch, which, exc):
    """Make the streamed writer check after every piece, and raise exc inside the chosen KMZ's stream."""
    monkeypatch.setattr(K.KMLWriter, "CHECK_EVERY", 1)
    real = K.KMLWriter.write_kmz_stream
    state = {"n": 0}

    def write(self, rootf, lookat, path, check=None):
        state["n"] += 1
        hit = which(state["n"], str(path))

        def chk():
            if hit:
                raise exc
            if check is not None:
                check()
        return real(self, rootf, lookat, path, check=chk)
    monkeypatch.setattr(K.KMLWriter, "write_kmz_stream", write)


MODES = {"single": dict(batched_mode="single"), "tiled": dict(batched_mode="batched", batch_mb=0.05, tile_mb=0.01)}


@pytest.mark.parametrize("mode", list(MODES))
@pytest.mark.parametrize("kind", ["cancel", "error"])
def test_failed_or_cancelled_run_keeps_last_good_output(tmp_path, monkeypatch, mode, kind):
    """Cancelled while the second KMZ is streamed, or failing at job level while the combined KMZ is streamed: no
    temporary body file or partial KMZ anywhere, CURRENT.json does not move, the last good output is byte-for-byte
    untouched, and the run's own folder says it did not finish."""
    dxf = SYN.make_large_plan(str(tmp_path / "l.dxf"), contours_per_plate=60)
    prm = dataclasses.replace(DEFAULT, **MODES[mode])
    root = tmp_path / "out"
    good = pipeline.run(dxf, root, params=prm, overlays=False, log=lambda s: None)
    current = json.loads((root / "CURRENT.json").read_text(encoding="utf-8"))
    before = _tree_files(good["out"])
    if kind == "cancel":
        _interrupt_writes(monkeypatch, lambda n, p: n == 2, Cancelled("cancelled by the test"))
    else:
        _interrupt_writes(monkeypatch, lambda n, p: "COMBINED" in p, RuntimeError("injected failure in the combined KMZ"))
    with pytest.raises((Cancelled, RuntimeError)):
        pipeline.run(dxf, root, params=prm, overlays=False, log=lambda s: None)
    assert json.loads((root / "CURRENT.json").read_text(encoding="utf-8")) == current
    assert _tree_files(good["out"]) == before
    assert not [p for p in root.rglob("*") if p.name.endswith(".tmp")]
    failed = [j for j in (root / "jobs").iterdir() if j.name != good["job_id"]][0]
    meta = json.loads((failed / "job.json").read_text(encoding="utf-8"))
    assert meta["status"] == ("cancelled" if kind == "cancel" else "failed")
    assert not (failed / "output").exists() and not (failed / "batch_work").exists()
    for k in (failed / "partial_output_DO_NOT_USE").rglob("*.kmz"):   # only KMZs finished before the interruption
        with zipfile.ZipFile(k) as z:
            assert z.testzip() is None and "doc.kml" in z.namelist()
    if kind == "error":
        assert not list((failed / "partial_output_DO_NOT_USE").rglob("*COMBINED*.kmz"))


def test_plate_write_error_is_isolated_and_cleaned(tmp_path, monkeypatch):
    """A writing error in one plate removes that plate's partial KMZ and temporary file and is reported as a 🔴
    plate failure; the other plates are written and kept, but the run is not published (output_INCOMPLETE)."""
    dxf = SYN.make_large_plan(str(tmp_path / "l.dxf"), contours_per_plate=60)
    _interrupt_writes(monkeypatch, lambda n, p: n == 2, RuntimeError("injected plate write failure"))
    R = pipeline.run(dxf, tmp_path / "out", params=dataclasses.replace(DEFAULT, batched_mode="single"), overlays=False,
                     log=lambda s: None)
    assert len(R["plate_failures"]) == 1 and "injected plate write failure" in next(iter(R["plate_failures"].values()))
    assert not [p for p in (tmp_path / "out").rglob("*") if p.name.endswith(".tmp")]
    failed_pk = next(iter(R["plate_failures"]))
    assert failed_pk not in R["kmz"] and len(R["kmz"]) >= 1
    man = json.loads((Path(R["out"]) / "run_manifest.json").read_text(encoding="utf-8"))
    assert man["complete"] is False and failed_pk in man["plate_export_failures"]
    assert R["published"] is False and Path(R["out"]).name == pipeline.INCOMPLETE_DIR   # never the current result
