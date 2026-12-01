# Batched-mode probe — BHAREWA, BIHARAKALA, TIKARKALA FINAL.dxf

Engine 1.4.0. Requested stage: **global** — status **completed**, 83.4 s, process peak 235 MB.

## Stages

Private memory = commit charge.

| Stage | Seconds | RSS before | RSS after | Stage peak | Process peak | Private after | Private stage peak | Processed |
|---|---|---|---|---|---|---|---|---|
| 1-2 stream index + block extents | 72.84 | 71 MB | 133 MB | 161 MB | 161 MB | 466 MB | 495 MB | bytes read: 1750784624; entities indexed: 53319; largest entity MB: 32.08 |
| 3 global analysis on the skeleton | 10.08 | 133 MB | 235 MB | 235 MB | 235 MB | 597 MB | 597 MB | skeleton entities: 40495; skeleton source MB: 17.32; skeleton file MB: 17.92; compact POLYLINEs: 2; block definitions kept: 3 of 42 |

## File

1669.7 MB, 53319 model-space entities (2 paper-space not converted), scan 72.73 s (23.0 MB/s), block extents 0.02 s, 42 block definitions.

Sections (MB): HEADER 0.01, CLASSES 0.0, TABLES 0.29, BLOCKS 1.0, ENTITIES 1667.89, after ENTITIES (OBJECTS …) 0.48

Most frequent types: TEXT 30890, MTEXT 6288, LWPOLYLINE 6083, LINE 4188, POLYLINE 2487, CIRCLE 1376, INSERT 713, SPLINE 675, HATCH 605, POINT 14

How boxes were measured: streamed 53319


Largest entities (memory while indexing does not depend on these):

| Handle | Type | MB | Vertices |
|---|---|---|---|
| 2F2D9A0 | POLYLINE | 32.08 | 155869 |
| 24CD9E7 | POLYLINE | 32.08 | 155869 |
| 1662F2A | POLYLINE | 32.07 | 155869 |
| 15A2977 | POLYLINE | 32.07 | 155869 |
| 14E23C4 | POLYLINE | 32.07 | 155869 |
| 21594B7 | POLYLINE | 32.07 | 155869 |
| 1F1D5EB | POLYLINE | 32.07 | 155869 |
| 1FDA40E | POLYLINE | 32.07 | 155869 |
| 135F9D4 | POLYLINE | 32.07 | 155869 |
| ECA517 | POLYLINE | 31.78 | 155869 |

## Global analysis

Skeleton: 40495 entities, 17.32 MB of source, file 17.92 MB; 2 POLYLINEs read in compact form (largest 642 vertices); meshes left out: 0.

Why only these: texts (plate titles, mine details, coordinate labels, pillar letters) and closed or nearly closed 2D / 3D polylines (plate frames, lease candidates) — the only entities the global steps read; open polylines, other types and polygon / polyface meshes (no outline) are left to the batches.


## Plates

Reference: SURFACE_PLAN_OF_BHAREWA_BIHARAKALAN_TIKARKALA_LIME_STONE_BLOCK; lease: coordinate correspondence; fit: {'method': 'rigid fit on 21 corresponding corners (correspondence: geometry (unique))', 'rms': 1.0205773764350077, 'rot_deg': 0.016526274577499805, 'scale': 0.9998671776994594}

| Plate | No. | Kind | Source MB meeting its frame | Entities | Largest entity | MB by type |
|---|---|---|---|---|---|---|
| SURFACE GEOLOGICAL PLAN& SECTION OF BHAREWA, BIHARAKALAN , TIKARKALA LIME STONE BLOCK | 4A | geology | — | — | — | — |
| PROPOSED FIRST YEAR WORKING PLAN & SECTION OF BHAREWA, BIHARAKALAN , TIKARKALA LIME STONE BLOCK | 5A | year | — | — | — | — |
| PROPOSED SECOND YEAR WORKING PLAN & SECTION OF BHAREWA, BIHARAKALAN , TIKARKALA LIME STONE BLOCK | 5B | year | — | — | — | — |
| PROPOSED THIRD YEAR WORKING PLAN & SECTION OF BHAREWA, BIHARAKALAN , TIKARKALA LIME STONE BLOCK | 5C | year | — | — | — | — |
| PROPOSED FOURTH YEAR WORKING PLAN & SECTION OF BHAREWA, BIHARAKALAN , TIKARKALA LIME STONE BLOCK | 5D | year | — | — | — | — |
| PROPOSED FIFTH YEAR WORKING PLAN & SECTION OF BHAREWA, BIHARAKALAN , TIKARKALA LIME STONE BLOCK | 5E | year | — | — | — | — |
| MINE LAY OUT PLAN & SECTION OF BHAREWA, BIHARAKALAN , TIKARKALA LIME STONE BLOCK | 6 | layout | — | — | — | — |
| PROGRESSIVE CLOSURE PLAN & SECTION OF BHAREWA, BIHARAKALAN , TIKARKALA LIME STONE BLOCK | 8 | closure | — | — | — | — |
| FINANCIAL ASSURANCE AREA PLAN OF BHAREWA, BIHARAKALAN , TIKARKALA LIME STONE BLOCK | 10 | fa | — | — | — | — |
| CONCEPTUAL PLAN & SECTION OF BHAREWA, BIHARAKALAN , TIKARKALA LIME STONE BLOCK | 9 | conceptual | — | — | — | — |
| SURFACE PLAN OF BHAREWA, BIHARAKALAN , TIKARKALA LIME STONE BLOCK | 3 | surface | — | — | — | — |

Not converted: CERTIFIED THAT THIS PLAN IS CORRECT TO THE BEST OF MY KNOWLEDGE: cannot be aligned to the reference plate — no closed ring with the reference lease area (620.2264 ha) and perimeter on this plate; closed rings here: 3725F53 12.8868 ha/4 corners, 3725F5A 3.3254 ha/4
