'use strict';
// Satellite traceback: submit and follow file-only comparison jobs, pick traces the session has already measured, and
// show the finished evidence (offsets, residuals, sky geometry). Fit quality is descriptive, never an identity probability.

const tracebackUI={id:null,timer:null,failures:0,sourceSha:null,origin:null,submitting:false,active:false,
  traces:[],tracesSession:null,autoText:null,autoSession:null,request:0,evidence:null};
const TB_COLORS=['#3987e5','#d95926','#199e70'];
const TB_INK={bg:'#121a23',grid:'#2a3747',frame:'#344251',text:'#8b9bad',label:'#dbe5ee'};

function tracebackJobMessage(text){$('traceback-job-status').textContent=text;}
function tracebackNote(text){const el=$('traceback-observed-note');if(el)el.textContent=text;}
function tracebackReveal(){const box=$('traceback-compare')?.closest?.('details');if(box)box.open=true;}

// ---------------------------------------------------------------------------------------------- jobs
function tracebackJobResult(job){
  const root=$('traceback-job-result');root.replaceChildren();
  if(!job.report)return;
  const html=satEl('a','Open traceback report ↗');html.href=job.report;html.target='_blank';html.rel='noopener';
  const json=satEl('a','Download full evidence JSON');json.href=job.json;json.download='traceback.json';
  root.append(html,document.createTextNode(' · '),json);
}
async function pollTracebackJob(){
  clearTimeout(tracebackUI.timer);const id=tracebackUI.id;if(!id)return;
  try{
    const job=await request('/api/satellites/traceback-job?'+new URLSearchParams({id}));
    if(tracebackUI.id!==id)return;
    tracebackUI.failures=0;
    const active=['starting','running'].includes(job.state);tracebackUI.active=active;
    $('traceback-cancel').disabled=!active||job.cancel_requested;
    for(const button of ['traceback-retry','traceback-compare','traceback-gcat'])$(button).disabled=active;
    tracebackJobMessage(`${job.action} · ${job.object} · ${job.state}${job.cancel_requested?' · cancellation requested':''}${job.error?' · '+job.error:''}`);
    tracebackJobResult(job);tracebackRanking(job);tracebackOutside(job);tracebackEvidence(job);
    if(active)tracebackUI.timer=setTimeout(pollTracebackJob,1500);
  }catch(error){
    if(tracebackUI.id!==id)return;
    tracebackJobMessage('Traceback status unavailable: '+error.message);
    tracebackUI.timer=setTimeout(pollTracebackJob,Math.min(10000,1500*++tracebackUI.failures));
  }
}
async function startTracebackJob(payload){
  if(tracebackUI.submitting)return;
  tracebackUI.submitting=true;tracebackJobMessage('Submitting traceback job…');
  for(const button of ['traceback-retry','traceback-compare','traceback-gcat'])$(button).disabled=true;
  try{
    const job=await request('/api/satellites/traceback-job',payload);
    tracebackUI.id=job.id;
    try{sessionStorage.setItem('soapyTracebackJob',job.id);}catch{/* optional */}
    await pollTracebackJob();
  }catch(error){
    tracebackJobMessage(error.message);
    $('traceback-compare').disabled=false;$('traceback-gcat').disabled=false;$('traceback-retry').disabled=!tracebackUI.id;
  }finally{tracebackUI.submitting=false;}
}
$('traceback-gcat').onclick=()=>{
  const object=$('traceback-object').value.trim();
  if(!object){tracebackJobMessage('Enter a NORAD or COSPAR identifier first');return;}
  startTracebackJob({action:'refresh-gcat',object});
};
$('traceback-compare').onclick=()=>{
  try{
    const object=$('traceback-object').value.trim(),session=$('traceback-session').value.trim()||model.selected;
    if(!object||!session)throw Error('Choose an object and the capture session');
    let trace;
    try{trace=JSON.parse($('traceback-trace').value);}catch{trace=null;}
    if(!Array.isArray(trace))throw Error('Import a JSON array of [UTC Unix seconds, Hz] samples');
    $('traceback-reference').value='capture';
    const payload={action:'compare',object,session,trace,max_age_days:Number($('traceback-max-age').value),receptions:$('traceback-receptions').checked};
    if(tracebackUI.sourceSha)payload.source_sha256=tracebackUI.sourceSha;
    if(tracebackUI.origin&&tracebackUI.tracesSession===session)payload.trace_origin=tracebackUI.origin;
    startTracebackJob(payload);
  }catch(error){tracebackJobMessage(error.message);}
};
$('traceback-cancel').onclick=async()=>{
  try{if(tracebackUI.id)await request('/api/satellites/traceback-cancel',{id:tracebackUI.id});await pollTracebackJob();}
  catch(error){tracebackJobMessage(error.message);}
};
$('traceback-retry').onclick=()=>{if(tracebackUI.id)startTracebackJob({action:'retry',id:tracebackUI.id});};
$('traceback-trace').addEventListener('input',()=>{tracebackUI.sourceSha=null;tracebackUI.origin=null;tracebackUI.autoText=null;});
$('traceback-trace-file').onchange=async event=>{
  try{
    const file=event.target.files[0];if(!file)return;
    if(file.size>3*1024*1024)throw Error('Trace file exceeds 3 MiB');
    const value=JSON.parse(await file.text()),points=Array.isArray(value)?value:value.points;
    if(!Array.isArray(points))throw Error('Expected points array or an exported observed trace');
    if(!Array.isArray(value)&&value.point_columns&&!['unix_s','t','utc_unix_s'].includes(value.point_columns[0]))throw Error('Trace must use absolute UTC Unix seconds');
    const trace=points.map(p=>{if(!Array.isArray(p)||p.length<2)throw Error('Invalid observed sample');return p.slice(0,2);});
    $('traceback-trace').value=JSON.stringify(trace);
    // an imported file replaces a picked session trace, so that trace's origin no longer applies
    tracebackUI.origin=null;tracebackUI.autoText=null;
    tracebackUI.sourceSha=Array.isArray(value)?null:value.source_sha256||value.source?.sha256||null;
    tracebackJobMessage(`Imported ${trace.length} observed samples; select their frozen capture session. Source association remains user supplied.`);
  }catch(error){tracebackUI.sourceSha=null;tracebackJobMessage(error.message);}
};
$('traceback-reference').onchange=()=>{if($('traceback-reference').value==='capture'&&!$('traceback-session').value&&model.selected)$('traceback-session').value=model.selected;};

