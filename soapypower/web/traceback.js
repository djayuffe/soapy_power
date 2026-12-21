'use strict';
const tracebackUI={id:null,timer:null,failures:0,sourceSha:null,origin:null,submitting:false,traces:[],tracesSession:null};
function tracebackJobMessage(text){$('traceback-job-status').textContent=text;}
function tracebackJobResult(job){const root=$('traceback-job-result');root.replaceChildren();if(job.report){const html=satEl('a','Open traceback report ↗');html.href=job.report;html.target='_blank';html.rel='noopener';const json=satEl('a','Download full evidence JSON');json.href=job.json;json.download='traceback.json';root.append(html,document.createTextNode(' · '),json);}}
async function pollTracebackJob(){clearTimeout(tracebackUI.timer);const id=tracebackUI.id;if(!id)return;try{const job=await request('/api/satellites/traceback-job?'+new URLSearchParams({id}));if(tracebackUI.id!==id)return;tracebackUI.failures=0;const active=['starting','running'].includes(job.state);$('traceback-cancel').disabled=!active||job.cancel_requested;$('traceback-retry').disabled=active;$('traceback-compare').disabled=active;$('traceback-gcat').disabled=active;tracebackJobMessage(`${job.action} · ${job.object} · ${job.state}${job.cancel_requested?' · cancellation requested':''}${job.error?' · '+job.error:''}`);tracebackJobResult(job);tracebackRanking(job);tracebackEvidence(job);if(active)tracebackUI.timer=setTimeout(pollTracebackJob,1500);}catch(error){if(tracebackUI.id!==id)return;tracebackJobMessage('Traceback status unavailable: '+error.message);tracebackUI.timer=setTimeout(pollTracebackJob,Math.min(10000,1500*++tracebackUI.failures));}}
async function startTracebackJob(payload){if(tracebackUI.submitting)return;tracebackUI.submitting=true;tracebackJobMessage('Submitting traceback job…');$('traceback-retry').disabled=true;$('traceback-compare').disabled=true;$('traceback-gcat').disabled=true;try{const job=await request('/api/satellites/traceback-job',payload);tracebackUI.id=job.id;try{sessionStorage.setItem('soapyTracebackJob',job.id);}catch{}await pollTracebackJob();}catch(error){tracebackJobMessage(error.message);$('traceback-compare').disabled=false;$('traceback-gcat').disabled=false;$('traceback-retry').disabled=!tracebackUI.id;}finally{tracebackUI.submitting=false;}}
$('traceback-gcat').onclick=()=>{const object=$('traceback-object').value.trim();if(!object){tracebackJobMessage('Enter a NORAD or COSPAR identifier first');return;}startTracebackJob({action:'refresh-gcat',object});};
$('traceback-compare').onclick=()=>{try{const object=$('traceback-object').value.trim(),session=$('traceback-session').value.trim()||model.selected;if(!object||!session)throw Error('Choose an object and the capture session');let trace=JSON.parse($('traceback-trace').value);if(!Array.isArray(trace))throw Error('Import a JSON array of [UTC Unix seconds, Hz] samples');$('traceback-reference').value='capture';const payload={action:'compare',object,session,trace,max_age_days:Number($('traceback-max-age').value)};if(tracebackUI.sourceSha)payload.source_sha256=tracebackUI.sourceSha;if(tracebackUI.origin)payload.trace_origin=tracebackUI.origin;startTracebackJob(payload);}catch(error){tracebackJobMessage(error.message);}};
$('traceback-cancel').onclick=async()=>{try{if(tracebackUI.id)await request('/api/satellites/traceback-cancel',{id:tracebackUI.id});await pollTracebackJob();}catch(error){tracebackJobMessage(error.message);}};
$('traceback-retry').onclick=()=>{if(tracebackUI.id)startTracebackJob({action:'retry',id:tracebackUI.id});};
$('traceback-trace').addEventListener('input',()=>{tracebackUI.sourceSha=null;tracebackUI.origin=null;});
$('traceback-trace-file').onchange=async event=>{try{const file=event.target.files[0];if(!file)return;if(file.size>3*1024*1024)throw Error('Trace file exceeds 3 MiB');const value=JSON.parse(await file.text()),points=Array.isArray(value)?value:value.points;if(!Array.isArray(points))throw Error('Expected points array or an exported observed trace');if(!Array.isArray(value)&&value.point_columns&&!['unix_s','t','utc_unix_s'].includes(value.point_columns[0]))throw Error('Trace must use absolute UTC Unix seconds');const trace=points.map(p=>{if(!Array.isArray(p)||p.length<2)throw Error('Invalid observed sample');return p.slice(0,2);});$('traceback-trace').value=JSON.stringify(trace);tracebackUI.sourceSha=Array.isArray(value)?null:value.source_sha256||value.source?.sha256||null;tracebackJobMessage(`Imported ${trace.length} observed samples; select their frozen capture session. Source association remains user supplied.`);}catch(error){tracebackUI.sourceSha=null;tracebackJobMessage(error.message);}};
$('traceback-reference').onchange=()=>{if($('traceback-reference').value==='capture'&&!$('traceback-session').value&&model.selected)$('traceback-session').value=model.selected;};
try{const id=sessionStorage.getItem('soapyTracebackJob');if(/^traceback-\d{8}-\d{6}-[a-f0-9]{8}$/.test(id||'')){tracebackUI.id=id;pollTracebackJob();}}catch{}

