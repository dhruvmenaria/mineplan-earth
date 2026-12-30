# Trial on a glacier front with ground points: Rutor, Italy (28 December 2026)

Third run on measured ground, after the beach (`TRIAL_BEACH_20261227.md`) and the quarry (`TRIAL_QUARRY_20261227.md`), and the first with points
measured on the ground and with two close drone surveys of steep ground, 9 and 20 July 2021. Steps 5, 8 and 9 were used in the real app window.

**Data.** Elisabetta Corte and others, *Ortophotos and DSMs UAV*, Zenodo, [10.5281/zenodo.10074530](https://doi.org/10.5281/zenodo.10074530),
CC BY 4.0; paper [10.5194/essd-16-3283-2024](https://doi.org/10.5194/essd-16-3283-2024). Used: the surface models of both dates (the larger is
2.9 GB, in degrees) and the list of 32 ground points. The files are not in Git.

**What the set is, and is not.** The list does not say which points were used to make the surface models. So the figures below show how well file
and points fit, not an independent accuracy.

## Result

* **Accuracy check.** Large file: 20 of 21 points agree with an RMSE of 7.3 cm. The other point is 46 m off. Small file of the ice front: 8 of 9
  points agree with an RMSE of 16 cm. The other is 51 m off, in a gap that the software had filled with smooth heights. One more point has a
  digit too many in the list. The app names all three.
* **Ground that was never measured.** 38 % of the large file and 24 % of the small one are far smoother than the rest. Checked against the photo:
  88 to 98 % of the ground in two places without photos is marked so, and 0 to 0.7 % of the ground in the photographed ones.
* **Two surveys.** The volumes agree with a second method that uses no code of the app: 14,535 against 14,534 m3, and 840,782 against 841,355 m3.
* **The 2.9 GB file** opens in about 4 seconds.

## Faults found, all fixed

| Fault | What it did here | Now |
|---|---|---|
| Heights filled in by software passed as measured | A point was 51 m off with no word why; millions of m3 "dug" in a filled gap | Such ground is named in steps 5, 7, 8, 9 and 10 and in the reports, beside the totals |
| A surface model in degrees had to be converted first | The large file could not be used as it came | It is read as it is |
| One wrong point spoiled the headline figure | The RMSE of all points together was metres | The result without the points that do not fit is given beside it; no point is dropped by itself |
| Too small a contour interval was refused only after a long wait | 146 seconds on the large file | It is refused before the whole file is read, with an interval that works (not timed again on the large file) |

Each has a test.

## What the trial could not show

* Independent accuracy, because the use of the points is not stated.
* A mine. Nothing here was dug, so step 7 was not used.
