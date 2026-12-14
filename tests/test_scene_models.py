import json
from pathlib import Path
import subprocess

ROOT=Path(__file__).resolve().parents[1]


def test_true_scale_geometry_clipping_and_fresnel(tmp_path):
    script=tmp_path/'scene.cjs'
    script.write_text('require('+json.dumps(str(ROOT/'soapypower/web/geoqfh/scene-model.js'))+');'+r'''
const assert=require('assert'),M=SceneModel,near=(a,b,t=1e-5)=>assert(Math.abs(a-b)<t,`${a} != ${b}`);
for(const lat of [0,63,89,-90])for(const height of [-50,20,1000000]){const f=M.frame(lat*M.D,10*M.D,height),g=M.fromECEF(f.origin);near(g.height,height);near(g.lat,lat*M.D,1e-12);const v=[123,-456,789];M.toENU(M.toECEF(v,f),f).forEach((x,i)=>near(x,v[i]));for(const nonlinear of [false,true])M.displayPoint(f.origin,f,nonlinear).forEach(x=>near(x,0,1e-12));}
const f=M.frame(63*M.D,10*M.D,100);near(M.shellDistance(f.origin,f.up,1000),900,1e-5);assert.equal(M.shellDistance(f.origin,f.up,50),null);assert.equal(M.shellDistance(f.origin,f.up,1000,100),null);
near(M.fresnel(1,1000,2000),Math.sqrt(500));assert.equal(M.fresnel(1,2001,2000),null);
const mesh=M.fresnelMesh(0,Math.PI/2,2000,1,10000);assert(mesh.flat(2).every(Number.isFinite));mesh.at(-1).forEach(p=>near(p[2],2000));
const clip=M.clipNear([[-1,0,-2],[1,0,2],[0,1,2]]);assert(clip.length>=3&&clip.every(p=>p[2]>=1));
const camera=M.camera(0,0,800,400,90*M.D),point=M.project(M.cameraPoint([0,1,0],camera),camera);near(point[0],400);near(point[1],200);
const q=M.rayClearance(100,0,45*M.D,1000,1);near(q.along_m,Math.sqrt(5000));near(q.clearance_m,Math.sqrt(5000));near(q.fresnel_radius_m,M.fresnel(1,q.along_m,1000));
assert(M.blocked(M.frame(0,0,20).origin,[-M.A,0,0]));assert(!M.blocked(M.frame(0,0,20).origin,[M.A+100000,0,0]));
''', encoding='utf-8')
    subprocess.run(['node',str(script)],check=True,capture_output=True,text=True)


def test_star_catalog_has_source_astrometry_and_no_synthetic_coordinates():
    catalog=json.loads((ROOT/'soapypower/web/geoqfh/bright-stars.json').read_text(encoding='utf-8'))
    assert catalog['epoch_jyear']==1991.25 and catalog['frame']=='ICRS'
    assert len(catalog['stars'])>200 and len(catalog['source_sha256'])==64
    sirius=next(s for s in catalog['stars'] if s['id']=='HIP 32349')
    assert 101<sirius['ra_deg']<102 and -17<sirius['dec_deg']< -16
    assert sirius['pm_ra_cosdec_mas_yr']< -500 and sirius['mag']< -1


def test_astronomy_ephemeris_uses_absolute_utc_and_observer(tmp_path):
    script=tmp_path/'sky.cjs'
    vendor=ROOT/'soapypower/web/geoqfh/vendor/astronomy-2.1.19.min.js'
    script.write_text("const fs=require('fs'),vm=require('vm'),assert=require('assert');const c={Date};vm.createContext(c);vm.runInContext(fs.readFileSync("+json.dumps(str(vendor))+",'utf8'),c);const A=c.Astronomy,t=new Date('2026-12-14T00:00:00Z'),o=new A.Observer(63,10,20);for(const body of ['Sun','Moon','Mercury','Venus','Mars','Jupiter','Saturn']){const e=A.Equator(body,t,o,true,true),h=A.Horizon(t,o,e.ra,e.dec);assert(Number.isFinite(h.azimuth)&&Number.isFinite(h.altitude));const i=A.Illumination(body,t);assert(Number.isFinite(i.mag));}const moon=A.Equator('Moon',t,o,true,true);assert(moon.dist>.002&&moon.dist<.003);", encoding='utf-8')
    subprocess.run(['node',str(script)],check=True,capture_output=True,text=True)


