"""Bounded, optional OSM context. Visual context never changes RF terrain/masks."""
import hashlib
import json
import math
from pathlib import Path
import threading
import time
import urllib.parse
import urllib.error
import urllib.request
from datetime import datetime, timezone

ENDPOINT = 'https://overpass-api.de/api/interpreter'
LIMIT = 12 * 1024 * 1024


class ProviderRefusal(ValueError):
    pass


def _geometry(value):
    out = []
    for p in value or []:
        if not isinstance(p, dict):
            return []
        lat, lon = p.get('lat'), p.get('lon')
        if any(isinstance(v, bool) or not isinstance(v, (float, int)) or not math.isfinite(v) for v in (lat, lon)) or abs(lat)>90 or abs(lon)>180:
            return []
        out.append([lat, lon])
    return out if len(out) >= 2 else []


def _rings(paths):
    paths = [list(p) for p in paths if p]
    result = []
    while paths:
        ring = paths.pop()
        while ring[0] != ring[-1]:
            for i, p in enumerate(paths):
                if ring[-1] == p[0]: ring += p[1:]; paths.pop(i); break
                if ring[-1] == p[-1]: ring += list(reversed(p))[1:]; paths.pop(i); break
                if ring[0] == p[-1]: ring = p[:-1] + ring; paths.pop(i); break
                if ring[0] == p[0]: ring = list(reversed(p))[0:-1] + ring; paths.pop(i); break
            else:
                break
        if len(ring) >= 4 and ring[0] == ring[-1]:
            result.append(ring)
    return result


def normalize(value):
    if isinstance(value, dict) and value.get('error'):
        if 'permanent' in str(value['error']).lower() and 'ban' in str(value['error']).lower():
            raise ProviderRefusal('Map provider permanently declined requests from this connection. Another approved provider or local map extract is required.')
        raise ValueError('Map provider declined this query. No roads downloaded; use a different approved provider or a local map extract.')
    if not isinstance(value, dict) or not isinstance(value.get('elements'), list) or value.get('remark'):
        raise ValueError('Incomplete map response; previous cache retained')
    features, members = [], set()
    elements = value['elements']
    if len(elements)>25000:
        raise ValueError('Map response exceeds feature budget')
    for item in elements:
        if item.get('type') == 'relation':
            members.update(m.get('ref') for m in item.get('members', []) if m.get('type') == 'way')
    vertices = 0
    for item in elements:
        tags = item.get('tags', {})
        kind = 'building' if tags.get('building') not in (None, 'no') else 'road' if tags.get('highway') else 'water' if tags.get('natural')=='water' or tags.get('waterway') else 'green' if tags.get('landuse') in ('forest','grass','meadow') or tags.get('leisure')=='park' or tags.get('natural')=='wood' else None
        if not kind or item.get('type')=='way' and item.get('id') in members:
            continue
        if item.get('type')=='relation':
            outer = _rings([_geometry(m.get('geometry')) for m in item.get('members', []) if m.get('role') in ('outer','')])
            holes = _rings([_geometry(m.get('geometry')) for m in item.get('members', []) if m.get('role')=='inner'])
        else:
            g = _geometry(item.get('geometry'))
            outer, holes = ([g] if g else []), []
        if not outer or kind in ('building','green') and any(p[0]!=p[-1] for p in outer):
            continue
        vertices += sum(len(p) for p in outer+holes)
        if vertices>200000: raise ValueError('Map response exceeds vertex budget')
        features.append(dict(id=str(item.get('type'))+'/'+str(item.get('id')),kind=kind,tags={str(k)[:100]:str(v)[:300] for k,v in tags.items()},paths=outer,holes=holes))
    return features


