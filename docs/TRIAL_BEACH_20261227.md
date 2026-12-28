# Trial on a real survey: a beach, ten drone surveys (27 December 2026)

First run of the heights steps on measured ground. Until now steps 5 to 11 had only seen made-up ground.

**Data.** Jan Tiede, *Multitemporal DSMs and orthomosaics of a beach nourishment at the Baltic Sea*, Zenodo,
[10.5281/zenodo.14247159](https://doi.org/10.5281/zenodo.14247159), CC BY 4.0. Ten DSMs and photos, November 2021 to November 2023, 0.5 m cells,
about 6,400 x 6,400 cells each, a strip 4 km long. 621 MB; the checksum agreed. The files are not in Git. The page states no height reference
and no accuracy, and there are no ground points with it.

## Result

* The app opened all ten height files and the photo without help, and every page from the photo to the register ran without an error.
* The plain sum of all height differences on the beach (23.9 ha) was worked out a second time without any code of the app (GDAL onto one 0.5 m
  grid, then a sum). After the fixes the two agree within 26 to 439 m3 in all ten comparisons. Before, they were up to 11,900 m3 apart.
* The largest change, new sand between 26-11-2021 and 13-02-2022: +158,700 m3 net in the app (+-7,600). The check gives +160,700 m3, and
  +158,400 m3 from cross-sections every 20 m.
* One comparison takes 2 to 4 seconds in the app, the report 4 seconds.

This says that the app works out correctly what is in the files. It does not say how good the surveys are: that needs points measured on the
ground.

## Faults found, all fixed, each with a test that fails on the old code

| Fault | What it did here | Now |
|---|---|---|
| On large areas the heights were read from the small copies (overviews) stored in the file for display | Ground 1 to 8 cm too high on average, single cells up to 2.9 m wrong; up to 11,900 m3 in one comparison. Every step that reads a large area was affected | The average is always made from the file's own cells |
| Unchanged ground drawn over trees | The smallest change that counts became 4 to 9 m, and the page said 0 m3 where 150,000 m3 had been put down | Blocks that jump like trees or water, or moved against the rest, are left out and named; with too little left nothing is compared. Drawn wrongly on purpose, the result stays within the +- |
| The height shift was measured on the coarse cells of a large site | A path 3 m wide took in the trees beside it: shift up to 6 cm out | Always measured at the files' own cells |
| Water and trees counted as digging | The register said 16.7 million m3 dug, nearly all of it sea | Accepted areas of water and vegetation are left out (a box on the page), and what was seen there is said |
| No coloured map for a site larger than about 2.1 x 1.5 km | The report came without its map | That map may be 1:5000 or 1:10000; plan sheets keep to 1:500, 1:1000 and 1:2000 |
| The +- was too small for a thin layer over a wide area | +-5,400 m3 where three choices of unchanged ground lay 15,800 m3 apart | Places that come in or drop out at the limit are included |
| A "no data" marker above -9000 (such as -999 or 0) could pass as a height in an averaged cell | Not here; found while looking for the first fault | The marker itself is looked for |

The first fault cannot be seen on made-up files, because they have no overviews.

## What the trial could not show

* The authors' paper ([10.3389/fmars.2025.1537066](https://doi.org/10.3389/fmars.2025.1537066)) prints volumes for the same dates (39,085 m3 for the
  first period). It counts sand only, gives no outline, and prints two different totals for some periods, so it is not a yardstick for the app.
* Not tried, because this survey has nothing for it: the accuracy check (step 9), the weighbridge check (step 11), the year-wise plan and dumps
  (step 7).
* A beach is not a mine: no steep benches, where a sideways offset between surveys matters most.

## Still open

* Very long, narrow sites are worked out on coarser cells (2 m here, 2.5 m for contours), because the grid covers the whole rectangle round them.
  The volumes agree with those at 0.5 m; fine contours do not show every detail. The page says which cell was used.
* On a tilted survey the tilt is reported, not taken out.

## Next

1. The granite quarry set (Zenodo 17322409, about 5.8 GB): benches, volumes, distances, year-wise plan.
2. The glacier set (Zenodo 10074530, about 3.7 GB), which appears to hold a list of ground points: accuracy check.
3. Best of all: two surveys of the own lease, with a surveyor's list of points and a few months of books.
