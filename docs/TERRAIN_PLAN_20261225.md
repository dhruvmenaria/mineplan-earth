# Heights, volumes and mine-plan drafts: what is built and what comes next

Started 25 December 2026 after reviewing an outside tool's documentation (mp_tool stage 0.12; its code has not been
seen). Its best ideas are kept; the points below are where this app does it differently, and why.

## Built (step 5, Heights & volumes)

* `survey/terrain.py` reads a measured DSM/DTM GeoTIFF. Pictures, degrees, feet and unpositioned files are refused.
* Volume of a heap or pit against a level, a plane through the edge, or the edge surface. The other edge base is always
  worked out too. Warnings: outline above the toe or below the rim (both bases agree there and both are wrong), uneven
  edge, no data (never filled), averaged cells.
* Digging to a floor RL with the cover kept apart from the mineral. No density, recovery, cover or swell is assumed.
* Height profile along a line, as CSV. Results are kept in the project and marked out of date when the shape, the
  elevation file or the positioning changes.

## Rules read from the published text

Read on 25 December 2026. RMMCR 2017 as first published (gazette, 1 March 2017); it has been amended since, and the
amendments were not read. MCDR 2017 as updated to 31 January 2026 and MCR 2016 as amended to 30 March 2026 (IBM copies).
A Qualified Person must confirm all of them.

| Rule | What the text says | Consequence |
|---|---|---|
| RMMCR 28(1)(xvi) | 45 m from railway lines, ropeways, public roads, reservoirs, canals, **other public places or buildings and inhabited sites**, without written permission; buildings are measured from the plinth | 7.5 m round structures is not enough where this clause applies |
| RMMCR 28(1)(xvii) | 10 m from the outer edge of a mines approach road or village road, tracks recorded as village roads included | the kind of road must be known |
| MCR 12(1)(d), (e) | major minerals: 50 m from railway lines, reservoirs, canals, other public works or buildings; 10 m from village roads | public roads are not named: read as public works, to be confirmed; mines approach roads are not mentioned |
| RMMCR 29(19), MCDR 13(1) | separate benches in mineral and in overburden | cover and mineral are separate quantities, for minor minerals too |
| RMMCR 29(23) | no dumping inside the ultimate pit limits, except simultaneous backfilling | the ultimate pit comes before the dumps |
| MCDR 14(4) | dump ground proved for absence or presence of mineral before use | backfilling above unexplored ground is a finding |
| MCDR 36 | topsoil removed and stored separately | topsoil is its own quantity |
| MCDR 32(1)(b)(vi) | geological plan contours at most 10 m apart | the contour interval is chosen from 0.5 to 10 m |
| MCDR 31(1) | mine, lease holder, purpose, true north, date of observation, a divided scale at least 25 cm long, 1:500, 1:1000 or 1:2000 | every sheet has a place for each; missing ones print as NOT STATED |
| MCDR 34A(1) | leases with an annual excavation plan of 1 million tonnes or more, or of 50 ha or more: a drone survey of the lease and up to 100 m outside it every year in April or May; elevation model and orthomosaic to be submitted by 1 July | these leases have two surveys to compare every year (step 8) |
| MCDR 34A(3) | every lessee: a drone survey within six months before a mining plan or its modification is submitted, unless the images of 34A(1) were submitted by the 1 July just before | the date of survey on the sheets matters |
| IBM procedure under MCDR 34A(5), version 2, March 2023 | at least 5 ground control points per sq km (4 below 1 sq km), 3 of them permanent on undisturbed ground, control points better than 5 cm, elevation cells of 15 cm, a report with the RMSE | step 9 counts and quotes them; the procedure names NO limit for the height error, so none is assumed |
| MCDR 45 and its monthly return | production, despatches, opening and closing stock at the mine-head in tonnes, before the tenth of the next month; no allowed difference between returns and surveys was found | step 11 compares production or despatches, and the user types the limit |
| MCDR 32(1)(a) | surface plan with every surface feature, and the boundary pillars with latitude and longitude | the surface plan shows accepted features and lists marks with their position as drawn on the photo, and says that undrawn features are missing |

Correction of 26 December 2026: rule 34A was in the text read on 25 December and was missed then; it is added above. It is a rule for major
minerals. Whether the State asks for the same for a minor mineral was not read. No later version of IBM's procedure was found.

A 7.5 m lease barrier was not found in any of these texts by searching for the figure; its source must be named before it
is used as a check.

## Built (step 6, Distance checks)

