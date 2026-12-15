"""Drone survey imagery (orthomosaics): the second MinePlan Earth workflow, milestone M1.

Survey image -> reviewed geographic layer -> KML/KMZ, beside (not through) the CAD converter.

survey.raster    read-only inspection of an image: size, bands, CRS, transform, masks, overviews, identity
survey.geo       positioning: pixel <-> source CRS <-> WGS84, patch (crop/resize) transforms, measurements
survey.pyramid   reduced-resolution display overviews for images that have none (never the native pixels)
survey.tiles     viewport tile math and the background tile worker (owns its dataset handles; no Tk)
survey.store     the survey project: source reference, positioning and the reviewed feature layer (SQLite)
survey.export    KML/KMZ (and GeoPackage) of accepted features, read back after writing
survey.ui        the Tk pages of the workflow inside the guided shell

Nothing here calls an AI model, downloads weights or uploads imagery. RGB pixels give no heights, legal boundaries or
designs; pixel spacing is not survey accuracy. Rasterio is an optional dependency (requirements-survey.txt): without
it the CAD workflow is unaffected and the survey pages say how to install it.
"""
from __future__ import annotations

SURVEY_VERSION = "m1.0"


def available():
    """(True, version text) when rasterio can be imported, else (False, how to install it)."""
    try:
        import rasterio
    except Exception as exc:                     # ImportError, or a broken GDAL DLL on Windows
        return False, (f"Survey imagery needs the optional raster package (rasterio): {type(exc).__name__}: {exc}. "
                       "Install it with:  .venv\\Scripts\\python.exe -m pip install -r requirements-survey.txt")
    return True, f"rasterio {rasterio.__version__}, GDAL {rasterio.__gdal_version__}"
