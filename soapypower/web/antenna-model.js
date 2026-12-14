/* Shared installed ENU power-pattern evaluator. Backend validates persisted profiles. */
'use strict';
(() => {
  const rad=Math.PI/180,cache=new Map(),db=x=>x>0?10*Math.log10(x):null;
  const direction=(az,el)=>[Math.sin(az*rad)*Math.cos(el*rad),Math.cos(az*rad)*Math.cos(el*rad),Math.sin(el*rad)];
  const dot=(a,b)=>a.reduce((v,x,i)=>v+x*b[i],0);
  function raw(u,a){const q=Math.max(-1,Math.min(1,dot(u,direction(a.heading,90-a.tilt))));return Math.exp(a.kappa*dot(u,direction(a.heading,-a.tilt))+a.beta*q)*(1-(1-10**(-a.hole/10))*Math.exp(-((Math.acos(q)/(a.width*rad))**2)));}
  function norm(a){const key=[a.kappa,a.beta,a.hole,a.width].join(':');if(cache.has(key))return cache.get(key);let sum=0;const base={...a,heading:0,tilt:0};for(let j=0;j<90;j++)for(let i=0;i<90;i++)sum+=raw(direction(i*4,Math.asin(-1+2*(j+.5)/90)/rad),base);const value=sum/8100;if(cache.size>=64)cache.clear();cache.set(key,value);return value;}
  function sample(b,az,el,key){const u=((az%360+360)%360)*b.na/360,v=(el+90)*(b.ne-1)/180,i=Math.floor(u),j=Math.min(b.ne-2,Math.floor(v)),s=u-i,t=v-j,k=(i+1)%b.na,z=b[key];return (1-t)*((1-s)*z[j*b.na+i]+s*z[j*b.na+k])+t*((1-s)*z[(j+1)*b.na+i]+s*z[(j+1)*b.na+k]);}
  function patternSample(pattern,az,el,hz){const bands=pattern?.bands;if(!bands?.length||hz<bands[0].mhz*1e6||hz>bands.at(-1).mhz*1e6)return null;let i=bands.findIndex(b=>b.mhz*1e6>=hz);if(i<0)return null;const b=bands[i],a=i?bands[i-1]:b,part=a===b?0:(hz-a.mhz*1e6)/((b.mhz-a.mhz)*1e6);return Object.fromEntries(['rhcp','lhcp'].map(k=>[k,(1-part)*sample(a,az,el,k)+part*sample(b,az,el,k)]));}
  function response(p,az,el,hz,polarization){const tx=polarization||p.tx_polarization;const result={available:false,gain_dbi:null,polarization_loss_db:null,effective_gain_dbi:null,net_gain_dbi:null};if(![az,el,hz].every(Number.isFinite)||el< -90||el>90||!['unknown','RHCP','LHCP','linear'].includes(tx))return {...result,reason:'invalid direction, frequency or polarization'};if(hz<p.frequency_min_hz||hz>p.frequency_max_hz)return {...result,reason:'outside declared antenna model coverage'};
    let total,effective,gains;
    if(p.mode==='analytic'){total=p.scenario.eta/100/norm(p.scenario)*raw(direction(az,el),p.scenario);const r=10**(p.axial_ratio_db/10),a=Math.sqrt(r),factors=Object.fromEntries(['RHCP','LHCP'].map(h=>[h,(a+(h===p.hand?1:-1))**2/(2*(r+1))]));const angle=p.linear_angle_deg*rad,factor=tx==='unknown'?.5:tx==='linear'?(r*Math.cos(angle)**2+Math.sin(angle)**2)/(r+1):factors[tx];effective=total*factor;gains={rhcp:total*factors.RHCP,lhcp:total*factors.LHCP};}
    else {gains=patternSample(p.pattern,az,el,hz);if(!gains)return {...result,reason:'outside imported pattern frequency anchors'};total=gains.rhcp+gains.lhcp;if(tx==='linear')return {...result,reason:'linear response requires complex polarization phase absent from power grids'};effective=tx==='unknown'?total/2:gains[tx.toLowerCase()];}
    const cable=10**(p.cable_loss_db/10),temp=p.antenna_temp_k+(cable-1)*p.physical_temp_k+cable*290*(10**(p.receiver_nf_db/10)-1),eff=db(effective);
    return {...result,available:effective>0,reason:effective>0?'scenario estimate':'model polarization/directional null',gain_dbi:db(total),polarization_loss_db:total>0&&effective>0?-db(effective/total):null,effective_gain_dbi:eff,net_gain_dbi:eff===null?null:eff-p.cable_loss_db,rhcp_gain_dbi:db(gains.rhcp),lhcp_gain_dbi:db(gains.lhcp),system_temp_antenna_referred_k:temp,gt_db_k:eff!==null&&temp>0?eff-db(temp):null};
  }
  globalThis.AntennaModel={response,patternSample};
})();