`survey/setbacks.py` checks a working against drawn features by the clauses above. Unstated kinds, unknown road widths and
buildings marked as points are questions, never passes. Lease containment; a barrier only with a stated source.

## Built (contours and sections, in step 5)

`survey/contours.py` makes the lines and the section, `survey/drawings.py` the DXF, KMZ and true-scale PDF sheets,
`survey/section_view.py` the on-screen view. The distance between the drawn contours and the measured ground is worked
out and reported. A cut is drawn straight down, as it was calculated.

## Built (step 7, Year-wise plan)

`survey/yearplan.py` lays out the pit on a grid: level mineral benches, no face higher than one bench and no berm narrower than
stated (also beside old walls), cover in its own benches ahead of the mineral, topsoil as its own quantity (RMMCR 29(19),
MCDR 13 and 36). Years are nested pits that follow the same rules, each filled up to its target and never past it. A
separate check, written differently, looks at every year-end face. The dump's room is measured on the ground, and a dump
inside the pit limit is reported (RMMCR 29(23)). Checked against pits worked out by hand, on made-up ground only.

RMMCR 34(2)(viii) asks for bench height and slope as in the Metalliferous Mines Regulations 1961. Their text was not found, so no limit
from them is checked; the page only notes a bench that is narrower than it is high.

## Built (years on sections, plan sheets)

Sections take the years from the plan's own grid (`yearplan.section_years`), so their areas agree with the plan. After a restart the
plan is worked out again from the typed values and refused if the figures differ. `survey/plansheet.py` makes the
surface plan (Survey export) and the year-wise sheets (step 7) in the frame of the section sheets. The scale is chosen from the rule's
three on the smallest sheet from A3 to A0; names that do not fit are counted on the sheet. Marks are traced on the photo, not surveyed, so
the surface plan is a draft and not the plan rule 32 asks for.

## Built (haul road, backfilling)

`survey/haulroad.py` walks the road's centre line down the wall of the benched pit at the stated width, gradient and tightest turn,
level across a berm where the next bench starts further in. Both ways round are tried, and entrances a little along the edge
when the stated one gets stuck; the road that leaves the most mineral is kept. The pit is then laid out again round it. No floor below the
road's end is dug. The page says what the road leaves standing, and in which years it is not yet down to the floor (a temporary ramp is
needed then, and is not in the figures). A road that leaves less than 5 % of the pit is refused. Passing places, drains, bunds and
superelevation are not designed. None of the rule texts read gives a road width or gradient, so none is checked.

`survey/backfill.py` puts each year's rejects and cover, without the topsoil, into ground that had its final shape before that year began
(MCDR 37(4), RMMCR 29(23)): a stated distance behind the digging, sloping to every open floor and to the road, level on top, never
above the old ground, no strips narrower than 4 m. What does not fit goes to the dump. Settling, compaction, water and stability are not
worked out, and the page says that the ground below must first be proved free of mineral (MCDR 14(4)).

Checked against a pit filled by hand calculation and on 95 random made-up pits: bench faces beside the road, gradient, clear width, and
fill that is never moved, never in the way of digging or the road, and never more than the year's waste (7 of the 95 were refused, with
the reason). No real site has been tried.

## Built (waste dump in terraces)

MCDR 37(5) asks that dumps be terraced and stabilised; no height, width or slope is given in the texts read, so all are typed.
`survey/wastedump.py` builds the dump on its own grid: the side rises from the ground at every place on the area's edge, terrace levels
are counted from the lowest foot, each next side starts a terrace width further in, and a terrace is only built where its flat top is
as wide as the stated working width. The waste of each year (loose, without topsoil, less what is filled back) is added one terrace
height at a time from the stated side; what does not fit is reported with the top level that would hold it. This replaces the earlier
estimate of the dump room. Ground inside the pit limit is not used (RMMCR 29(23)); area outside the lease is reported. Findings also
name MCDR 14(4), 36(2), 37(1), 37(2) and RMMCR 29(22). A separate check, written differently, looks at slope, terraces and top of every
year end. Checked against frustums worked out by hand and on about 300 random made-up dumps on rough ground. No ramp up the dump, drain,
wall, settling or stability.

## Built (plan report)

`survey/planreport.py` writes one PDF for the lease holder and the Qualified Person: a first page (names, main figures, what must be settled
first, the photo with the outlines, contents), then what was stated, the years, waste and dump, the haul road, the distance checks, the open
points with room for a decision, the rules named, and the drawings at their true scale (surface plan of the lease, year sheets, the sections
made in step 5 that cross the pit or the dump). It works out nothing new: the saved figures are added up again and the report is refused when
they disagree, or when the plan is out of date. The distance checks are run again when the report is made. A drawing that cannot be made is
named with its reason. It is not a form that any rule prescribes.

