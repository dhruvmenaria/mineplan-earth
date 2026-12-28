# Trial on a real quarry: granite near Bengaluru (27 December 2026)

Second run on measured ground, after the beach (`TRIAL_BEACH_20261227.md`), and the first with steep benches, a deep pit and a photo of 725
million pixels. Steps 5, 6, 7, 8 and 10 were used in the real app window.

**Data.** Oussama Himmy and others, *Monitoring of granite quarries using deep learning and UAV photogrammetry in Bengaluru, India*, Zenodo,
[10.5281/zenodo.17322409](https://doi.org/10.5281/zenodo.17322409), CC BY 4.0; paper
[10.1371/journal.pone.0334493](https://doi.org/10.1371/journal.pone.0334493). Used: the photo (16,353 x 44,321 pixels of 4.6 cm), the drone's
surface model (cells of 4.6 cm), the "before" model and the outlines of two pits (13.3 and 27.6 ha). All checksums agreed. Not downloaded: the
point cloud. The files are not in Git.

**What the set is, and is not.** There is one drone survey (8 March 2024 in the file; the paper also says July 2023). The "before" file is not a
survey: it is NASADEM, a satellite model of about 30 m, in whole metres, stretched onto the drone's fine cells. There are no ground points, and
the height reference of the drone file is not stated.

## Result

* **The app adds up correctly.** The sum of all height differences inside the two outlines was worked out a second time without any code of the
  app: 9,511,918 m3 net dug. The app gives 9,511,911 m3 on the same basis.
* **How much was really dug is only roughly known.** Six bare fields, chosen on the photo before any height was looked at, lie 1.0 to 5.1 m
  higher in the drone file than in the satellite model, 2.6 m on average. With that taken out the app says:

  | Pit | Dug m3 | Put down m3 | +- m3 |
  |---|---|---|---|
  | South | 3,828,180 | 118,651 | 200,212 |
  | North | 7,105,318 | 231,481 | 403,393 |

  Net about 10.6 million m3, give or take 0.6 million. The +- is one standard spread, not a limit: on 24 made-up coarse models, compared 48 times
  with a known volume, the error was inside it 38 times and at worst 2.1 times as large. The paper prints 9,280,051 +- 17,864 m3. No simple reading of the files gives that
  figure, and a +- that small does not fit two files that differ by metres on fields nobody dug.
* **From the drone file alone**, below the rim of each outline: south 2,995,391 m3, north 4,690,031 m3.
* **The big photo** (1.26 GB, one-row strips, no small copies): opened in under a second, small copies built once in 58 seconds, then every view
  in under a second.
* **All steps from the heights to the register**: 56 seconds in all, no error message. Year-wise plan 7.5 s, its report 17 s, two surveys 13.5 s.
* **Distances**: a road and a yard were drawn beside the south pit and measured again with plain geometry. Both agree (the road crosses the
  outline, the yard is 35.0 m away).

The design used for the year-wise plan (floor RL 730, benches of 6 m, 5 years, density 2.65, recovery 60 %) was made up to try the step. It says
nothing about this quarry.

## Faults found, all fixed

| Fault | What it did here | Now |
|---|---|---|
| A coarse model with fine cells passed as a close survey | The satellite file looked like a survey with cells of 4.6 cm | Step 5 and step 8 say how fine the detail really is, and when heights are in whole metres; volumes, contours, reports and register carry the warning |
| No result at all with such a file | The pieces of unchanged ground differ by metres, so the comparison was refused | With at least three pieces a ROUGH TOTAL is given, with a +- as wide as the pieces differ. Fewer are refused, unless they agree closely |
| Volume stopped with "Triangulation is invalid" | On an outline with a long, straight, slanting edge | Flat triangles on the edge are left out |
| Large pits with narrow benches were refused | No year-wise plan for 13 ha with 3 m benches in the cover | A finer grid is used when the benches need it |
| Years "shared evenly" were not even | In a wide, deep pit one row of cells is several per cent of a year; over 20 years on a test pit, 8 % short to 4 % over | Part of a row can be taken: 0.8 % short to 2 % over on the same pit |
| Ground that is freed all at once was not said | One year came out 7 % short with no word why: the end of an old wall gives way there, and 125,000 t come free at one step | The plan names the year, both tonnages, and asks for a decision by hand |
| Contours hidden on the surface plan | Filled areas were drawn over them, so the pits looked empty | Contours lie on top |
| Two spellings of one coordinate system were called two systems | A false point to check in every report | Taken as one when they agree within 1 mm |
| Small wording and drawing faults | "3.74615 m" in a legend, "6 blocks of 10 m" for whole pieces, "a inhabited site", labels over one another on the key plan | Put right |

Each has a test, except the labels on the key plan.

## What the trial could not show

* How good the drone heights are: there is nothing measured on the ground to compare with.
* Two close surveys of one mine, one after the other. That is the real use of step 8, and only the beach had it.
* Steps 9 (accuracy check) and 11 (weighbridge check): this set has nothing for them. The haul road, the backfill and the waste dump of step 7
  were not tried here either.

## Worth knowing

* The side the working starts from matters. From the north or the west one year of this pit is 4 to 7 % short; from the south or the east all
  five are within about 1 %.
* A satellite model is good for a rough idea of what is gone since 2000. It cannot settle a quantity.

## Next

1. The glacier set (Zenodo 10074530, about 3.7 GB), which appears to hold a list of ground points: accuracy check.
2. Best of all: two surveys of the own lease, with a surveyor's list of points and a few months of books.