class MapContext:
    def __init__(self, sessions):
        self.sessions=Path(sessions)
        self.lock=threading.RLock()
        self.jobs={}

    def _set_job(self,path,job):
        with self.lock:
            self.jobs[str(path)]=job
            try:
                path.parent.mkdir(parents=True,exist_ok=True)
                target=path.with_suffix('.job.json')
                temp=path.with_suffix('.job.tmp')
                temp.write_text(json.dumps(job),encoding='utf-8')
                temp.replace(target)
            except OSError:
                pass # keep the in-memory status if disk persistence is unavailable

    def _context(self, radius):
        from soapypower.terrain import observer_position
        if isinstance(radius,bool) or radius not in (500,1000,2000):
            raise ValueError('Map radius must be 500, 1000 or 2000 metres')
        q=observer_position(self.sessions)
        point=[q['lat_deg'],q['lon_deg']]
        key=hashlib.sha256(json.dumps([point,radius]).encode()).hexdigest()[:24]
        return point,self.sessions/'map-context'/(key+'.json')

    def status(self, radius=1000):
        point,path=self._context(radius)
        with self.lock:
            job=dict(self.jobs.get(str(path),{}))
            target=path.with_suffix('.job.json')
            if not job and target.is_file() and target.stat().st_size<16384:
                try:
                    saved=json.loads(target.read_bytes())
                    if isinstance(saved,dict):
                        job=saved if saved.get('state')!='running' else dict(state='interrupted',error='Map download interrupted; no new data saved.')
                except (OSError,ValueError):
                    pass
        result=dict(configured=False,job=job,radius_m=radius)
        if path.is_file() and path.stat().st_size<LIMIT*2:
            try:
                result.update(json.loads(path.read_bytes()),configured=True)
                result['job']=job
                result['stale']=time.time()-path.stat().st_mtime>86400
            except (ValueError,OSError):
                result['cache_error']='Map cache unreadable; reload map context'
        return result

    def start(self, radius=1000):
        point,path=self._context(radius)
        with self.lock:
            if self.status(radius).get('job',{}).get('refused'):
                raise ValueError('Map provider declined this connection; another approved provider or local map data is required.')
            if any(j.get('state')=='running' for j in self.jobs.values()):
                raise RuntimeError('Map context download already running')
            self._set_job(path,dict(state='running'))
        threading.Thread(target=self._fetch,args=(point,radius,path),daemon=True).start()
        return dict(state='running',radius_m=radius)

    def _fetch(self, point, radius, path):
        try:
            location=f'(around:{radius},{point[0]:.7f},{point[1]:.7f})'
            query='[out:json][timeout:25][maxsize:16777216];('+''.join(f'{selector}{location};' for selector in ['way[highway]','way[building]','relation[building][type=multipolygon]','way[natural=water]','way[waterway]','way[landuse~"^(forest|grass|meadow)$"]','way[leisure=park]','way[natural=wood]'])+');out geom;'
            encoded=urllib.parse.urlencode({'data':query})
            headers={'User-Agent':'soapy_power-map/1 (+https://github.com/djayuffe/soapy_power)'}
            request=urllib.request.Request(ENDPOINT,data=encoded.encode(),headers=headers)
            try:
                response=urllib.request.urlopen(request,timeout=35)
            except urllib.error.HTTPError as error:
                if error.code not in (502,503,504):
                    raise
                # Some gateways reject POST. Retry once at the same approved provider,
                # using Overpass's equivalent GET interface. Never log the query URL.
                error.close()
                response=urllib.request.urlopen(urllib.request.Request(ENDPOINT+'?'+encoded,headers=headers),timeout=35)
            with response:
                raw=response.read(LIMIT+1)
            if len(raw)>LIMIT: raise ValueError('Map response exceeds byte budget')
            if raw.lstrip().startswith(b'<'):
                raise ValueError('Map provider returned a service error instead of map data. Existing cache retained.')
            value=json.loads(raw)
            data=dict(schema='geoqfh-map-v1',radius_m=radius,center=point,features=normalize(value),source=dict(provider='OpenStreetMap contributors',license='ODbL-1.0',url='https://www.openstreetmap.org/copyright',endpoint=ENDPOINT,sha256=hashlib.sha256(raw).hexdigest(),fetched_utc=datetime.now(timezone.utc).isoformat(),database_utc=value.get('osm3s',{}).get('timestamp_osm_base')),scope='Visual context only; building heights may be estimated. Not an RF obstruction model.')
            path.parent.mkdir(parents=True,exist_ok=True)
            temp=path.with_suffix('.tmp')
            temp.write_text(json.dumps(data),encoding='utf-8')
            temp.replace(path)
            self._set_job(path,dict(state='complete',features=len(data['features'])))
        except Exception as error:
            # Do not expose query coordinates or remote error bodies in logs/UI.
            self._set_job(path,dict(state='failed',refused=isinstance(error,ProviderRefusal),error=str(error) if isinstance(error,ValueError) else 'Map provider unavailable'+(' (HTTP '+str(error.code)+')' if isinstance(error,urllib.error.HTTPError) else ' ('+type(error).__name__+')')+'; retry later. Existing cache retained.'))