Faults found while building it, now corrected:

* With the tonnes shared evenly, every year ended a little short and the last year got all of it (25 years: about 12,000 t a year, then
  38,711 t). Each year now gets its part of what is left (last year 16,875 t). A saved plan that this changes must be worked out again; the
  app says so, because it now compares every year and not only the total.
* On the sheets a hole in a shape was filled in, so the top of a dump could be shown as its side.

## Built (step 8, Two surveys)

`survey/compare.py` compares two elevation models of one site; `survey/comparesheet.py` makes the PDF, the map layers and the CSV;
`survey/compare_ui.py` is the page. Both files are read on one grid (the cells of the coarser one), also when they are in two coordinate
systems. The height shift is the middle value of 10 m blocks on ground the user marks as unchanged. A place counts when its difference,
averaged over about 2 m, is more than 1.96 times the scatter on that ground (or a typed limit) and it is at least 10 m2 large; its volume
is the sum of its own differences. The +/- printed is what the volume moves by when the shift is out by the scatter between the blocks. It is
not the accuracy of the survey, which needs independent checkpoints. Files with different or unstated height references are refused without unchanged ground.

Against the year plan, the later survey is set against the pit at the end of a chosen year: not dug yet, dug early, dug where the plan never
digs. The plan has upright faces, so strips narrower than 3 m along them are not counted. Ground the plan has filled back by then is taken as
dug as planned, and that is said.

Checked on made-up ground only: a pit of 2,000 m3 and a heap of 900 m3 come out exactly, within 0.4 % with 4 to 5 cm of noise, and within 2 %
with other cells or another coordinate system; a sideways offset of 1.5 m, a tilt of 20 cm in 100 m and changed "unchanged" ground are found;
a pit dug as planned shows no difference, one a year behind or early shows that year's volume. 1 km x 1 km at 0.2 m cells takes about 4 s.

## Built (step 9, Accuracy check)

`survey/accuracy.py` reads a surveyor's list (CSV, TXT, XLSX) and compares it with the elevation file; `survey/accuracysheet.py` makes the PDF,
the map layers and the CSV; `survey/accuracy_ui.py` is the page. Difference = file less measured. The levels are saved under the fingerprint of
the elevation file; the result is worked out again each time, so another file, limit or left-out point never shows an old one.

After the ASPRS Positional Accuracy Standards, edition 2, version 2 (2024): 30 checkpoints or a statement that there are fewer, points on open
even ground and at least twice as exact as the file, RMSE that includes the points' own error, a mean above a quarter of the limit and single
errors above three times the limit are called out, points left out are reported with the reason. Beyond that standard: with few points the true
RMSE may be higher than the measured one, so the upper end (95 %) is printed beside it and a file is not called good on fewer than 5 points.

Checked on made-up ground only: a wrong height reference (-62 m), a pole length of 2 m, a tilt, a bowl and one bad point of 1.2 m are each found
and called what they are. Of 400 files with ordinary scatter, 6 had a point called bad, 1 a tilt, 1 a bowl, 2 a shift; the upper end covered the
true error in 388.

Not checked by it: the position sideways, ground much deeper or higher than the points, and areas outside them (the report says all three).

## Built (step 10, Quantity register)

`survey/register.py` keeps copies of comparisons made in step 8 and adds them up; `survey/registersheet.py` makes the PDF and the CSV;
`survey/register_ui.py` is the page. A line is never worked out again: it holds the figures, dates and files of the day it was kept.

* Overlapping periods: the set of lines that covers the most days without overlap is added up, of equal cover the one with the shorter periods.
  A line over exactly the days of several others is their check: its net change is compared with their sum, and with the +/- of all of them
  (5 % of what was moved when no +/- is known).
* Months and years: a line inside a month counts as measured there. Survey dates within 3 days of the first of a month count as that day. A line
  over the end of a month or year is divided by days, has no +/- there and is called an estimate. Months without a survey are printed as such.
* The +/- of a sum is the plain sum, because the shifts of surveys that follow one another share a survey.
* Areas are matched by name, also between projects. A changed outline, a missing area, another file for the same date, a DSM, missing unchanged
  ground, volumes outside the lease and small changes that add up are all said.