def test_map_building_height_units_and_explicit_assumptions(tmp_path):
    script=tmp_path/'map.cjs'
    script.write_text('require('+json.dumps(str(ROOT/'soapypower/web/geoqfh/scene-model.js'))+');require('+json.dumps(str(ROOT/'soapypower/web/geoqfh/scene-map.js'))+');'+r'''
const assert=require('assert'),M=SceneMap;
assert.equal(M.metres('30 ft'),9.144);assert.equal(M.metres("10'"),3.048);
assert.equal(M.metres('9 m'),9);assert.equal(M.metres('-5'),null);assert.equal(M.metres('9;12'),null);
assert.equal(M.height({height:'12', 'building:levels':'8'}).metres,12);
assert.equal(M.height({'building:levels':'4'},6,3).metres,12);
assert.equal(M.height({},8).metres,8);assert.equal(M.height({'height':'NaN'},8).basis,'assumed display height');
assert.equal(M.height({height:'10',min_height:'2'}).minimum,2);
''', encoding='utf-8')
    subprocess.run(['node',str(script)],check=True,capture_output=True,text=True)


def test_sea_landmask_dateline_holes_and_water_geometry(tmp_path):
    script=tmp_path/'sea.cjs'
    script.write_text('require('+json.dumps(str(ROOT/'soapypower/web/geoqfh/scene-model.js'))+');require('+json.dumps(str(ROOT/'soapypower/web/geoqfh/scene-sea.js'))+');'+r'''
const assert=require('assert'),S=SceneSea;
const square=[[-2,-2],[2,-2],[2,2],[-2,2],[-2,-2]],hole=[[-1,-1],[1,-1],[1,1],[-1,1],[-1,-1]];
const m=S.landMask([[square,hole]]);assert(m.isLand(1.5,0));assert(!m.isLand(0,0));assert(!m.isLand(4,0));
const date=S.landMask([[[[179,-2],[-179,-2],[-179,2],[179,2],[179,-2]]]]);assert(date.isLand(179.5,0));assert(date.isLand(-179.5,0));assert(!date.isLand(0,0));
const indexed=S.landMask([[square,hole]],0,3);for(const p of [[0,0],[1.5,0],[4,0],[0,1.5]])assert.equal(indexed.isLand(...p),m.isLand(...p));
const vertices=[[0,0,0],[10,0,0],[0,10,0]],split=S.split(vertices,[true,false,false],(x,y)=>-10-(x*x+y*y)/100);
assert.equal(split.water.length,3);assert.equal(split.land.length,4);assert.equal(split.shoreline.length,2);for(const p of split.water)assert.equal(p[2],-10-(p[0]*p[0]+p[1]*p[1])/100);
assert.equal(S.split(vertices,[false,false,false],()=>0).water.length,0);
global.document={getElementById:id=>({checked:true,value:id==='povSeaStyle'?'rippled':'0'})};
for(const time of [0,1e12])for(const sun of [{az:0,el:0},{az:1,el:1},{az:1,el:-1}]){const color=S.surfaceColor([100,200,-30],time,sun,[0,1,.1]);assert(/^rgb\(\d+,\d+,\d+\)$/.test(color));assert(color.match(/\d+/g).every(x=>+x>=0&&+x<=255));}
''', encoding='utf-8')
    subprocess.run(['node',str(script)],check=True,capture_output=True,text=True)


