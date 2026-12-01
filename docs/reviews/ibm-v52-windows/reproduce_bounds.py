import sys,json,tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
r=Path(sys.argv[1]).resolve() if len(sys.argv)>1 else Path(tempfile.mkdtemp(prefix='mineplan-bounds-'))
r.mkdir(parents=True,exist_ok=True)
import ezdxf
from ezdxf import bbox
from ibm_engine import large as L
from shapely.geometry import box as shpbox
p=r/'edge_geometry';p.mkdir(exist_ok=True)
d=ezdxf.new('R2013');m=d.modelspace()
m.add_ellipse((100,200,0),major_axis=(0,0,10),ratio=.5,dxfattribs={'extrusion':(1,0,0)})
m.add_ellipse((0,0,0),major_axis=(3,0,10),ratio=.8,dxfattribs={'extrusion':(0,1,0)})
b=d.blocks.new('TALL');b.add_line((0,0,0),(0,0,100))
m.add_blockref('TALL',(1000,1000,0),dxfattribs={'extrusion':(1,0,0),'zscale':3})
d.saveas(p/'tilted.dxf');ix=L.build_index(p/'tilted.dxf',tempfile.mkdtemp(dir=p),log=lambda s:None)
rows=[]
for e in m:
 q=ix.db.execute('SELECT x0,y0,x1,y1,parsed,why FROM ents WHERE handle=?',(e.dxf.handle,)).fetchone();bb=bbox.extents([e],fast=False)
 true=(bb.extmin.x,bb.extmin.y,bb.extmax.x,bb.extmax.y)
 contains=q[0] is None or (q[0]<=true[0]+1e-7 and q[1]<=true[1]+1e-7 and q[2]>=true[2]-1e-7 and q[3]>=true[3]-1e-7)
 rows.append({'handle':e.dxf.handle,'type':e.dxftype(),'indexed':q,'ezdxf':true,'contains':contains})
n,_=L.batch_subset(ix,{'probe':{'box':shpbox(250,999,301,1001)}},['probe'],p/'tilted_batch_subset.dxf')
rows.append({'case':'batch frame intersects the 3D INSERT geometry but not its indexed point','subset_entities':n,'expected_INSERT_handle':'35','expected_at_least':1})
ix.close()
# Exercise the documented oversized generic-record policy inside a block using a reduced cap.
L.BUFFER_CAP=1024
d=ezdxf.new('R2013');b=d.blocks.new('UNKNOWN');b.add_leader([(100+i,100+i%7,0) for i in range(1000)])
e=d.modelspace().add_blockref('UNKNOWN',(0,0));d.saveas(p/'unmeasured_block.dxf')
u=Path(tempfile.mkdtemp(dir=p));ix=L.build_index(p/'unmeasured_block.dxf',u,log=lambda s:None)
q=ix.db.execute('SELECT x0,y0,x1,y1,parsed,why FROM ents WHERE handle=?',(e.dxf.handle,)).fetchone();bb=bbox.extents([e],fast=False)
true=(bb.extmin.x,bb.extmin.y,bb.extmax.x,bb.extmax.y)
rows.append({'case':'oversized child in block, reduced 1024-byte cap','handle':e.dxf.handle,'type':'INSERT','indexed':q,'ezdxf':true,'contains':q[0] is None or (q[0]<=true[0] and q[1]<=true[1] and q[2]>=true[2] and q[3]>=true[3])})
n,_=L.batch_subset(ix,{'probe':{'box':shpbox(100,100,1099,106)}},['probe'],p/'unknown_batch_subset.dxf')
rows.append({'case':'batch frame intersects oversized block-child geometry','subset_entities':n,'expected_at_least':1})
ix.close();(p/'result.json').write_text(json.dumps(rows,indent=2));print(json.dumps(rows,indent=2))
