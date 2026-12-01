# Transformation chain (engine 1.2.0)

One chain, each stage applied exactly once, in this order. Nothing is snapped, repaired or
simplified on the way; the lease ring in particular is written vertex for vertex.

| # | Stage | Where | What it does | Recorded in |
|---|---|---|---|---|
| 1 | OCS / block → WCS | `extract.Extractor` (wraps the app's `vendor/cad_to_gis.DXFExtractor`) | entity coordinates to world coordinates; INSERTs expanded with composed block transforms (nested blocks, mirroring, ByBlock colour); arcs, bulges, ellipses and splines flattened (`curve_sagitta_m`, finer for small rings) | geometry status per entity (`ok` / `partial` / `unsupported` / …) |
| 2 | Plate → reference plate | `align.match_rings` (chosen in `lease.select`) | rigid transform (rotation + shift, never scale or mirror) that puts each plate's lease ring onto the reference plate's lease ring | `plates.<key>.align` → QA report "Requested vs exported plates", decision log |
| 3 | Drawing units → metres | `Drawing.unit_to_m` | one scale factor: frame-size guess, confirmed by the declared lease area (m / mm / cm / ft) or by the unit at which the printed coordinates fit | "Drawing units" row; decisions case 18 |
| 4 | Drawing (metres) → UTM | `controls.calibrate` | **rigid** (rotation + shift) when the fitted similarity scale is 1 within max(`AUTO_SCALE_TOLERANCE` = 0.001, 3σ of the scale estimate); otherwise **similarity** (scale + rotation + shift) with a review flag. Both fits, residuals and leave-one-out check points are reported | "Coordinate evidence" section; `D.calibration` |
| 5 | UTM → WGS 84 lon/lat | `pyproj` (`Drawing.to_ll`) | EPSG:326zz → EPSG:4326, `always_xy` (longitude first) | CRS row; independent Krüger-series check |

`Drawing.to_utm_pts(plate, pts)` = stage 4 ∘ stage 3 ∘ stage 2; `Drawing.to_lonlat` adds stage 5.
`from_utm` is the exact inverse (used by the round-trip check).

**Policy.** The transformation type is decided once per drawing from the controls (stage 4).
Plates are never scaled against each other (stage 2 is rigid); a plate whose lease is not congruent
with the reference lease is not converted and is reported with its candidates.

**What the checks prove — and what they do not.**

* Round trip (KMZ → lon/lat → UTM → drawing vs an independent fine read): the written file
  reproduces the drawing within `roundtrip_hausdorff_m` (0.05 m); area within 0.1 % or, for small or
  curved rings, within perimeter × (flattening sagitta + two output coordinate steps).
* Written-output check (`checks.written_output`): parses the KMZ on its own — finite coordinates,
  longitude first inside the drawing's region, closed rings with ≥ 4 positions, holes inside their shell,
  every `styleUrl` resolving — and compares the LEASE BOUNDARY vertex by vertex (same vertex count,
  ≤ 1 mm, area/perimeter differences).
* Control fit + leave-one-out: the drawing agrees with the coordinates printed on it.
* None of these measure geographic accuracy against an independent survey. The report says
  "not measured" for that.

**Feature polygons that cannot be written as drawn.** Two cases are handled and disclosed, never
silent: consecutive vertices closer than `vertex_dedup_m` (2 mm) are merged; a polygon that is valid
in the drawing but would become invalid on the 8-decimal output grid (rings touching within ~1 mm) is
written on that grid by GEOS precision reduction and the area change is logged (decision case 26).
A polygon already invalid in the drawing is written as drawn and reported as a drawing defect.
The lease is never altered by either rule.