// ---------------------------------------------------------------------------------------------- ranking summary
function tracebackRanking(job){
  const host=$('traceback-ranking');if(!host)return;host.replaceChildren();
  const r=job.ranking;if(job.state!=='finished'||!r)return;
  const end=job.conclusion,box=satEl('section');box.className='finding';box.dataset.level=end?.level||'none';
  if(end){
    const list=satEl('ul');for(const reason of end.reasons||[])list.append(satEl('li',reason));
    box.append(satEl('strong',end.headline),list);
  }else box.append(satEl('strong',r.best_norad!=null?`Lowest error: NORAD ${r.best_norad} · ${r.separation}`:'No eligible orbit'));
  const notes=[`${r.eligible} orbits tested, ${r.rejected} not testable`];
  if(r.queried_rank&&r.queried_rank>1)notes.push(`the queried object, NORAD ${r.queried_norad}, ranks ${r.queried_rank}`);
  else if(r.queried_norad!=null&&!r.queried_rank)notes.push(`the queried object, NORAD ${r.queried_norad}, was not testable`);
  notes.push(job.trace_verified?'trace verified against the capture':'trace source is user supplied','fit quality, not identity');
  const foot=satEl('p',notes.join(' · '));foot.className='subtle';box.append(foot);host.append(box);
}

