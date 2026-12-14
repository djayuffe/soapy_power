"""QFH wire geometry and prescribed-current far-field exploration (CPU only).

This integrates declared filament currents. It does not solve coupling, feed
impedance, self-phasing, matching, ground or mast currents. Use a measured/EM
solver realised-gain grid to characterize a built antenna.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path

from soapypower import antenna

C = 299792458.0


def validate(value):
    if not isinstance(value, dict):
        raise ValueError('QFH geometry must be an object')
    p = dict(diameter_m=.15, height_m=.25, turns=.5, loop_ratio=1, phase_deg=90,
             amplitude_db=0, winding=1, heading_deg=0, tilt_deg=0, efficiency_percent=85,
             current='cosine', segments=48, frequencies_mhz=[430,435,440])
    if set(value)-set(p):
        raise ValueError('Unknown QFH geometry fields')
    p.update(value)
    for key, low, high in [('diameter_m',.001,10),('height_m',.001,20),('turns',.05,2),('loop_ratio',.5,2),
                            ('phase_deg',-180,180),('amplitude_db',-40,40),('heading_deg',0,360),('tilt_deg',-90,90),('efficiency_percent',1,100)]:
        p[key] = antenna.number(p[key],key,low,high)
    if type(p['winding']) is not int or p['winding'] not in (-1,1) or p['current'] not in ('uniform','cosine') or type(p['segments']) is not int or not 12 <= p['segments'] <= 128:
        raise ValueError('Invalid QFH winding, current or segmentation')
    fs = p['frequencies_mhz']
    if not isinstance(fs,list) or not 1 <= len(fs) <= 8:
        raise ValueError('QFH needs 1–8 frequency anchors')
    for f in fs:
        antenna.number(f,'QFH MHz',.001,100000)
    if fs != sorted(set(fs)):
        raise ValueError('QFH frequency anchors must be unique and ascending')
    return p


def wires(config):
    import numpy as np
    p = validate(config)
    paths, currents, lengths = [], [], []
    n = p['segments']
    h,t = np.deg2rad([p['heading_deg'],p['tilt_deg']])
    axis = np.array([np.sin(h)*np.sin(t),np.cos(h)*np.sin(t),np.cos(t)])
    north = np.array([np.sin(h)*np.cos(t),np.cos(h)*np.cos(t),-np.sin(t)])
    east = np.array([np.cos(h),-np.sin(h),0])
    rotation = np.stack([east,north,axis],axis=1)
    for loop in range(2):
        scale = p['loop_ratio'] if loop else 1
        radius, height = p['diameter_m']*scale/2, p['height_m']*scale
        z = np.linspace(0,1,n+1)
        angle = loop*np.pi/2+p['winding']*2*np.pi*p['turns']*z
        a = np.column_stack([radius*np.cos(angle),radius*np.sin(angle),height*z])
        b = np.column_stack([-radius*np.cos(angle),-radius*np.sin(angle),height*z])[::-1]
        top = np.linspace(a[-1],b[0],9)[1:]
        bottom = np.linspace(b[-1],a[0],9)[1:]
        path = np.vstack([a,top,b[1:],bottom]) @ rotation.T
        dl = np.diff(path,axis=0)
        ds = np.linalg.norm(dl,axis=1)
        total = ds.sum()
        s = np.cumsum(ds)-ds/2
        weight = np.ones(len(dl)) if p['current']=='uniform' else np.cos(2*np.pi*s/total)
        excitation = 1 if loop==0 else 10**(p['amplitude_db']/20)*np.exp(1j*np.deg2rad(p['phase_deg']))
        paths.append(path);currents.append(weight*excitation);lengths.append(float(total))
    return p, paths, currents, lengths


def field(paths, currents, directions, frequency_hz):
    import numpy as np
    mids = np.vstack([(p[1:]+p[:-1])/2 for p in paths])
    dl = np.vstack([np.diff(p,axis=0)*i[:,None] for p,i in zip(paths,currents)])
    directions = np.asarray(directions)
    out=[]
    for start in range(0,len(directions),128):
        u=directions[start:start+128]
        integral = np.exp(2j*np.pi*frequency_hz/C*(u @ mids.T)) @ dl
        out.extend(integral-u*np.sum(integral*u,axis=1)[:,None])
    return np.asarray(out)


def compile_profile(config):
    import numpy as np
    p, paths, currents, lengths = wires(config)
    na,ne = 36,19
    az,el = np.meshgrid(np.arange(na)*360/na,np.linspace(-90,90,ne))
    ar,er = np.deg2rad(az.ravel()),np.deg2rad(el.ravel())
    u = np.column_stack([np.sin(ar)*np.cos(er),np.cos(ar)*np.cos(er),np.sin(er)])
    theta = np.column_stack([np.sin(ar)*np.sin(er),np.cos(ar)*np.sin(er),-np.cos(er)])
    phi = np.column_stack([-np.cos(ar),np.sin(ar),np.zeros_like(ar)])
    # Equal solid-angle midpoint quadrature; orientation is already in installed ENU.
    qa,qe = np.meshgrid(np.arange(48)*2*np.pi/48,np.arcsin(-1+2*(np.arange(40)+.5)/40))
    quadrature=np.column_stack([np.sin(qa.ravel())*np.cos(qe.ravel()),np.cos(qa.ravel())*np.cos(qe.ravel()),np.sin(qe.ravel())])
    bands=[]
    for mhz in p['frequencies_mhz']:
        f=mhz*1e6
        e=field(paths,currents,u,f)
        eq=field(paths,currents,quadrature,f)
        mean=float(np.mean(np.sum(np.abs(eq)**2,axis=1)))
        if not math.isfinite(mean) or mean<=1e-30:
            raise ValueError('Degenerate prescribed-current field')
        et=np.sum(e*theta,axis=1);ep=np.sum(e*phi,axis=1)
        # e^(+jwt), outgoing wave; RHCP = (e_theta - j e_phi)/sqrt(2).
        rh=np.abs((et+1j*ep)/np.sqrt(2))**2/mean*p['efficiency_percent']/100
        lh=np.abs((et-1j*ep)/np.sqrt(2))**2/mean*p['efficiency_percent']/100
        floor=1e-12*max(float(rh.max()),float(lh.max()))
        rh[rh<floor]=0;lh[lh<floor]=0
        bands.append(dict(mhz=mhz,na=na,ne=ne,rhcp=rh.tolist(),lhcp=lh.tolist()))
    profile=antenna.default()
    profile.update(name='QFH prescribed-current model', mode='imported',
                   source='soapy_power segmented filament integration; declared currents, not solved feed currents',
                   frequency_min_hz=p['frequencies_mhz'][0]*1e6,frequency_max_hz=p['frequencies_mhz'][-1]*1e6,
                   reference_frequency_hz=p['frequencies_mhz'][len(p['frequencies_mhz'])//2]*1e6,
                   pattern=dict(source='soapy_power QFH filament scenario',kind='prescribed-current',bands=bands),
                   geometry=dict(generator_source_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),parameters=p, paths_enu_m=[path.tolist() for path in paths], loop_lengths_m=lengths,
                                 current_assumption=p['current'], numerical_floor_relative_power=1e-12, phasor_convention='exp(+j omega t); RHCP outgoing E_theta - j E_phi',
                                 limitations='No mutual coupling, impedance, self-phasing, matching, feedline, mast or ground solution. Efficiency is assumed. Geometry is not a build specification.'))
    zenith=(ne-1)*na
    profile['hand']='RHCP' if bands[len(bands)//2]['rhcp'][zenith]>=bands[len(bands)//2]['lhcp'][zenith] else 'LHCP'
    return antenna.validate(profile)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('config',type=Path)
    parser.add_argument('--out',type=Path)
    args=parser.parse_args()
    import sys
    value=json.loads(sys.stdin.read() if args.config==Path('-') else args.config.read_text(encoding='utf-8'))
    profile=compile_profile(value)
    text=json.dumps(profile,indent=2,allow_nan=False)+'\n'
    if args.out:
        args.out.write_text(text, encoding='utf-8')
    else:
        print(text)


if __name__=='__main__':
    main()