def test_bundled_sea_source_hash_and_real_geography(tmp_path):
    import hashlib
    asset=ROOT/'soapypower/web/geoqfh/vendor/world-atlas-2.0.2.js'
    assert hashlib.sha256(asset.read_bytes()).hexdigest()=='19ac99c004de6aa9ff09ef971dfbd06c2250a3302be5d37424427e99fe416819'
    script=tmp_path/'world-sea.cjs'
    script.write_text("const fs=require('fs'),vm=require('vm'),assert=require('assert');require("+json.dumps(str(ROOT/'soapypower/web/geoqfh/scene-model.js'))+");require("+json.dumps(str(ROOT/'soapypower/web/geoqfh/scene-sea.js'))+");const topo=require("+json.dumps(str(ROOT/'soapypower/web/geoqfh/vendor/topojson-client-3.1.0.min.js'))+");const c={};vm.createContext(c);vm.runInContext(fs.readFileSync("+json.dumps(str(asset))+",'utf8')+';this.world=WORLD50;',c);const geo=topo.feature(c.world,c.world.objects.land),polygons=[];for(const f of geo.features||[geo]){const g=f.geometry;if(g.type==='Polygon')polygons.push(g.coordinates);else polygons.push(...g.coordinates);}const m=SceneSea.landMask(polygons);assert(m.isLand(10.75,59.9),'Oslo must be land');assert(!m.isLand(-140,0),'Pacific must be water');assert(m.isLand(-156.4,20.7),'Maui must be land');assert(!m.isLand(0,89),'Arctic ocean must be water');assert(m.isLand(0,-89),'Antarctica must be land');global.WORLD50=c.world;global.topojson=topo;global.document={getElementById:id=>({checked:true,value:id==='povTerrainRadius'?'50000':'0'})};let location={lat:0,lon:-140*Math.PI/180,height:20};global.observer=()=>location;global.S={obs:{datum:5},mask:{refraction:1}};assert(SceneSea.isWater(0,0,0));assert(SceneSea.isWater(0,0,null));assert(!SceneSea.isWater(0,0,10),'positive raster relief must stay dry');assert.equal(SceneSea.seaHeight(0,0),-15);assert(SceneSea.seaHeight(1000,0)<-15);location={lat:59.9*Math.PI/180,lon:10.75*Math.PI/180,height:20};assert(!SceneSea.isWater(0,0,-10),'negative inland land must not become sea');", encoding='utf-8')
    subprocess.run(['node',str(script)],check=True,capture_output=True,text=True)


def test_water_camera_culling_and_target_avoids_nearer_obstruction(tmp_path):
    script=tmp_path/'sea-target.cjs'
    script.write_text('require('+json.dumps(str(ROOT/'soapypower/web/geoqfh/scene-model.js'))+');require('+json.dumps(str(ROOT/'soapypower/web/geoqfh/scene-sea.js'))+');'+r'''
const assert=require('assert'),M=SceneModel,S=SceneSea,c=M.camera(0,0,800,400,Math.PI/2);
assert(S.inFrame([[-1,0,10],[1,0,10],[0,1,10]],c));
assert(!S.inFrame([[100,0,10],[110,0,10],[100,1,10]],c));
const horizon={el:Array(360).fill(0),dist:Array(360).fill(1000)};horizon.el[0]=10;horizon.dist[0]=50;
const points=[[0,100,-3],[200,0,-3],[0,10,-3]];
const target=S.waterTarget(points,[true,true,true],horizon);assert(Math.abs(target.az-Math.PI/2)<1e-12);assert.equal(target.blocked,false);
assert.equal(S.waterTarget(points,[false,false,false]),null);
''', encoding='utf-8')
    subprocess.run(['node',str(script)],check=True,capture_output=True,text=True)


def test_ocean_refinement_requires_sea_level_connection(tmp_path):
    script=tmp_path/'ocean-refine.cjs'
    script.write_text('require('+json.dumps(str(ROOT/'soapypower/web/geoqfh/scene-model.js'))+');require('+json.dumps(str(ROOT/'soapypower/web/geoqfh/scene-sea.js'))+');'+r'''
const assert=require('assert');
// Three polar rows, four bearings: inland zero and negative cells behind a high row stay dry.
const known=[false,false,false,false,false,false,false,false,true,true,true,true];
const heights=[0,-10,null,0,20,20,20,0,0,0,0,0];
const wet=SceneSea.refineOcean(known,heights,4,2);
assert(wet[7]);assert(wet[3]);assert(wet[0]); // connected via the azimuth wrap
assert(!wet[1]);assert(!wet[2]);assert(!wet[4]);
assert.deepEqual(SceneSea.refineOcean(Array(12).fill(false),heights,4,2),Array(12).fill(false));
const raised=SceneSea.refineOcean(known,heights.map(h=>h===null?null:h+2),4,2,.5,2);assert(raised[7]&&raised[3]&&!raised[1]); // follows the sea-level scenario
''', encoding='utf-8')
    subprocess.run(['node',str(script)],check=True,capture_output=True,text=True)
