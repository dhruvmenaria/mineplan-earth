"""Release-blocking controls: independently drawn regions can enclose a genuine narrow hole."""
import dataclasses
from types import SimpleNamespace

import pytest
from shapely.geometry import Polygon
from shapely.ops import unary_union

from ibm_engine.kml import KMLWriter
from ibm_engine.params import DEFAULT
from ibm_engine.util import hatch_polygon


def rect(x0, y0, x1, y1):
    return [(x0,y0),(x1,y0),(x1,y1),(x0,y1),(x0,y0)]


def test_valid_external_paths_keep_a_genuine_narrow_courtyard():
    rings=[rect(0,0,5,10),rect(5.0005,0,10,10),
           rect(5,0,5.0005,2),rect(5,8,5.0005,10)]
    assert all(Polygon(r).is_valid for r in rings)
    expected=unary_union([Polygon(r) for r in rings])
    assert len(expected.interiors)==1 and expected.area==pytest.approx(99.997)
    result=hatch_polygon(rings)
    assert len(result.interiors)==1, "assembly filled an explicit source gap without shared-curve evidence"
    assert result.symmetric_difference(expected).area<1e-12


def test_a_genuine_thin_triangle_hole_survives_assembly_and_writing():
    rings=[rect(0,0,5,10),rect(5.0005,0,10,10),
           [(5,0),(5.0005,0),(5.0005,5),(5,2),(5,0)],
           [(5,8),(5.0005,5),(5.0005,10),(5,10),(5,8)]]
    assert all(Polygon(r).is_valid for r in rings)
    expected=unary_union([Polygon(r) for r in rings])
    assert len(expected.interiors)==1
    params=dataclasses.replace(DEFAULT,output_decimals=12)
    drawing=SimpleNamespace(params=params,unit_to_m=1,unit_to_m_inv=1,
                            to_lonlat=lambda pk,pts:list(pts),decide=lambda *a,**k:None)

    def written_holes(poly):
        writer=KMLWriter(drawing,params)
        xml,_=writer.geom_xml({'name':'courtyard','plate':'p','handles':['ABC'],
                              'geom':('Polygon',list(poly.exterior.coords),[list(r.coords) for r in poly.interiors]),
                              'style':('poly',(0,255,0))})
        return xml.count('<innerBoundaryIs>')

    assert written_holes(expected)==1, "control must be representable with the existing vertex-merge tolerance"
    assert written_holes(hatch_polygon(rings))==1, "assembly removed a source hole the writer can preserve"