if(!tracebackUI.id)request('/api/satellites/traceback-job?id=active').then(job=>{if(!tracebackUI.id&&job.id){tracebackUI.id=job.id;pollTracebackJob();}}).catch(error=>tracebackJobMessage('Could not recover traceback status: '+error.message));

// ---- ranking summary of a finished comparison (descriptive fit quality, never an identity probability)
function tracebackRanking(job){
  const host=$('traceback-ranking');if(!host)return;host.replaceChildren();
  const r=job.ranking;if(job.state!=='finished'||!r)return;
  const lines=[`Ranking · ${r.eligible} eligible, ${r.rejected} rejected · ${r.separation}`];
  if(r.best_norad!=null)lines.push(`Lowest RMS: NORAD ${r.best_norad}${r.runner_up_ratio?` · runner-up NORAD ${r.runner_up_norad} at ${r.runner_up_ratio.toFixed(2)}× the RMS`:''}`);
  if(r.queried_rank)lines.push(`Queried object NORAD ${r.queried_norad} ranks ${r.queried_rank} of ${r.eligible}`);
  for(const [reason,count] of Object.entries(r.rejection_reasons||{}))lines.push(`Rejected ${count}: ${reason}`);
  lines.push(r.note||'');
  host.append(...lines.filter(Boolean).map(text=>satEl('p',text)));
}
// ---- observed traces already measured in the session's waterfalls
function tracebackNote(text){const el=$('traceback-observed-note');if(el)el.textContent=text;}
async function tracebackFindTraces(session){
  session=session||$('traceback-session').value.trim()||model.selected;
  if(!session){tracebackNote('Choose a session first.');return;}
  tracebackNote('Looking for measured traces…');
  try{
    const data=await request('/api/satellites/observed-traces?'+new URLSearchParams({session}));
    tracebackUI.traces=Array.isArray(data.traces)?data.traces:[];tracebackUI.tracesSession=session;
    const select=$('traceback-observed-select');select.replaceChildren();
    if(!tracebackUI.traces.length){select.append(new Option('No usable traces',''));}
    for(const t of tracebackUI.traces)select.append(new Option(`${t.label} · ${t.part?t.part+' · ':''}${t.samples} samples · ${t.span_s.toFixed(0)} s`,t.id));
    select.disabled=!tracebackUI.traces.length;$('traceback-observed-use').disabled=!tracebackUI.traces.length;
    tracebackNote(tracebackUI.traces.length?`${tracebackUI.traces.length} traces from ${session}${data.skipped?` · ${data.skipped} shorter than 30 s or incomplete were left out`:''}. Time precision ${tracebackUI.traces[0].time_precision_s} s.`:`No trace of 30 s or more in ${session}${data.skipped?` (${data.skipped} too short)`:''}. Generate the report again to publish the waterfalls.`);
  }catch(error){tracebackNote('Could not list traces: '+error.message);}
}
function tracebackUseTrace(){
  const t=tracebackUI.traces.find(x=>x.id===$('traceback-observed-select').value);if(!t)return;
  $('traceback-trace').value=JSON.stringify(t.points);
  tracebackUI.sourceSha=t.source_sha256||null;tracebackUI.origin=t.id;
  $('traceback-session').value=tracebackUI.tracesSession||model.selected||'';$('traceback-reference').value='capture';
  tracebackJobMessage(`Loaded ${t.samples} samples from ${t.band}${t.part?' · '+t.part:''}; the object's frozen reference is used. Origin recorded: ${t.id}.`);
}
$('traceback-observed-load').onclick=()=>tracebackFindTraces();
$('traceback-observed-use').onclick=tracebackUseTrace;
// Entry point for the Atlas and other views: trace one satellite against the selected session.
async function tracebackOpen(norad,session){
  session=session||model.selected;
  if(session)$('traceback-session').value=session;
  if(norad!=null&&norad!==''){if(typeof traceSatellite==='function')traceSatellite(norad);else $('traceback-object').value=String(norad);}
  if(!session)return;
  await tracebackFindTraces(session);
  // Automatic: an explicit trace action on a satellite runs the comparison on the longest measured trace.
  if(norad!=null&&norad!==''&&tracebackUI.traces.length&&!tracebackUI.id)tracebackAutoRun();
}
function tracebackLongest(){return tracebackUI.traces.slice().sort((a,b)=>b.span_s-a.span_s||b.samples-a.samples)[0];}
function tracebackAutoRun(){
  const best=tracebackLongest();if(!best)return;
  $('traceback-observed-select').value=best.id;tracebackUseTrace();
  if($('traceback-object').value.trim())$('traceback-compare').click();
}
// Automatic preparation: when the view opens for a session, list its traces and preselect the longest.
let tracebackAutoSession=null;
async function tracebackAuto(){
  const session=model.selected;
  if(!session||session===tracebackAutoSession||tracebackUI.submitting)return;
  tracebackAutoSession=session;
  if(!$('traceback-session').value)$('traceback-session').value=session;
  await tracebackFindTraces(session);
  const best=tracebackLongest();
  if(best&&!$('traceback-trace').value.trim()){$('traceback-observed-select').value=best.id;tracebackUseTrace();tracebackNote(`${tracebackUI.traces.length} measured traces found in ${session}; the longest (${best.label}, ${best.span_s.toFixed(0)} s) is loaded. Enter the NORAD or COSPAR id and compare.`);}
}