function tracebackOutside(job){
  const box=$('traceback-ranking')?.querySelector('.finding'),data=job.outside;if(!box||!data)return;
  const lines=[];
  for(const r of data.receptions||[]){
    let text=r.heard+r.not_heard?`NORAD ${r.norad}: ${r.complete?'':'at least '}${r.heard} receptions rated good by ${r.stations} other stations within ${r.window_days} days, ${r.not_heard} heard nothing`:`NORAD ${r.norad}: no other station reported within ${r.window_days} days`;
    if(finite(r.offset_ppm)&&Math.abs(r.offset_ppm)<=100)text+=`; carrier ${r.offset_ppm>=0?'+':''}${r.offset_ppm.toFixed(1)} ppm from their frequency`;
    lines.push(text);
  }
  const check=data.element_check,sky=data.conditions;
  if(check)lines.push(`With elements ${Math.abs(check.age_days).toFixed(2)} days from the capture: ${check.rms_hz.toFixed(1)} Hz RMS, against ${check.frozen_rms_hz.toFixed(1)} Hz with the frozen set`);
  if(sky)lines.push(`Kp up to ${sky.kp_max.toFixed(1)} during the capture${sky.storm?'; geomagnetic storm in the three days up to it':''}`);
  for(const note of data.fetch_notes||[])lines.push('Not fetched: '+note);
  if(!lines.length)return;
  const list=satEl('ul');for(const line of lines)list.append(satEl('li',line));
  const title=satEl('p','Outside this capture');title.className='subtle';box.append(title,list);
}

// ---------------------------------------------------------------------------------------------- measured traces
function tracebackLongest(traces=tracebackUI.traces){return traces.slice().sort((a,b)=>b.span_s-a.span_s||b.samples-a.samples)[0];}
// The trace a satellite's own detections fall on (time inside the trace, frequency close to it); null when none does.
function tracebackMatchTrace(traces,detections){
  let best=null,score=0;
  for(const trace of traces){
    const points=trace.points||[];let n=0;
    if(points.length<2)continue;
    for(const d of detections||[]){
      if(!finite(d.t)||!finite(d.f_hz)||d.t<points[0][0]-30||d.t>points.at(-1)[0]+30)continue;
      const near=points.reduce((a,b)=>Math.abs(b[0]-d.t)<Math.abs(a[0]-d.t)?b:a);
      if(Math.abs(near[1]-d.f_hz)<1500)n++;
    }
    if(n>score){score=n;best=trace;}
  }
  return best;
}
async function tracebackFindTraces(session){
  session=session||$('traceback-session').value.trim()||model.selected;
  if(!session){tracebackNote('Choose a session first.');return false;}
  const turn=++tracebackUI.request;
  tracebackNote('Looking for measured traces…');
  try{
    const data=await request('/api/satellites/observed-traces?'+new URLSearchParams({session}));
    if(turn!==tracebackUI.request)return false;  // a newer request owns the picker
    tracebackUI.traces=Array.isArray(data.traces)?data.traces:[];tracebackUI.tracesSession=session;
    const traces=tracebackUI.traces,select=$('traceback-observed-select');select.replaceChildren();
    if(!traces.length)select.append(new Option('No usable traces',''));
    for(const t of traces)select.append(new Option(`${t.label} · ${t.part?t.part+' · ':''}${t.samples} samples · ${t.span_s.toFixed(0)} s`,t.id));
    select.disabled=!traces.length;$('traceback-observed-use').disabled=!traces.length;
    const left=data.skipped?` · ${data.skipped} too short or incomplete left out`:'';
    tracebackNote(traces.length?`${traces.length} trace${traces.length===1?'':'s'} from ${session}${left}. Time precision ${Math.max(...traces.map(t=>t.time_precision_s))} s.`
      :`No trace of 30 s or more in ${session}${left}. Reports made before the Waterfall view need to be generated again.`);
    return true;
  }catch(error){if(turn===tracebackUI.request)tracebackNote('Could not list traces: '+error.message);return false;}
}
function tracebackUseTrace(){
  const t=tracebackUI.traces.find(x=>x.id===$('traceback-observed-select').value);if(!t)return;
  $('traceback-trace').value=tracebackUI.autoText=JSON.stringify(t.points);
  tracebackUI.sourceSha=null;tracebackUI.origin=t.id;  // the server checks the samples against this origin itself
  $('traceback-session').value=tracebackUI.tracesSession||model.selected||'';$('traceback-reference').value='capture';
  tracebackJobMessage(`Loaded ${t.samples} samples from ${t.band}${t.part?' · '+t.part:''}. Origin: ${t.id}.`);
}
$('traceback-observed-load').onclick=()=>tracebackFindTraces();
$('traceback-observed-use').onclick=tracebackUseTrace;

