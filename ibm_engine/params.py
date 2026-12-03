"""All tolerances in one place (guide section 7). Logged in every report."""
from dataclasses import dataclass, asdict, field


@dataclass(frozen=True)
class Params:
    curve_sagitta_m: float = 0.02          # step 7 flattening
    curve_max_segment_m: float = 1.0       # step 7 densify
    region_buffer_m: float = 12.0          # step 3 map region around lease
    vertex_dedup_m: float = 0.002          # step 2
    plate_copy_residual_m: float = 0.001   # step 2 copy test (yellow above)
    plate_copy_fail_m: float = 0.5         # step 2 copy test (red above)
    pillar_text_to_letter_m: float = 30.0  # step 5
    pillar_letter_to_vertex_m: float = 15.0
    fit_green_rms_m: float = 2.0           # step 6
    fit_red_rms_m: float = 10.0
    snap_m: float = 0.3                    # step 10 line-end snapping
    pit_join_m: float = 0.5                # step 10 pit pieces
    ring_gap_close_m: float = 0.5          # steps 8/10
    tree_pair_m: float = 3.0               # step 8
    tree_crown_max_m2: float = 20.0
    block_min_m2: float = 120.0            # plantation block size
    block_max_m2: float = 400.0
    dump_zone_m: float = 9.0
    dump_line_inside: float = 0.70
    wall_zone_m: float = 1.5
    msy_zone_m: float = 2.0
    survey_symbol_m: float = 2.5
    bm_m: float = 6.0
    dip_m: float = 6.0
    label_m: float = 3.0
    label_same_colour_m: float = 12.0
    kinship_m: float = 2.0
    text_fallback_m: float = 5.0
    orphan_pit_rl_m: float = 25.0
    deepening_fraction: float = 0.10
    same_feature_hausdorff_m: float = 0.5
    same_feature_length_m: float = 1.0
    output_decimals: int = 8
    lease_area_tolerance_pct: float = 0.5
    roundtrip_hausdorff_m: float = 0.05
    roundtrip_area_pct: float = 0.1
    poly_fill_alpha: int = 0x33            # set 0 for outline-only polygons
    derived_fill_alpha: int = 0x59
    max_file_mb: float = 300.0             # single-pass mode loads the whole DXF; larger files go through batched mode
    batched_mode: str = "auto"             # "auto" (batched above batched_above_mb), "batched", "single"
    batched_above_mb: float = 150.0
    batch_mb: float = 60.0                 # source bytes per batch (entities meeting the batch's plate frames)
    batched_combined: bool = True          # keep reference + year plates in one batch for the combined KMZ / year shapefiles
    plate_store: bool = False              # classification keeps item geometry on disk (plate_store.py), not in memory
    plate_store_cache_mb: float = 64.0     # geometry cache of the plate store (bounded)
    tile_extraction: bool = True           # batched mode: bulk geometry read tile by tile into the plate store (switches it on)
    tile_mb: float = 16.0                  # source MB per extraction tile
    skeleton_compact_vertices: int = 100    # global analysis: POLYLINEs with >= this many vertices read in compact form
    label_to_vertex_m: float = 40.0        # a coordinate label within this distance of a corner names that corner
    lease_search_evals: int = 200000       # bounded work: coordinate correspondence over all candidate rings
    lease_search_seconds: float = 60.0
    lease_barrier_max_vertices: int = 2000  # barrier test: rings with more vertices are not offset inward (recorded)
    align_evals: int = 20000               # bounded work: one plate-to-reference ring match
    align_seconds: float = 20.0

    def as_dict(self):
        return asdict(self)


DEFAULT = Params()


def effective(params, batched):
    """The settings a run really uses. Tiled extraction applies to batched mode only and writes into the plate
    store, so it switches the store on; single-pass mode is left exactly as given."""
    from dataclasses import replace
    if batched and params.tile_extraction and not params.plate_store:
        return replace(params, plate_store=True)
    return params


def describe_large(params, batched):
    """One line for the log and the report: how a run handles memory."""
    if not batched:
        return ("single-pass: the whole drawing is loaded" + ("; plate store on" if params.plate_store else "")
                + " (batched mode starts above " f"{params.batched_above_mb:g} MB or with --mode batched)")
    tiles = (f"tiled extraction ON ({params.tile_mb:g} MB tiles), plate store ON ({params.plate_store_cache_mb:g} MB cache)"
             if params.tile_extraction else "tiled extraction OFF (each batch loaded whole; --no-tiles)")
    strict = ("strict batches ON: no combined KMZ and no year shapefiles (--strict-batches)" if not params.batched_combined
              else "strict batches OFF: reference and year plates grouped for the combined KMZ and year shapefiles")
    return f"batched ({params.batch_mb:g} MB batches); {tiles}; {strict}"
