"""Shared receive-antenna scenarios; standard library only, no receiver changes.

Gain grids contain installed ENU realised RHCP/LHCP power gain (linear, dBi
reference). Imported grids already include efficiency and mismatch. They are
never applied to measured PSD levels or receiver gain calibration.
"""
import bisect
import copy
import functools
import hashlib
import json
import math

VERSION = 1
POLARIZATIONS = ('unknown', 'RHCP', 'LHCP', 'linear')


def default():
    return dict(version=1, name='QFH scenario', mode='analytic', source='User-defined scenario, not a measured antenna',
                frequency_min_hz=130e6, frequency_max_hz=150e6, reference_frequency_hz=137.5e6,
                hand='RHCP', axial_ratio_db=1, tx_polarization='unknown', linear_angle_deg=0,
                scenario=dict(kappa=0, beta=2, heading=0, tilt=0, hole=0, width=15, eta=85),
                cable_loss_db=0, receiver_nf_db=3, antenna_temp_k=200, physical_temp_k=290, bandwidth_hz=12500)


def number(value, name, low, high):
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError('Invalid antenna ' + name)
    return float(value)


def validate(profile):
    if not isinstance(profile, dict):
        raise ValueError('Antenna profile must be an object')
    allowed = set(default()) | {'pattern', 'geometry', 'notes'}
    if set(profile)-allowed or (type(profile.get('version')) is not int or profile.get('version') != 1):
        raise ValueError('Unsupported antenna profile fields or version')
    p = copy.deepcopy(profile)
    for key in ('name', 'source'):
        if not isinstance(p.get(key), str) or not 1 <= len(p[key]) <= 512 or any(ord(c) < 32 for c in p[key]):
            raise ValueError('Invalid antenna ' + key)
    if p.get('mode') not in ('analytic', 'imported') or p.get('hand') not in ('RHCP', 'LHCP') or p.get('tx_polarization') not in POLARIZATIONS:
        raise ValueError('Invalid antenna mode or polarization')
    for key, low, high in [('frequency_min_hz', 1, 1e12), ('frequency_max_hz', 1, 1e12), ('reference_frequency_hz', 1, 1e12),
                            ('axial_ratio_db', 0, 60), ('linear_angle_deg', -360, 360), ('cable_loss_db', 0, 60),
                            ('receiver_nf_db', 0, 60), ('antenna_temp_k', 0, 1e6), ('physical_temp_k', 1, 1000), ('bandwidth_hz', 1, 1e9)]:
        p[key] = number(p.get(key), key, low, high)
    if not p['frequency_min_hz'] <= p['reference_frequency_hz'] <= p['frequency_max_hz']:
        raise ValueError('Antenna reference frequency must be within its declared range')
    a = p.get('scenario')
    limits = dict(kappa=(0,4), beta=(0,5), heading=(0,360), tilt=(-90,90), hole=(0,60), width=(1,90), eta=(1,100))
    if not isinstance(a, dict) or set(a) != set(limits):
        raise ValueError('Invalid analytic antenna parameters')
    for key, bounds in limits.items():
        a[key] = number(a[key], key, *bounds)
    if p['mode'] == 'imported':
        pattern = p.get('pattern')
        if not isinstance(pattern, dict) or pattern.get('kind') not in ('measured', 'solver', 'prescribed-current') or not isinstance(pattern.get('source'), str) or not 1 <= len(pattern['source']) <= 512:
            raise ValueError('Pattern needs source and kind: measured, solver or prescribed-current')
        bands = pattern.get('bands')
        if not isinstance(bands, list) or not 1 <= len(bands) <= 16:
            raise ValueError('Pattern needs 1–16 frequency grids')
        cells, frequencies = 0, []
        for b in bands:
            if not isinstance(b, dict):
                raise ValueError('Invalid pattern band')
            frequencies.append(number(b.get('mhz'), 'pattern MHz', 1e-6, 1e6))
            na, ne = b.get('na'), b.get('ne')
            if type(na) is not int or type(ne) is not int or not 4 <= na <= 720 or not 3 <= ne <= 361:
                raise ValueError('Invalid pattern grid dimensions')
            cells += na*ne
            if cells > 32768:
                raise ValueError('Pattern exceeds 32768 total grid cells')
            for key in ('rhcp', 'lhcp'):
                if not isinstance(b.get(key), list) or len(b[key]) != na*ne:
                    raise ValueError('Pattern gains must match grid dimensions')
                for v in b[key]:
                    number(v, 'linear realised gain', 0, 1e6)
        if frequencies != sorted(set(frequencies)):
            raise ValueError('Pattern frequency anchors must be unique and ascending')
        if p['frequency_min_hz'] < frequencies[0]*1e6 or p['frequency_max_hz'] > frequencies[-1]*1e6:
            raise ValueError('Declared coverage exceeds imported frequency anchors; extrapolation is disabled')
    if 'notes' in p and (not isinstance(p['notes'],str) or len(p['notes'])>4096):
        raise ValueError('Antenna notes must be text up to 4096 characters')
    if 'geometry' in p:
        g=p['geometry']
        if not isinstance(g,dict) or not isinstance(g.get('paths_enu_m'),list) or len(g['paths_enu_m'])!=2:
            raise ValueError('QFH geometry must contain two declared loop paths')
        for path in g['paths_enu_m']:
            if not isinstance(path,list) or not 8<=len(path)<=1024:
                raise ValueError('Invalid QFH geometry point count')
            for point in path:
                if not isinstance(point,list) or len(point)!=3:
                    raise ValueError('QFH points require ENU metres')
                for v in point:
                    number(v,'QFH coordinate',-100,100)
            if max(abs(a-b) for a,b in zip(path[0],path[-1]))>1e-8:
                raise ValueError('QFH loop paths must be closed')
    # Also bounds unknown geometry/notes payloads and rejects NaN/private runtime objects.
    if len(json.dumps(p, allow_nan=False)) > 3*1024*1024:
        raise ValueError('Antenna profile exceeds 3 MiB')
    return p