* Another project's register can be taken in. Its file is opened for reading only; lines of another site (no overlap of the elevation files) are
  refused; for a period that is in both, this project's figures stay and the difference is said.
* The year plan is set beside the years dug also when a newer elevation file stands in step 5, but not when the pit was changed.

The report adds everything up again by line, month and year and is refused when the sums differ. Checked with 60 sets of random periods against
all possible choices, and with 25 random registers for the sums. Like the rest, it has only seen made-up ground.

## Built (step 11, Weighbridge check)

`survey/books.py` sets the tonnes typed from the mine's books beside those that follow from the register; `survey/booksheet.py` makes the PDF and
the CSV; `survey/books_ui.py` is the page.

    tonnes dug       = (dug in the pit - waste) x t/m3 in the ground
    tonnes sent away = tonnes dug - growth of the stockpile x its loose t/m3

* The waste is the growth of the dump divided by the swell factor, or typed by month, or stated to be none. Every value is stated by the user;
  density and swell of the year plan are only offered.
* Compared are the shortest spans of whole months with a survey at both ends. No volume is divided by days. Parts of months, months without typed
  tonnes and periods without one of the areas are named with the reason and left out.
* The +/- holds the height shift only. How much 0.1 t/m3 moves the result is printed, and the t/m3 at which both would agree.
* With three spans or more it says whether the difference is about the same every time (mean above 2 %, scatter below half of it, one sign) or
  cancels out. Forty made-up sets of honest books with 1.5 % scatter raised neither.
* Areas that lie on one another are named. The typed books go along when another project takes the register in.

## Next, in order

1. The trial with real files goes on. Steps 5, 8 and 10 were run on ten public drone surveys of a beach on 27 December 2026; seven faults were
   found and fixed (`TRIAL_BEACH_20261227.md`). Steps 5 to 8 and 10 were run on a public granite quarry the same day, and its faults fixed
   (`TRIAL_QUARRY_20261227.md`). Steps 5, 8 and 9 were run on a glacier front with ground points on 28 December (`TRIAL_GLACIER_20261228.md`).
   Next: two surveys of the own lease with a surveyor's list and a few months of books. Step 11, and the haul road, backfill and dump of
   step 7, have still only seen made-up ground.
2. The link to the separate plan maker (*Folder → plans + KML*, `survey/folderplan.py`) has seen a public quarry with made-up yearly figures.
   Next: the folder of a real lease, with its height map, pillar list and mining scheme.
   Pits and dumps are suggested from the heights (`survey/suggest.py`), as drafts. On that quarry: one pit and seven dumps, which follow the rim and
   the heaps on the photo. On 40 random made-up sites 134 of 136 pits and dumps were found, the outlines agreeing by 98 % (pits) and 95 % (dumps) in the
   middle case; the two others end level with the ground on one side. Nothing was suggested on made-up hills up to 20 m without workings. On a beach and
   a glacier it names woods, dunes and ice walls: it is made for mines. It has not seen a mine in Rajasthan.
   Roads are suggested too (`survey/roads.py`, 30 December): centre line and level width, from the heights only. Its weights were fitted to 22 roads (5.3 km)
   traced by eye on the photo of the same quarry, so this is no independent proof: 78 % (north half) and 85 % (south half) of them came out within 5 m; of the
   suggested length 60 % lay on such a road, 6 to 11 % on a faint track, and a third on neither (edges of yards and fields, banks). With heights every 0.7 m
   and 1 m it did about as well. On made-up roads with a small bund the line is right within 3 m and the width within 0.6 m; a road flush with the ground is not
   found. No road was suggested on made-up ground without one, nor on 98 ha of the beach and 115 ha of the glacier. Next: a second site with roads.
   Buildings are still drawn by hand.
   Google Earth files made straight from old drawings often lack the 7.5 m barrier; `survey/barrier.py` works it out from the lease line in the file.
   Tried on 133 files of nine sets on 30 December: 73 got it, 7.50 m inside everywhere. Where the same drawing has one on another plate the two
   agree within 1 m, but for one drawing: there the coordinates of one pillar lie 5 m off the drawn lease line, which the barrier check brought to
   light. The rule behind the 7.5 m is still to be named.
3. GeoPackage exchange with the outside tool, once its layer definitions can be read from its code.

Needs real data before it is trusted: a DSM/DTM of one lease with its height reference, and a volume measured some
other way to compare with. So far it has been checked against made-up terrain of known volume and three public surveys. The comparison
needs two surveys of one site, and the accuracy check a surveyor's list of points on it.
