'use strict';

// Instrument-only state: inspection, zoom and freezing never send receiver commands.
const overview = {session:null,frozen:null,reference:null,zoom:null,hold:false,held:null,peaks:true,
  hover:null,drag:null,geometry:null,skyMode:'live',norad:null,frequency:null,yaw:.45,tilt:.55,
  raf:null,visible:false,lastPaint:0,hits:[],skyDrag:null,predictionKey:null};
const overviewMath = {
  instant(text) { return typeof text==='string'&&/([zZ]|[+-]\d\d:\d\d)$/.test(text)?Date.parse(text)/1000:NaN; },
  midpoint(frame) {
    const stop=this.instant(frame?.stop),start=this.instant(frame?.start);
    return finite(stop)?finite(start)&&start<=stop?(start+stop)/2:stop:null;
  },
  median(values) { const a=values.filter(finite).sort((a,b)=>a-b),n=a.length;return n?n%2?a[(n-1)/2]:(a[n/2-1]+a[n/2])/2:null; },
  strongest(frame) {
    let best=null;(frame?.power||[]).forEach((level,index)=>{if(finite(level)&&(!best||level>best.level))best={index,level,hz:frame.peak_frequencies_hz?.[index]??frame.frequencies_hz?.[index]};});return best;
  },
  peaks(frame,limit=5) {
    const values=frame?.power||[],floor=this.median(values),result=[];
    for(let i=1;i<values.length-1;i++) {
      if(![values[i-1],values[i],values[i+1]].every(finite)||values[i]<=values[i-1]||values[i]<values[i+1])continue;
      const hz=frame.peak_frequencies_hz?.[i]??frame.frequencies_hz?.[i];
      if(finite(hz))result.push({index:i,hz,level:values[i],delta:finite(floor)?values[i]-floor:null});
    }
    return result.sort((a,b)=>b.level-a.level).slice(0,limit);
  },
  transmitter(object, target) {
    const txs=object?.transmitters||[];
    if(!finite(target))return txs[0];
    const offset=tx=>Math.abs((tx.f_hz+(tx.f_high_hz||tx.f_hz))/2*(1-object.state.rr/299792458)-target);
    return [...txs].sort((a,b)=>offset(a)-offset(b))[0];
  },
  enu(az,el) { const a=az*Math.PI/180,e=el*Math.PI/180;return [Math.cos(e)*Math.sin(a),Math.cos(e)*Math.cos(a),Math.sin(e)]; },
  project(az,el,yaw,tilt,cx,cy,r) {
    const [e,n,u]=this.enu(az,el),x=e*Math.cos(yaw)+n*Math.sin(yaw),d=e*Math.sin(yaw)-n*Math.cos(yaw);
    return {x:cx+r*x,y:cy+r*(d*Math.sin(tilt)-u*Math.cos(tilt)),depth:d};
  },
  window(a,b,lo,hi,minimum) {
    const width=Math.min(hi-lo,Math.max(minimum,b-a));
    const start=Math.max(lo,Math.min(a,hi-width));return [start,start+width];
  }
};
function overviewSessionSync() {
  if(overview.session===model.selected)return;
  Object.assign(overview,{session:model.selected,frozen:null,reference:null,zoom:null,held:null,hover:null,drag:null,norad:null,predictionKey:null});
}
function overviewDisplayedFrame() {
  overviewSessionSync();return overview.frozen||model.detail?.live||null;
}
function overviewReferenceFor() { return overview.frozen?overview.reference:satelliteUI.data; }
function overviewPlotFrame(frame) {
  if(!frame)return null;
  const signature=JSON.stringify([frame.context_id,frame.unit,frame.qualified,frame.frequencies_hz]);
  if(!overview.held||overview.held.signature!==signature)overview.held={signature,power:[...frame.power]};
  else if(overview.hold)overview.held.power=frame.power.map((value,i)=>finite(value)?Math.max(value,finite(overview.held.power[i])?overview.held.power[i]:value):null);
  const indices=frame.power.map((_,i)=>i).filter(i=>!overview.zoom||frame.frequencies_hz[i]>=overview.zoom[0]&&frame.frequencies_hz[i]<=overview.zoom[1]);
  if(indices.length<2&&overview.zoom){overview.zoom=null;return overviewPlotFrame(frame);}
  return {...frame,power:indices.map(i=>frame.power[i]),frequencies_hz:indices.map(i=>frame.frequencies_hz[i]),
    peak_frequencies_hz:indices.map(i=>frame.peak_frequencies_hz?.[i]),preview_mask:indices.map(i=>frame.preview_mask?.[i]),
    hold_power:indices.map(i=>finite(frame.power[i])?overview.held.power[i]:null)};
}
function overviewSync() {
  overviewSessionSync();const frame=overviewDisplayedFrame();
  $('spectrum-freeze').disabled=!frame;$('spectrum-freeze').textContent=overview.frozen?'Resume display':'Freeze display';
  $('spectrum-freeze').setAttribute('aria-pressed',String(!!overview.frozen));
  $('spectrum-reset').disabled=!overview.zoom;
  const now=typeof globalClock!=='undefined'?globalClock.liveNow():Date.now()/1000,age=now-overviewMath.instant(frame?.stop);
  const status=overview.frozen?'FROZEN DISPLAY':!frame?'NO FRAME':!finite(age)?'UNKNOWN FRAME TIME':active(model.detail?.session)?age>10?'STALE RECORD':'LATEST RECORD':'RECORDED FRAME';
  put('spectrum-display-state',status);
  put('spectrum-age',frame?`${finite(age)?Math.max(0,age).toFixed(1)+' s since frame end':'Timezone-qualified frame time unavailable'} · ${frame.source_file||'saved record'}`:'Waiting for a complete record');
  $('spectrum-display-state').dataset.state=status==='STALE RECORD'?'stale':overview.frozen?'frozen':'recorded';
  $('spectrum-predictions').checked=$('satellite-overlay').checked;
  const plotted=overviewPlotFrame(frame),peak=overviewMath.strongest(plotted);
  put('spectrum-peak',peak&&finite(peak.hz)?`${format(peak.hz/1e6,6)} MHz · ${format(peak.level,2)}`:'—');
  put('spectrum-median',frame?format(overviewMath.median(plotted.power),2):'—');
  put('spectrum-sampling',frame?`${frame.bins} raw → ${frame.power.length} preview bins · ${format(frame.raw_step_hz,2)} Hz/bin`:'No measurement geometry');
}
function drawOverviewSpectrum(c,g,frame) {
  const {left,right,top,bottom,low,high}=g;
  overview.geometry={...g,frame};if(!frame)return;
  const first=frame.frequencies_hz[0],last=frame.frequencies_hz.at(-1);
  if(!finite(first)||!finite(last)||last<=first)return;
  const X=hz=>left+(hz-first)/(last-first)*(right-left),Y=value=>bottom-(value-low)/(high-low)*(bottom-top);
  c.save();c.beginPath();c.rect(left,top,right-left,bottom-top);c.clip();
  const predictions=typeof satelliteMarkers==='function'?satelliteMarkers(frame,overviewReferenceFor()):[];
  for(const marker of predictions) {
    const selected=marker.norad===overview.norad;c.fillStyle=selected?'rgba(255,175,107,.14)':'rgba(118,202,219,.06)';
    c.fillRect(Math.max(left,X(marker.low)),top,Math.max(2,Math.min(right,X(marker.high))-Math.max(left,X(marker.low))),bottom-top);
    if(selected){c.strokeStyle='#ffaf6b';c.setLineDash([5,3]);c.beginPath();c.moveTo(X(marker.hz),top);c.lineTo(X(marker.hz),bottom);c.stroke();c.setLineDash([]);}
  }
  const width=(right-left)/Math.max(1,frame.power.length-1);
  c.fillStyle='rgba(155,166,180,.12)';
  frame.power.forEach((v,i)=>{if(!finite(v))c.fillRect(X(frame.frequencies_hz[i])-width/2,top,width,bottom-top);});
  if(overview.hold){c.strokeStyle='#c6a7ed';c.setLineDash([4,3]);c.beginPath();let pen=false;
    frame.hold_power.forEach((value,i)=>{if(!finite(value)){pen=false;return;}const x=X(frame.frequencies_hz[i]),y=Y(value);if(pen)c.lineTo(x,y);else c.moveTo(x,y);pen=true;});c.stroke();c.setLineDash([]);}
  if(overview.peaks){let previous=[];for(const peak of overviewMath.peaks(frame,8)){
    const x=X(peak.hz),y=Y(peak.level);if(x<left||x>right||previous.some(px=>Math.abs(px-x)<115))continue;
    previous.push(x);c.fillStyle='#ffaf6b';c.beginPath();c.arc(x,y,3,0,2*Math.PI);c.fill();
    if(previous.length<=3){c.font='10px ui-monospace,monospace';c.textAlign='left';c.fillText(format(peak.hz/1e6,5)+' MHz',Math.max(left+3,Math.min(right-100,x+5)),Math.min(bottom-6,Math.max(top+96,y+17)));}
  }}
  if(overview.drag){c.fillStyle='rgba(118,202,219,.15)';const a=Math.max(left,Math.min(right,overview.drag.x)),b=Math.max(left,Math.min(right,overview.drag.to));c.fillRect(Math.min(a,b),top,Math.abs(b-a),bottom-top);}
  if(finite(overview.hover)){
    const x=Math.max(left,Math.min(right,overview.hover)),hz=first+(x-left)/(right-left)*(last-first);
    let index=0;for(let i=1;i<frame.power.length;i++)if(Math.abs(frame.frequencies_hz[i]-hz)<Math.abs(frame.frequencies_hz[index]-hz))index=i;
    c.strokeStyle='#e0e8ef';c.setLineDash([2,3]);c.beginPath();c.moveTo(x,top);c.lineTo(x,bottom);c.stroke();
    const value=frame.power[index],rawHz=frame.peak_frequencies_hz?.[index];
    put('spectrum-cursor',`${format(hz/1e6,6)} MHz · ${finite(value)?format(value,2):'masked / unavailable'}${finite(rawHz)?' · raw-bin peak '+format(rawHz/1e6,6)+' MHz':''}`);
  }
  c.restore();
}
function overviewZoomAt(factor,center=null) {
  const full=overviewDisplayedFrame();if(!full||full.frequencies_hz.length<2)return;
  const lo=full.frequencies_hz[0],hi=full.frequencies_hz.at(-1),view=overview.zoom||[lo,hi],mid=center??(view[0]+view[1])/2;
  const a=mid-(mid-view[0])*factor,b=mid+(view[1]-mid)*factor;
  overview.zoom=overviewMath.window(a,b,lo,hi,Math.max(1,(hi-lo)/(full.power.length-1)*3));scheduleDraw();overviewSync();
}
function overviewSkyData() {
  const frame=overviewDisplayedFrame(),data=overview.skyMode==='frame'?overviewReferenceFor():satelliteUI.data;
  const time=overview.skyMode==='frame'?overviewMath.midpoint(frame):globalClock.liveNow();
  const tracks=overview.skyMode==='frame'?(data?.frame_session===model.selected&&!data.frame_error?data.curves||[]:[]):(data?.world||[]).map(item=>({...item, ...item.track}));
  const horizon=overview.skyMode==='frame'?data?.frame_horizon:data?.horizon;
  const floor=overview.skyMode==='frame'?data?.frame_min_el_deg:data?.observer?.min_elevation_deg;
  const objects=[];
  for(const track of tracks){const state=skyState(track,time);if(state)objects.push({...track,state,mask:horizonMaskAt(horizon,floor??0,state.az)});}
  objects.sort((a,b)=>(b.state.el-b.mask)-(a.state.el-a.mask));
  return {data,time,objects,horizon,floor,reference:overview.skyMode==='frame'?data?.frame_reference:'Current observer / catalog'};
}
function overviewSelect(norad,frequency=null) {
  overview.norad=norad;overview.frequency=frequency;satelliteUI.focus=norad;
  if(typeof restartSatellitePoll==='function')restartSatellitePoll();
  scheduleDraw();overviewSkyPaint();
}
function overviewSkyPaint(timestamp=performance.now()) {
  const plot=skyCanvas('overview-sky');if(!plot)return;
  const source=overviewSkyData(),{context:c,width:w,height:h}=plot;
  const visible=source.objects.filter(o=>o.state.el>=o.mask&&o.state.el>=0);
  if(!source.objects.some(o=>o.norad===overview.norad))overview.norad=visible[0]?.norad??source.objects[0]?.norad??null;
  const selected=source.objects.find(o=>o.norad===overview.norad);
  const options=[...source.objects].sort((a,b)=>a.norad-b.norad);
  const menu=$('overview-object'),signature=JSON.stringify(options.map(o=>[o.norad,o.name]));
  if(menu.dataset.signature!==signature){menu.replaceChildren();for(const object of options){const option=document.createElement('option');option.value=String(object.norad);option.textContent=object.name+' · '+object.norad;menu.append(option);}menu.dataset.signature=signature;}
  menu.value=String(overview.norad??'');menu.disabled=!source.objects.length;
  c.fillStyle='#121a23';c.fillRect(0,0,w,h);c.font='10px ui-monospace,monospace';
  const cx=w/2,cy=h*.72,r=Math.min(w*.38,h*.68),P=(az,el)=>overviewMath.project(az,el,overview.yaw,overview.tilt,cx,cy,r);
  const path=(points,color,width=1)=>{c.strokeStyle=color;c.lineWidth=width;c.beginPath();let pen=false;for(const point of points){if(!point){pen=false;continue;}if(pen)c.lineTo(point.x,point.y);else c.moveTo(point.x,point.y);pen=true;}c.stroke();};
  for(const el of [0,30,60])path(Array.from({length:73},(_,i)=>P(i*5,el)),'#334454');
  for(let az=0;az<360;az+=45)path(Array.from({length:19},(_,i)=>P(az,i*5)),'#293a48');
  if(source.horizon?.state==='active'||source.floor>0)path(Array.from({length:73},(_,i)=>P(i*5,horizonMaskAt(source.horizon,source.floor??0,i*5))),'#ba9355',1.4);
  c.fillStyle='#9aacbe';c.textAlign='center';for(const [label,az] of [['N',0],['E',90],['S',180],['W',270]]){const p=P(az,0);c.fillText(label,cx+(p.x-cx)*1.12,cy+(p.y-cy)*1.12+4);}
  const zenith=P(0,90);c.fillText('Zenith',zenith.x,zenith.y-9);c.fillStyle='#7890a3';c.fillText('Observer',cx,cy+14);
  overview.hits=[];
  const drawn=visible.filter(o=>o.norad!==overview.norad).slice(0,47);if(selected&&selected.state.el>=0)drawn.push(selected);
  for(const object of drawn){const isSelected=object.norad===overview.norad,color=isSelected?'#ffaf6b':'#76cadb';
    if(isSelected){const points=object.times_s.map((_,i)=>object.el_deg[i]>=horizonMaskAt(source.horizon,source.floor??0,object.az_deg[i])&&object.el_deg[i]>=0?P(object.az_deg[i],object.el_deg[i]):null);path(points,color,1.6);}
    const p=P(object.state.az,object.state.el);c.fillStyle=color;c.beginPath();c.arc(p.x,p.y,isSelected?4:2.5,0,2*Math.PI);c.fill();overview.hits.push({...p,norad:object.norad});if(isSelected&&globalThis.SatModel?.data)SatModel.stamp(c,SatModel.classify(object.norad,object.name),p.x,p.y-16,12);
    if(isSelected){c.textAlign='left';c.fillText(String(object.name).slice(0,25),Math.min(w-160,Math.max(5,p.x+8)),Math.max(13,p.y-9));}
  }
  const status=!source.objects.length?'No valid geometry at this time; waiting for reference or prediction update':selected&&selected.state.el<selected.mask?'Selected object is below the elevation mask':`${visible.length} above-mask objects in returned geometry · ${Math.min(48,drawn.length)} shown`;
  put('overview-sky-status',status);put('overview-sky-clock',finite(source.time)?new Date(source.time*1000).toISOString().replace('T',' ').slice(0,19)+' UTC':'No frame time');
  put('overview-reference',(source.reference||'Reference unavailable')+((overview.skyMode==='frame'?source.data?.curves_truncated:source.data?.world_truncated)?' · geometry budget reached':'')+' · SGP4 prediction; not measured antenna pointing');
  put('overview-az',selected?format(selected.state.az,2)+'°':'—');put('overview-el',selected?format(selected.state.el,2)+'°':'—');
  put('overview-range',selected?format(selected.state.range/1000,1)+' km':'—');put('overview-rr',selected?format(selected.state.rr,1)+' m/s':'—');
  const tx=overviewMath.transmitter(selected,overview.frequency),nominal=finite(tx?.f_hz)?(tx.f_hz+(tx.f_high_hz||tx.f_hz))/2:null;
  const receive=selected&&finite(nominal)?nominal*(1-selected.state.rr/299792458):null;
  put('overview-doppler',finite(receive)?format(receive-nominal,0)+' Hz @ '+format(nominal/1e6,3)+' MHz':'—');
  put('overview-receive',finite(receive)?format(receive/1e6,6)+' MHz':'—');
  $('overview-open-sky').disabled=!selected;
  overviewPredictionList();
}
function overviewPredictionList() {
  const frame=overviewPlotFrame(overviewDisplayedFrame()),data=overviewReferenceFor(),markers=frame?satelliteMarkers(frame,data):[];
  const key=JSON.stringify([frame?.stop,data?.frame_cache_identity,overview.norad,markers]);if(overview.predictionKey===key)return;overview.predictionKey=key;
  const list=$('overview-predictions');list.replaceChildren();
  for(const marker of markers.slice(0,8)){const row=document.createElement('button');row.className='overview-candidate';row.classList.toggle('selected',marker.norad===overview.norad);
    row.textContent=`${marker.name} · ${format(marker.hz/1e6,6)} MHz · Az ${format(marker.az,1)}° / El ${format(marker.el,1)}°`;
    row.onclick=()=>{overview.skyMode='frame';$('overview-sky-mode').value='frame';overviewSelect(marker.norad,marker.hz);};list.append(row);}
  if(!markers.length)list.textContent=data?.frame_error?'Frame reference unavailable: '+data.frame_error:'No eligible predicted downlink in this frame / reference interval.';
  put('overview-prediction-reference',`Acquisition-time candidates · ${data?.frame_reference||'reference pending'} · frequency proximity does not establish identity`);
}
function overviewSkyTick(timestamp) {
  overview.raf=null;if(document.hidden||!overview.visible||document.body.dataset.view!=='overview')return;
  if(timestamp-overview.lastPaint>=250){overview.lastPaint=timestamp;overviewSync();overviewSkyPaint(timestamp);}
  overview.raf=requestAnimationFrame(overviewSkyTick);
}
function overviewWake() {if(!document.hidden&&overview.visible&&overview.raf===null)overview.raf=requestAnimationFrame(overviewSkyTick);}