// Entry point for the Atlas: trace one satellite against the selected session, on the trace its detections fall on.
async function tracebackOpen(norad,session,detections=[]){
  session=session||model.selected;tracebackReveal();
  if(session){$('traceback-session').value=session;$('traceback-reference').value='capture';tracebackUI.autoSession=session;}
  const chosen=norad!=null&&norad!=='';
  if(chosen)traceSatellite(norad);
  if(!session||!await tracebackFindTraces(session)||!tracebackUI.traces.length)return;
  const own=tracebackMatchTrace(tracebackUI.traces,detections),trace=own||tracebackLongest();
  $('traceback-observed-select').value=trace.id;tracebackUseTrace();
  if(!chosen)return;
  if(!own&&detections.length){tracebackNote(`No measured trace lies on this satellite's detections. The longest one (${trace.label}) is loaded; compare it only if you mean to.`);return;}
  if(tracebackUI.active||tracebackUI.submitting){tracebackNote('A comparison is already running. The trace is loaded; compare when it ends.');return;}
  $('traceback-compare').click();
}
// Automatic preparation: opening the view for a session loads its longest trace unless the user has typed their own.
async function tracebackAuto(){
  const session=model.selected;
  if(!session||session===tracebackUI.autoSession||tracebackUI.submitting)return;
  const previous=tracebackUI.autoSession,field=$('traceback-session'),own=$('traceback-trace').value.trim();
  tracebackUI.autoSession=session;
  if(own&&own!==tracebackUI.autoText)return;
  if(!field.value||field.value===previous)field.value=session;
  if(!await tracebackFindTraces(session))return;
  const best=tracebackLongest();
  if(best){$('traceback-observed-select').value=best.id;tracebackUseTrace();}
  else if(own){$('traceback-trace').value='';tracebackUI.origin=tracebackUI.autoText=null;}
}
// Entry point for the Waterfall view: the trace of the band on screen.
async function tracebackFromWaterfall(session,pageURL){
  setConsoleView('satellites');tracebackReveal();
  tracebackUI.autoSession=session;$('traceback-session').value=session;$('traceback-reference').value='capture';
  if(await tracebackFindTraces(session)){
    const match=tracebackLongest(tracebackUI.traces.filter(t=>t.page===pageURL));
    if(match){$('traceback-observed-select').value=match.id;tracebackUseTrace();}
    else if(tracebackUI.traces.length)tracebackNote('This band has no usable trace. Other bands in the session do; pick one from the list.');
  }
  requestAnimationFrame(()=>$('traceback-title')?.scrollIntoView({block:'start'}));
}

