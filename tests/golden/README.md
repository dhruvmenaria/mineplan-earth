# Golden set (guide 8.5)

Add one folder per IBM-approved mine:

    tests/golden/<mine>/input.dxf      the DXF that was submitted
    tests/golden/<mine>/approved.kmz   the KMZ IBM accepted
    tests/golden/<mine>/score.json     optional: {"score_pct": 95.0}  (floor; default 90)

`pytest tests/test_ibm_engine.py -k golden` converts each input and matches every approved
placemark to an output placemark (same folder name + Hausdorff <= 0.5 m). A rule change must keep
or raise every score. Keep client drawings out of public repositories.