$('spectrum-peaks').onchange=event=>{overview.peaks=event.target.checked;scheduleDraw();};
$('spectrum-hold').onchange=event=>{overview.hold=event.target.checked;overview.held=null;scheduleDraw();};
$('spectrum-predictions').onchange=event=>{$('satellite-overlay').checked=event.target.checked;scheduleDraw();};
function overviewResetSpectrum(){overview.zoom=null;overview.hover=null;overview.drag=null;scheduleDraw();overviewSync();}
$('spectrum-reset').onclick=overviewResetSpectrum;
$('spectrum-freeze').onclick=()=>{
  if(overview.frozen){overview.frozen=null;overview.reference=null;}else if(model.detail?.live){overview.frozen=JSON.parse(JSON.stringify(model.detail.live));overview.reference=satelliteUI.data?JSON.parse(JSON.stringify(satelliteUI.data)):null;}
  model.chartSignature=null;renderDetail();overviewSync();scheduleDraw();
};
const spectrum=$('spectrum');spectrum.tabIndex=0;
const spectrumX=event=>event.clientX-spectrum.getBoundingClientRect().left;
spectrum.addEventListener('pointermove',event=>{overview.hover=spectrumX(event);if(overview.drag)overview.drag.to=overview.hover;scheduleDraw();});
spectrum.addEventListener('pointerleave',()=>{if(!overview.drag){overview.hover=null;put('spectrum-cursor','Move over the spectrum to inspect a preview bucket');scheduleDraw();}});
spectrum.addEventListener('pointerdown',event=>{if(event.button!==0||!overview.geometry?.frame)return;overview.drag={x:spectrumX(event),to:spectrumX(event)};spectrum.setPointerCapture(event.pointerId);});
spectrum.addEventListener('pointerup',event=>{const drag=overview.drag,g=overview.geometry;overview.drag=null;if(drag&&g&&Math.abs(drag.to-drag.x)>8){const f=g.frame.frequencies_hz,lo=f[0],hi=f.at(-1),at=x=>lo+Math.max(0,Math.min(1,(x-g.left)/(g.right-g.left)))*(hi-lo);overview.zoom=[at(Math.min(drag.x,drag.to)),at(Math.max(drag.x,drag.to))];}scheduleDraw();overviewSync();});
spectrum.addEventListener('pointercancel',()=>{overview.drag=null;scheduleDraw();});
spectrum.addEventListener('dblclick',overviewResetSpectrum);
spectrum.addEventListener('wheel',event=>{if(!event.ctrlKey&&!event.metaKey)return;event.preventDefault();overviewZoomAt(event.deltaY>0?1.3:1/1.3);},{passive:false});
spectrum.addEventListener('keydown',event=>{if(['+','=','-','0','Escape'].includes(event.key)){event.preventDefault();if(['0','Escape'].includes(event.key))overviewResetSpectrum();else overviewZoomAt(event.key==='-'?1.3:1/1.3);}});
$('overview-sky-mode').onchange=event=>{overview.skyMode=event.target.value;overview.norad=null;overviewSkyPaint();};
$('overview-object').onchange=event=>overviewSelect(Number(event.target.value));
$('overview-open-sky').onclick=()=>{if(overview.norad!==null)trackSatellite(overview.norad);};
$('overview-reset-camera').onclick=()=>{overview.yaw=.45;overview.tilt=.55;overviewSkyPaint();};
const dome=$('overview-sky');dome.tabIndex=0;
dome.addEventListener('keydown',event=>{if(!['ArrowLeft','ArrowRight','ArrowUp','ArrowDown','Home'].includes(event.key))return;event.preventDefault();if(event.key==='Home'){overview.yaw=.45;overview.tilt=.55;}else if(event.key==='ArrowLeft')overview.yaw-=.1;else if(event.key==='ArrowRight')overview.yaw+=.1;else overview.tilt=Math.max(.15,Math.min(1.2,overview.tilt+(event.key==='ArrowUp' ? 0.07 : -0.07)));overviewSkyPaint();});
dome.addEventListener('pointerdown',event=>{overview.skyDrag={x:event.clientX,y:event.clientY,yaw:overview.yaw,tilt:overview.tilt,moved:false};dome.setPointerCapture(event.pointerId);});
dome.addEventListener('pointermove',event=>{const drag=overview.skyDrag;if(!drag)return;const dx=event.clientX-drag.x,dy=event.clientY-drag.y;drag.moved=drag.moved||Math.hypot(dx,dy)>4;overview.yaw=drag.yaw+dx*.008;overview.tilt=Math.max(.15,Math.min(1.2,drag.tilt+dy*.006));overviewSkyPaint();});
dome.addEventListener('pointerup',event=>{const drag=overview.skyDrag;overview.skyDrag=null;if(drag&&!drag.moved){const r=dome.getBoundingClientRect(),hit=overview.hits.map(h=>({...h,d:Math.hypot(h.x-event.clientX+r.left,h.y-event.clientY+r.top)})).sort((a,b)=>a.d-b.d)[0];if(hit?.d<14)overviewSelect(hit.norad);}});
dome.addEventListener('pointercancel',()=>{overview.skyDrag=null;});
new ResizeObserver(()=>{if(overview.visible)overviewSkyPaint();}).observe(dome);
new IntersectionObserver(entries=>{overview.visible=entries[0].isIntersecting;if(overview.visible)overviewWake();else if(overview.raf!==null){cancelAnimationFrame(overview.raf);overview.raf=null;}}).observe(dome);
document.addEventListener('visibilitychange',()=>{if(!document.hidden)overviewWake();});
overviewSync();