// Entry point for the all-sessions view: one named trace of one session.
async function tracebackFromMeta(session,id,norad){
  // select it in the console too: the automatic trace search follows the selected session and would replace this one
  if(session!==model.selected){model.awaiting=null;selectSession(session);renderSessions();refresh();}
  setConsoleView('satellites');tracebackReveal();
  tracebackUI.autoSession=session;$('traceback-session').value=session;$('traceback-reference').value='capture';
  if(norad!=null)$('traceback-object').value=String(norad);
  if(await tracebackFindTraces(session)){
    const match=tracebackUI.traces.find(t=>t.id===id);
    if(match){$('traceback-observed-select').value=match.id;tracebackUseTrace();if(norad!=null&&!tracebackUI.active)$('traceback-compare').click();}
    else tracebackNote('That trace is no longer in the session. Its report was probably made again; update the all-sessions view.');
  }
  requestAnimationFrame(()=>$('traceback-title')?.scrollIntoView({block:'start'}));
}

// ---------------------------------------------------------------------------------------------- evidence
function tracebackCanvas(canvas){
  const box=canvas.getBoundingClientRect(),dpr=Math.min(3,window.devicePixelRatio||1);
  if(!box.width||!box.height)return null;
  const W=Math.round(box.width*dpr),H=Math.round(box.height*dpr);
  if(canvas.width!==W||canvas.height!==H){canvas.width=W;canvas.height=H;}
  const g=canvas.getContext('2d');g.setTransform(dpr,0,0,dpr,0,0);
  g.fillStyle=TB_INK.bg;g.fillRect(0,0,box.width,box.height);g.font='11px ui-monospace,monospace';g.lineWidth=1;
  return {g,w:box.width,h:box.height};
}
function tracebackTicks(lo,hi,n=4){
  const raw=(hi-lo)/n||1,e=10**Math.floor(Math.log10(raw)),step=[1,2,5,10].map(m=>m*e).find(s=>s>=raw),out=[];
  for(let v=Math.ceil(lo/step)*step;v<=hi+step*1e-6;v+=step)out.push(Math.abs(v)<step*1e-6?0:v);
  return out;
}
// comparison (doppler_comparison of traceback.json) → what the plots need; null when no orbit was eligible
function tracebackPlotData(comparison){
  const shown=(comparison?.candidates||[]).filter(c=>c.eligible&&c.points?.t?.length).slice(0,TB_COLORS.length);
  const observed=comparison?.observed_trace?.points||[];
  if(!shown.length||observed.length<2)return null;
  const reference=shown[0].fitted_carrier_hz,t0=observed[0][0];
  return {reference,t0,sigma:comparison.measurement?.point_scatter_hz||null,span:observed.at(-1)[0]-t0,observed:observed.map(([t,f])=>[t-t0,f-reference]),
    shown:shown.map((c,i)=>({norad:c.norad,rms:c.rms_hz,color:TB_COLORS[i],t:c.points.t.map(t=>t-t0),
      offset:c.points.predicted_hz.map(f=>f-reference),residual:c.points.residual_hz,az:c.points.azimuth_deg,el:c.points.elevation_deg}))};
}
function tracebackDrawPlot(canvas,data,hover=null){
  const plot=tracebackCanvas(canvas);if(!plot)return;
  const {g,w,h}=plot,L=62,R=12,top=22,gap=40,foot=26,room=h-top-gap-foot,h1=room*.6,h2=room*.4;
  const X=t=>L+t/data.span*(w-L-R);
  const panel=(y0,height,values,title)=>{
    let lo=Math.min(...values.map(v=>v.lo)),hi=Math.max(...values.map(v=>v.hi));const pad=(hi-lo)*.08||1;lo-=pad;hi+=pad;
    const Y=v=>y0+(hi-v)/(hi-lo)*height;
    g.textAlign='right';g.textBaseline='middle';
    for(const v of tracebackTicks(lo,hi,height>120?4:3)){g.strokeStyle=v===0?TB_INK.frame:TB_INK.grid;g.beginPath();g.moveTo(L,Y(v));g.lineTo(w-R,Y(v));g.stroke();g.fillStyle=TB_INK.text;g.fillText(format(v,Math.abs(hi-lo)<5?1:0),L-7,Y(v));}
    g.strokeStyle=TB_INK.frame;g.strokeRect(L,y0,w-L-R,height);
    g.textAlign='left';g.fillStyle=TB_INK.label;g.fillText(title,L,y0-11);
    return Y;
  };
  const range=list=>({lo:list.reduce((a,b)=>Math.min(a,b),Infinity),hi:list.reduce((a,b)=>Math.max(a,b),-Infinity)});
  const Y1=panel(top,h1,[range(data.observed.map(p=>p[1])),...data.shown.map(c=>range(c.offset))],'Offset from the best-fit carrier, Hz');
  const Y2=panel(top+h1+gap,h2,data.shown.map(c=>range(c.residual)),data.sigma?'Observed − predicted, Hz · band: ±2σ of the trace itself':'Observed − predicted, Hz');
  if(data.sigma){const a=Math.max(top+h1+gap,Y2(2*data.sigma)),b=Math.min(top+h1+gap+h2,Y2(-2*data.sigma));g.fillStyle='rgba(219,229,238,.12)';g.fillRect(L,a,w-L-R,Math.max(1,b-a));}
  const line=(c,values,Y,width)=>{g.strokeStyle=c.color;g.lineWidth=width;g.beginPath();c.t.forEach((t,i)=>i?g.lineTo(X(t),Y(values[i])):g.moveTo(X(t),Y(values[i])));g.stroke();g.lineWidth=1;};
  for(const c of [...data.shown].reverse()){line(c,c.offset,Y1,2);line(c,c.residual,Y2,2);}
  g.fillStyle=TB_INK.label;for(const [t,f] of data.observed){g.beginPath();g.arc(X(t),Y1(f),2.6,0,Math.PI*2);g.fill();}
  g.textAlign='center';g.fillStyle=TB_INK.text;
  for(const t of tracebackTicks(0,data.span,Math.max(3,Math.floor(w/110))))g.fillText(`${format(t,0)} s`,Math.min(w-R-14,X(t)),h-foot/2);
  if(hover===null)return;
  g.strokeStyle='rgba(219,229,238,.45)';g.beginPath();g.moveTo(X(data.observed[hover][0]),top);g.lineTo(X(data.observed[hover][0]),h-foot);g.stroke();
  const mark=(x,y,color)=>{g.fillStyle=color;g.strokeStyle=TB_INK.bg;g.lineWidth=2;g.beginPath();g.arc(x,y,4.5,0,Math.PI*2);g.fill();g.stroke();g.lineWidth=1;};
  for(const c of data.shown){mark(X(c.t[hover]),Y1(c.offset[hover]),c.color);mark(X(c.t[hover]),Y2(c.residual[hover]),c.color);}
}
function tracebackDrawSky(canvas,data,hover=null){
  const plot=tracebackCanvas(canvas);if(!plot)return;
  const {g,w,h}=plot,cx=w/2,cy=h/2,r=Math.min(w,h)/2-22;
  g.strokeStyle=TB_INK.frame;g.textAlign='center';g.textBaseline='middle';
  for(const el of [0,30,60]){g.beginPath();g.arc(cx,cy,r*(90-el)/90,0,Math.PI*2);g.stroke();if(el){g.fillStyle=TB_INK.text;g.fillText(el+'°',cx+14,cy-r*(90-el)/90+9);}}
  g.beginPath();g.moveTo(cx-r,cy);g.lineTo(cx+r,cy);g.moveTo(cx,cy-r);g.lineTo(cx,cy+r);g.stroke();
  g.fillStyle=TB_INK.label;for(const [s,a] of [['N',0],['E',90],['S',180],['W',270]]){const p=skyProjection(a,0,cx,cy,r+12);g.fillText(s,p.x,p.y);}
  for(const c of [...data.shown].reverse()){
    const at=i=>skyProjection(c.az[i],c.el[i],cx,cy,r);
    g.strokeStyle=c.color;g.lineWidth=2.2;g.beginPath();c.t.forEach((_,i)=>{const p=at(i);if(!p)return;i?g.lineTo(p.x,p.y):g.moveTo(p.x,p.y);});g.stroke();g.lineWidth=1;
    const p=at(hover??c.t.length-1);if(p){g.fillStyle=c.color;g.beginPath();g.arc(p.x,p.y,hover===null?3.5:5,0,Math.PI*2);g.fill();}
  }
}
function tracebackEvidenceTable(comparison){
  const table=document.createElement('table'),head=table.createTHead().insertRow(),body=table.createTBody();
  table.className='traceback-table';
  for(const text of ['','Orbit','RMS Hz','× best','vs scatter','First place','Best timing','Carrier MHz','vs listed','Elements, days']){const th=document.createElement('th');th.textContent=text;head.append(th);}
  const eligible=(comparison.candidates||[]).filter(c=>c.eligible);
  eligible.slice(0,20).forEach((c,i)=>{
    const row=body.insertRow(),key=document.createElement('i');key.className='traceback-key';
    if(TB_COLORS[i])key.style.background=TB_COLORS[i];
    row.insertCell().append(key);
    const link=satEl('button',`${c.norad}${c.name?' '+c.name:''}${c.norad===comparison.ranking?.queried_norad?' · queried':''}`);link.type='button';link.className='link-button';link.title='Read this object’s dossier';link.onclick=()=>traceSatellite(c.norad);
    row.insertCell().append(link);
    const age=c.element_check?.tle_age_days_at_scan_midpoint;
    const shift=c.timing,listed=c.catalogue_carrier;
    for(const text of [c.rms_hz.toFixed(1),finite(c.rms_ratio_to_best)?c.rms_ratio_to_best.toFixed(2):'—',finite(c.rms_over_scatter)?c.rms_over_scatter.toFixed(1)+'×':'—',
      finite(c.first_place_share)?Math.round(c.first_place_share*100)+' %':'—',!shift?'—':shift.constrained?`${shift.offset_s>=0?'+':'−'}${Math.abs(shift.offset_s).toFixed(1)} ± ${shift.sigma_s.toFixed(1)} s`:'not separable',
      (c.fitted_carrier_hz/1e6).toFixed(6),!listed?'none listed':Math.abs(listed.offset_ppm)<=100?`${listed.offset_ppm>=0?'+':'−'}${Math.abs(listed.offset_ppm).toFixed(1)} ppm`:'other channel',finite(age)?age.toFixed(2):'—'])row.insertCell().textContent=text;
  });
  return table;
}
async function tracebackEvidence(job){
  const host=$('traceback-evidence');if(!host)return;
  const ready=job.state==='finished'&&job.action==='compare'&&/^\/files\/[A-Za-z0-9_-]+\/analysis\/traceback\.json$/.test(job.json||'');
  if(!ready){delete host.dataset.job;tracebackUI.evidence=null;host.replaceChildren();return;}
  if(host.dataset.job===job.id)return;
  host.dataset.job=job.id;host.replaceChildren(satEl('p','Loading evidence…'));
  let comparison;
  try{comparison=(await request(job.json)).doppler_comparison;}
  catch(error){if(host.dataset.job===job.id){delete host.dataset.job;host.replaceChildren(satEl('p','Could not load evidence: '+error.message));}return;}
  if(host.dataset.job!==job.id)return;
  const data=tracebackPlotData(comparison);host.replaceChildren();
  if(!data){host.append(satEl('p','No eligible candidate orbit to plot. The rejection reasons are listed above.'));return;}
  const canvas=document.createElement('canvas'),sky=document.createElement('canvas'),charts=satEl('div'),readout=satEl('p');
  canvas.className='traceback-chart';sky.className='traceback-sky';charts.className='traceback-charts';readout.className='traceback-readout';
  canvas.tabIndex=0;canvas.setAttribute('role','img');sky.setAttribute('role','img');
  canvas.setAttribute('aria-label','Observed Doppler trace (dots) and residuals for the lowest-RMS candidate orbits (lines). Arrow keys step through samples; the table below holds the fit values.');
  sky.setAttribute('aria-label','Predicted sky track of the same candidate orbits during the trace');
  charts.append(canvas,sky);
  const summary='Dots: observed. Lines: candidate orbits, coloured as in the table. Hover or use the arrow keys for values.';
  let hover=null;
  const draw=()=>{
    tracebackDrawPlot(canvas,data,hover);tracebackDrawSky(sky,data,hover);
    readout.textContent=hover===null?summary:`${new Date((data.t0+data.observed[hover][0])*1000).toISOString().slice(11,19)} UTC · observed ${format(data.observed[hover][1],0)} Hz · residual `
      +data.shown.map(c=>`${c.norad}: ${format(c.residual[hover],1)} Hz at ${format(c.el[hover],0)}°`).join(' · ');
  };
  canvas.addEventListener('pointermove',event=>{
    const box=canvas.getBoundingClientRect(),t=(event.clientX-box.left-62)/(box.width-74)*data.span;let best=0;
    data.observed.forEach((p,i)=>{if(Math.abs(p[0]-t)<Math.abs(data.observed[best][0]-t))best=i;});hover=best;draw();
  });
  canvas.addEventListener('pointerleave',()=>{hover=null;draw();});
  canvas.addEventListener('keydown',event=>{
    const step={ArrowLeft:-1,ArrowRight:1}[event.key];
    if(step){event.preventDefault();hover=Math.max(0,Math.min(data.observed.length-1,(hover??(step>0?-1:data.observed.length))+step));draw();}
    else if(event.key==='Escape'){hover=null;draw();}
  });
  const actions=satEl('div'),best=comparison.candidates.find(c=>c.eligible),open=satEl('button','Overlay on this pass in Doppler studio'),csv=satEl('button','Download residuals CSV');
  actions.className='actions';open.type=csv.type='button';
  open.onclick=()=>atlasFxOpenGeoqfh('doppler',best.norad,{carrier_hz:best.fitted_carrier_hz,points:comparison.observed_trace.points,
    elements:best.elements?{name:best.elements.name,l1:best.elements.l1,l2:best.elements.l2}:null});
  csv.onclick=()=>{
    const rows=['norad,unix_s,measured_hz,predicted_hz,residual_hz,azimuth_deg,elevation_deg'];
    for(const c of comparison.candidates)if(c.points)c.points.t.forEach((t,k)=>rows.push([c.norad,t,c.points.measured_hz[k],c.points.predicted_hz[k],c.points.residual_hz[k],c.points.azimuth_deg[k],c.points.elevation_deg[k]].join(',')));
    const a=document.createElement('a'),url=URL.createObjectURL(new Blob([rows.join('\n')+'\n'],{type:'text/csv'}));a.href=url;a.download='traceback-residuals.csv';a.click();setTimeout(()=>URL.revokeObjectURL(url),2000);
  };
  actions.append(open,csv);
  host.append(satEl('h3','Observed trace against the best candidates'),charts,readout,(()=>{const wrap=satEl('div');wrap.className='table-scroll';wrap.append(tracebackEvidenceTable(comparison));return wrap;})(),actions);
  tracebackUI.evidence={data,draw};
  if(typeof ResizeObserver==='function')new ResizeObserver(draw).observe(canvas);
  draw();
}

// ---------------------------------------------------------------------------------------------- start
try{
  const id=sessionStorage.getItem('soapyTracebackJob');
  if(/^traceback-\d{8}-\d{6}-[a-f0-9]{8}$/.test(id||'')){tracebackUI.id=id;pollTracebackJob();}
}catch{/* storage blocked */}
if(!tracebackUI.id)request('/api/satellites/traceback-job?id=active').then(job=>{if(!tracebackUI.id&&job.id){tracebackUI.id=job.id;pollTracebackJob();}}).catch(error=>tracebackJobMessage('Could not recover traceback status: '+error.message));