def digest(profile):
    # Browser JSON serializers write 1.0 as 1. Equivalent numeric profiles must
    # retain their identity across a load/export/publish round trip.
    def canonical(value):
        if isinstance(value, dict):
            return {k: canonical(v) for k, v in value.items()}
        if isinstance(value, list):
            return [canonical(v) for v in value]
        if isinstance(value, float) and value.is_integer():
            return int(value)
        return value
    return hashlib.sha256(json.dumps(canonical(validate(profile)), sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def from_qth(qth):
    value = qth.get('antenna')
    return validate(value) if value is not None else None


def direction(az, el):
    a, e = math.radians(az), math.radians(el)
    return math.sin(a)*math.cos(e), math.cos(a)*math.cos(e), math.sin(e)


def raw(u, a):
    axis = direction(a['heading'], 90-a['tilt'])
    north = direction(a['heading'], -a['tilt'])
    q = max(-1, min(1, sum(x*y for x,y in zip(u,axis))))
    value = math.exp(a['kappa']*sum(x*y for x,y in zip(u,north))+a['beta']*q)
    return value*(1-(1-10**(-a['hole']/10))*math.exp(-(math.acos(q)/math.radians(a['width']))**2))


@functools.lru_cache(maxsize=64)
def normalization(kappa, beta, hole, width):
    a = dict(kappa=kappa,beta=beta,hole=hole,width=width,heading=0,tilt=0)
    return sum(raw(direction(i*4, math.degrees(math.asin(-1+2*(j+.5)/90))),a) for j in range(90) for i in range(90))/8100


def grid_sample(b, az, el, key):
    u = az%360*b['na']/360
    v = (el+90)*(b['ne']-1)/180
    i, j = int(u), min(b['ne']-2, int(v))
    s, t = u-i, v-j
    data, na = b[key], b['na']
    k = (i+1)%na
    return (1-t)*((1-s)*data[j*na+i]+s*data[j*na+k])+t*((1-s)*data[(j+1)*na+i]+s*data[(j+1)*na+k])


def pattern_sample(pattern, az, el, hz):
    bands = pattern['bands']
    frequencies = [b['mhz']*1e6 for b in bands]
    if not frequencies[0] <= hz <= frequencies[-1]:
        return None
    i = bisect.bisect_left(frequencies, hz)
    if i < len(bands) and hz == frequencies[i]:
        return {k:grid_sample(bands[i],az,el,k) for k in ('rhcp','lhcp')}
    a, b = bands[i-1], bands[i]
    part = (hz-frequencies[i-1])/(frequencies[i]-frequencies[i-1])
    return {k:(1-part)*grid_sample(a,az,el,k)+part*grid_sample(b,az,el,k) for k in ('rhcp','lhcp')}


def db(value):
    return 10*math.log10(value) if value > 0 else None


class Model:
    def __init__(self, profile):
        self.profile = validate(profile)
        self.sha256 = digest(self.profile)
        a = self.profile['scenario']
        self.norm = (a['eta']/100)/normalization(a['kappa'],a['beta'],a['hole'],a['width']) if self.profile['mode']=='analytic' else None

    def response(self, az_deg, el_deg, frequency_hz, polarization=None):
        p = self.profile
        number(az_deg,'azimuth',-1e9,1e9);number(el_deg,'elevation',-90,90);number(frequency_hz,'frequency',1,1e12)
        tx = polarization or p['tx_polarization']
        if tx not in POLARIZATIONS:
            raise ValueError('Unsupported incoming polarization')
        result = dict(available=False, profile_sha256=self.sha256, frequency_hz=frequency_hz,
                      incoming_polarization=tx, scope='Model estimate; never an RF calibration or satellite identification',
                      gain_dbi=None, polarization_loss_db=None, effective_gain_dbi=None, net_gain_dbi=None)
        if not p['frequency_min_hz'] <= frequency_hz <= p['frequency_max_hz']:
            return dict(result, reason='outside declared antenna model coverage')
        if p['mode']=='analytic':
            total = self.norm*raw(direction(az_deg,el_deg),p['scenario'])
            r = 10**(p['axial_ratio_db']/10);a = math.sqrt(r)
            factors = {hand:(a+(1 if hand==p['hand'] else -1))**2/(2*(r+1)) for hand in ('RHCP','LHCP')}
            angle = math.radians(p['linear_angle_deg'])
            factor = .5 if tx=='unknown' else (r*math.cos(angle)**2+math.sin(angle)**2)/(r+1) if tx=='linear' else factors[tx]
            gains = dict(rhcp=total*factors['RHCP'],lhcp=total*factors['LHCP'])
            effective = total*factor
        else:
            gains = pattern_sample(p['pattern'],az_deg,el_deg,frequency_hz)
            if gains is None:
                return dict(result,reason='outside imported pattern frequency anchors')
            total = gains['rhcp']+gains['lhcp']
            if tx=='linear':
                lo=(math.sqrt(gains['rhcp'])-math.sqrt(gains['lhcp']))**2/2
                hi=(math.sqrt(gains['rhcp'])+math.sqrt(gains['lhcp']))**2/2
                return dict(result,reason='linear response requires complex polarization phase absent from power grids',
                            linear_gain_bounds_dbi=[db(lo),db(hi)], rhcp_gain_dbi=db(gains['rhcp']),lhcp_gain_dbi=db(gains['lhcp']))
            effective = total/2 if tx=='unknown' else gains[tx.lower()]
        gain, eff = db(total), db(effective)
        loss = -db(effective/total) if total>0 and effective>0 else None
        cable = 10**(p['cable_loss_db']/10)
        tsys = p['antenna_temp_k']+(cable-1)*p['physical_temp_k']+cable*290*(10**(p['receiver_nf_db']/10)-1)
        noise = db(1.380649e-23*tsys*p['bandwidth_hz'])
        return dict(result, available=effective>0, reason='scenario estimate' if effective>0 else 'model polarization/directional null',
                    gain_dbi=gain, polarization_loss_db=loss, effective_gain_dbi=eff,
                    net_gain_dbi=eff-p['cable_loss_db'] if eff is not None else None,
                    rhcp_gain_dbi=db(gains['rhcp']), lhcp_gain_dbi=db(gains['lhcp']),
                    system_temp_antenna_referred_k=tsys, noise_antenna_referred_dbm=noise+30 if noise is not None else None,
                    gt_db_k=eff-db(tsys) if eff is not None and tsys>0 else None,
                    polarization_assumption='Unpolarized ensemble mean (−3.0103 dB); actual TX polarization unknown' if tx=='unknown' else 'Explicit user-selected scenario')

    def track(self, az, el, frequency_hz):
        if len(az)!=len(el):
            raise ValueError('Antenna directions must be aligned')
        return [self.response(float(a),float(e),frequency_hz) for a,e in zip(az,el)]


def status(sessions):
    from pathlib import Path
    path = Path(sessions)/'qth.json'
    qth = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
    profile = from_qth(qth)
    return dict(configured=profile is not None, profile=profile, sha256=digest(profile) if profile else None,
                scope='User-defined receive model. Actual connected antenna is not detected.')


def save(sessions, profile):
    from soapypower.horizon import update_qth
    if profile is None:
        def remove(previous):
            previous.pop('antenna',None)
            return previous
        update_qth(sessions,remove)
    else:
        p = validate(profile)
        update_qth(sessions,lambda previous:dict(previous,antenna=p))
    return status(sessions)


def preview(profile, frequency_hz=None):
    model = Model(profile)
    hz = model.profile['reference_frequency_hz'] if frequency_hz is None else frequency_hz
    rows = [model.response(az,el,hz) for el in range(-90,91,10) for az in range(0,360,10)]
    return dict(sha256=model.sha256, frequency_hz=hz, na=36, ne=19,
                net_gain_dbi=[r['net_gain_dbi'] for r in rows],
                rhcp_gain_dbi=[r.get('rhcp_gain_dbi') for r in rows],lhcp_gain_dbi=[r.get('lhcp_gain_dbi') for r in rows])


def attach_report(meta, reference=None, sidecar=None):
    """Only frozen observer profiles enrich historical candidates; never a live fallback."""
    from pathlib import Path
    path=Path(sidecar) if sidecar else Path(reference)/'qth.json' if reference else None
    if path is None or not path.is_file():
        return
    if path.stat().st_size > 8*1024*1024:
        raise ValueError('Frozen antenna reference exceeds size budget')
    data=json.loads(path.read_text(encoding='utf-8'))
    if sidecar:
        meta['antenna_reference']=data
        profile=validate(data['profile']) if data.get('active') is True and data.get('profile') else None
        if profile is not None and digest(profile)!=data.get('sha256'):
            raise ValueError('Frozen antenna profile digest mismatch')
    else:
        profile=from_qth(data)
    if profile is None:
        return
    model=Model(profile)
    meta['antenna_model']=dict(profile=profile,sha256=model.sha256,reference='frozen observer',preview=preview(profile),
        scope='Antenna scenario sampled at saved predicted directions and observed RF. No measured PSD correction, measured pointing or identity inference.')
    for candidate in meta.get('native',[]):
        rows=[]
        for point in candidate.get('points',[]):
            if len(point)<6 or not all(isinstance(point[k],(int,float)) and math.isfinite(point[k]) for k in (1,4,5)):
                rows.append([None,None,None,False]);continue
            if not -90<=point[5]<=90 or point[1]<=0:
                rows.append([None,None,None,False]);continue
            r=model.response(point[4],point[5],point[1])
            rows.append([r['effective_gain_dbi'],r['net_gain_dbi'],r.get('gt_db_k'),r['available']])
        candidate.setdefault('metadata',{})['antenna_model']=dict(profile_sha256=model.sha256,
            columns=['effective_gain_dbi','net_gain_dbi','gt_db_k','available'],points=rows,
            polarization=profile['tx_polarization'],frequency_basis='Observed RF per retained point',
            unavailable_points=sum(not row[3] for row in rows))


def figure(profile, output, stem="antenna-model"):
    """Scientific views of the declared model; imported complex phase is never invented."""
    from pathlib import Path
    import numpy as np
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    output=Path(output);output.mkdir(parents=True,exist_ok=True)
    model=Model(profile);p=model.profile;hz=p['reference_frequency_hz']
    az=np.arange(0,361,5);el=np.arange(0,91,3)
    responses=[[model.response(float(a),float(e),hz) for a in az] for e in el]
    z=np.asarray([[r['net_gain_dbi'] if r['net_gain_dbi'] is not None else np.nan for r in row] for row in responses])
    fig=plt.figure(figsize=(15,10),layout='constrained');gs=fig.add_gridspec(2,2)
    ax=fig.add_subplot(gs[0,0]);im=ax.pcolormesh(az,el,z,cmap='viridis',shading='auto');fig.colorbar(im,ax=ax,label='Model net gain dBi')
    ax.set(xlabel='Azimuth ° · N clockwise',ylabel='Elevation °',title=f'Installed receive scenario · {hz/1e6:g} MHz')
    cut=fig.add_subplot(gs[0,1])
    for hand,style in [('RHCP','-'),('LHCP','--')]:
        rs=[model.response(0,float(e),hz,hand) for e in el]
        cut.plot(el,[max(-50,r['effective_gain_dbi']) if r['effective_gain_dbi'] is not None else np.nan for r in rs],style,label=hand)
    cut.set(xlabel='Elevation ° · azimuth 0°',ylabel='Model gain dBi (display floor −50)',title='Circular components · installed north cut');cut.grid(alpha=.2);cut.legend()
    geom=fig.add_subplot(gs[1,0],projection='3d')
    paths=p.get('geometry',{}).get('paths_enu_m',[])
    for i,path in enumerate(paths):
        data=np.asarray(path);geom.plot(data[:,0],data[:,1],data[:,2],label=f'Loop {i+1}')
    if paths:geom.legend()
    else:geom.text2D(.05,.5,'No wire geometry supplied.\nA gain pattern alone does not establish construction.',transform=geom.transAxes)
    geom.set(xlabel='East m',ylabel='North m',zlabel='Up m',title='Declared QFH geometry')
    notes=fig.add_subplot(gs[1,1]);notes.axis('off')
    import textwrap
    lines=[p['name'],p['source'],f"Profile SHA-256: {model.sha256}",f"Coverage {p['frequency_min_hz']/1e6:g}–{p['frequency_max_hz']/1e6:g} MHz; no extrapolation",
           f"Incoming polarization scenario: {p['tx_polarization']}",f"Cable {p['cable_loss_db']:g} dB; receiver NF {p['receiver_nf_db']:g} dB; noise BW {p['bandwidth_hz']:g} Hz",
           f"Assumed antenna/cable temperatures {p['antenna_temp_k']:g}/{p['physical_temp_k']:g} K",
           'Unknown polarization uses an unpolarized ensemble mean. Power-only grids cannot determine the response to a particular linear wave.',
           'Not an RF calibration, measured pointing, verified transmitter link budget or proof of reception.',
           p.get('geometry',{}).get('limitations','Analytic patterns are normalized scenario envelopes. Imported realised gains retain user-asserted provenance.')]
    notes.text(0,1,'\n\n'.join(textwrap.fill(line,80) for line in lines),va='top',fontsize=9)
    fig.suptitle('Receive antenna model · frozen acquisition assumptions',fontsize=16)
    fig.savefig(output/(stem+'.png'),dpi=240);fig.savefig(output/(stem+'.pdf'));plt.close(fig)
    (output/(stem+'.json')).write_text(json.dumps(dict(profile=p,sha256=model.sha256,preview=preview(p)),indent=2,allow_nan=False)+'\n', encoding='utf-8')


def freeze(sessions, folder, input_kind='antenna'):
    """Capture the model independently of orbital-cache availability, before RX."""
    from pathlib import Path
    from datetime import datetime, timezone
    from soapypower.gui_jobs import publish
    from soapypower.gui_service import file_lock
    if input_kind not in ('antenna','terminated','unknown'):
        raise ValueError('Invalid RF input kind')
    path=Path(folder)/'antenna-reference.json'
    if path.exists():
        return json.loads(path.read_text(encoding='utf-8'))  # a resume/retry in the same session cannot rewrite history
    with file_lock(Path(sessions)/'.observer.lock'):
        value=status(sessions)
    value.update(input_kind=input_kind,active=value['configured'] and input_kind=='antenna',
                 frozen_utc=datetime.now(timezone.utc).isoformat(),scope='Frozen model context, not hardware antenna detection')
    publish(path,value)
    return value


def main():
    import argparse
    from pathlib import Path
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('freeze','status'))
    parser.add_argument('--sessions',type=Path,required=True)
    parser.add_argument('--session',type=Path)
    parser.add_argument('--input-kind',choices=('antenna','terminated','unknown'),default='antenna')
    args=parser.parse_args()
    if args.action=='freeze' and args.session is None:
        parser.error('--session is required for freeze')
    result=freeze(args.sessions,args.session,args.input_kind) if args.action=='freeze' else status(args.sessions)
    print(json.dumps(result,allow_nan=False))


def attach_sessions(meta, paths, output):
    """Associate each model with source hashes; conflicting identical captures stay ambiguous."""
    from pathlib import Path
    groups={}
    for path in paths:
        path=Path(path)
        groups.setdefault(path.parent,[]).append(path)
    contexts={}
    hashes={}
    for folder, files in groups.items():
        context={'native':[]}
        sidecar=folder/'antenna-reference.json'
        attach_report(context,folder/'reference',sidecar if sidecar.is_file() else None)
        model=context.get('antenna_model')
        contexts[folder]=model
    registry={model['sha256']:model for model in contexts.values() if model}
    if not registry:
        return []  # Avoid an extra full recording read when no capture had an antenna model.
    for folder,files in groups.items():
        model=contexts[folder]
        for path in files:
            with path.open('rb') as stream:
                hasher=hashlib.sha256()
                for chunk in iter(lambda:stream.read(1024*1024),b''):
                    hasher.update(chunk)
                h=hasher.hexdigest()
            hashes.setdefault(h,set()).add(model['sha256'] if model else None)
    for folder,model in contexts.items():
        if model is None:
            continue
        source_hashes={h for h,models in hashes.items() if models=={model['sha256']}}
        candidates=[q for q in meta.get('native',[]) if (len(groups)==1 and not q.get('source_sha256')) or q.get('source_sha256') in source_hashes]
        context={'native':candidates}
        sidecar=folder/'antenna-reference.json'
        attach_report(context,folder/'reference',sidecar if sidecar.is_file() else None)
    for scan in meta.get('scans',[]):
        matching=hashes.get(scan.get('sha256'),set())
        if len(matching)==1:
            scan['antenna_model_sha256']=next(iter(matching))
        elif len(matching)>1:
            scan['antenna_model_unavailable']='Identical capture bytes have conflicting antenna contexts; no association inferred'
    if not registry:
        return []
    meta['antenna_models']=registry
    if len(registry)==1:
        meta['antenna_model']=next(iter(registry.values()))
    files=[]
    for sha,model in registry.items():
        stem='antenna-model' if len(registry)==1 else 'antenna-model-'+sha[:12]
        figure(model['profile'],output,stem=stem)
        files.append(dict(sha256=sha,name=model['profile']['name'],figure=stem+'.png',pdf=stem+'.pdf',metadata=stem+'.json'))
    return files


def context(sessions, session=None):
    """Resolve capture-time antenna context independently of orbital availability."""
    from pathlib import Path
    from soapypower.satellites import sources
    root=Path(sessions).resolve()
    _,qth,frozen=sources(root,session)
    if session:
        sidecar=root/session/'antenna-reference.json'
        if sidecar.is_file():
            if sidecar.resolve().parent != (root/session).resolve() or sidecar.stat().st_size>4*1024*1024:
                raise ValueError('Invalid frozen antenna reference path or size')
            data=json.loads(sidecar.read_text(encoding='utf-8'))
            if not isinstance(data,dict) or type(data.get('active')) is not bool:
                raise ValueError('Invalid frozen antenna context')
            if data.get('profile') is not None:
                profile=validate(data['profile'])
                if digest(profile)!=data.get('sha256'):
                    raise ValueError('Frozen antenna profile digest mismatch')
            elif data.get('active'):
                raise ValueError('Active frozen antenna context has no profile')
            return dict(data,reference_scope='frozen antenna snapshot')
    value=status(qth.parent)
    return dict(value,active=value['configured'],reference_scope='frozen observer' if frozen else 'current observer; no frozen antenna snapshot')


if __name__=='__main__':
    main()