// ---- evidence: observed trace against the best candidate orbits, with a table so colour is never the only cue
const TB_COLORS=['#c2410c','#0369a1','#15803d'];
const tbFetched={};
async function tracebackEvidence(job){
  const host=$('traceback-evidence');if(!host)return;
  if(job.state!=='finished'||!job.json||!/^\/files\/[A-Za-z0-9_-]+\/analysis\/traceback\.json$/.test(job.json)){host.replaceChildren();return;}
  if(host.dataset.job===job.id)return;host.dataset.job=job.id;
  host.replaceChildren(satEl('p','Loading evidence…'));
  let doc;
  try{doc=tbFetched[job.id]||(tbFetched[job.id]=await request(job.json));}catch(error){host.replaceChildren(satEl('p','Could not load evidence: '+error.message));return;}
  const eligible=(doc.candidates||[]).filter(c=>c.eligible&&c.points).slice(0,3);
  const obs=(doc.observed_trace&&doc.observed_trace.points)||[];
  host.replaceChildren();
  if(!obs.length||!eligible.length){host.append(satEl('p','No eligible candidate orbit to plot.'));return;}
  const canvas=document.createElement('canvas');canvas.width=900;canvas.height=300;canvas.className='traceback-chart';
  canvas.setAttribute('role','img');canvas.setAttribute('aria-label','Observed Doppler trace against the lowest-RMS candidate orbits');
  host.append(satEl('h3','Observed trace against best candidates'),canvas);
  const style=getComputedStyle(document.body),ink=style.color||'#222',t0=obs[0][0];
  const all=[...obs.map(q=>q[1]),...eligible.flatMap(c=>c.points.predicted_hz)];
  let lo=Math.min(...all),hi=Math.max(...all);if(hi===lo){hi+=1;lo-=1;}
  const span=obs[obs.length-1][0]-t0||1,L=70,R=12,T=12,B=30,W=canvas.width-L-R,H=canvas.height-T-B;
  const X=t=>L+(t-t0)/span*W,Y=f=>T+(hi-f)/(hi-lo)*H;
  const g=canvas.getContext('2d');g.font='12px sans-serif';g.fillStyle=ink;g.strokeStyle=ink;g.globalAlpha=.35;g.strokeRect(L,T,W,H);g.globalAlpha=1;
  for(let i=0;i<=4;i++){const f=lo+(hi-lo)*i/4;g.fillText(((f-lo)>1e4?(f/1e6).toFixed(4)+' MHz':f.toFixed(0)+' Hz'),2,Y(f)+4);}
  g.fillText('time since first sample, s',L,canvas.height-8);g.fillText(span.toFixed(0)+' s',L+W-40,canvas.height-8);
  eligible.forEach((c,i)=>{g.strokeStyle=TB_COLORS[i];g.lineWidth=2;g.beginPath();c.points.t.forEach((t,k)=>{const x=X(t),y=Y(c.points.predicted_hz[k]);k?g.lineTo(x,y):g.moveTo(x,y);});g.stroke();});
  g.fillStyle=ink;for(const [t,f] of obs){g.beginPath();g.arc(X(t),Y(f),2.4,0,6.3);g.fill();}
  const table=document.createElement('table');table.className='traceback-table';
  table.innerHTML='<thead><tr><th>Line</th><th>NORAD</th><th>Rank</th><th>RMS Hz</th><th>× best</th><th>Fitted carrier Hz</th><th>TLE age d</th></tr></thead>';
  const body=document.createElement('tbody');
  const row=(cells)=>{const tr=document.createElement('tr');for(const c of cells){const td=document.createElement('td');td.textContent=c;tr.append(td);}body.append(tr);};
  row(['● dots','observed','',(obs.length)+' samples','','','']);
  eligible.forEach((c,i)=>{const swatch=['solid orange','solid blue','solid green'][i];row([swatch,String(c.norad),String(c.rank??i+1),c.rms_hz.toFixed(1),(c.rms_ratio_to_best??1).toFixed(2),c.fitted_carrier_hz.toFixed(0),c.element_check&&c.element_check.tle_age_days_at_scan_midpoint!=null?c.element_check.tle_age_days_at_scan_midpoint.toFixed(2):'']);});
  table.append(body);host.append(table,satEl('p',doc.interpretation||''));
  const actions=satEl('div');actions.className='actions';
  const best=eligible[0];
  const open=satEl('button','Open best candidate in Doppler studio');open.type='button';
  open.onclick=()=>{if(typeof atlasFxOpenGeoqfh==='function')atlasFxOpenGeoqfh('doppler',best.norad);};
  const csv=satEl('button','Download residuals CSV');csv.type='button';
  csv.onclick=()=>{const rows=['norad,unix_s,measured_hz,predicted_hz,residual_hz,elevation_deg'];for(const c of eligible)c.points.t.forEach((t,k)=>rows.push([c.norad,t,c.points.measured_hz[k],c.points.predicted_hz[k],c.points.residual_hz[k],c.points.elevation_deg[k]].join(',')));const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([rows.join('\n')],{type:'text/csv'}));a.download='traceback-residuals.csv';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),2000);};
  actions.append(open,csv);host.append(actions);
}

// Entry from the Waterfall view: open traceback with the traces of the band on screen.
async function tracebackFromWaterfall(session,pageName){
  setConsoleView('satellites');
  $('traceback-session').value=session;$('traceback-reference').value='capture';
  await tracebackFindTraces(session);
  const select=$('traceback-observed-select');
  const match=tracebackUI.traces.find(t=>pageName&&t.page&&t.page.endsWith(pageName));
  if(match){select.value=match.id;tracebackUseTrace();}
  requestAnimationFrame(()=>$('traceback-title')?.scrollIntoView({block:'start'}));
}
