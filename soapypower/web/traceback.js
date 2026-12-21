'use strict';
const tracebackUI={id:null,timer:null,failures:0,sourceSha:null,origin:null,submitting:false,traces:[],tracesSession:null};
function tracebackJobMessage(text){$('traceback-job-status').textContent=text;}
function tracebackJobResult(job){const root=$('traceback-job-result');root.replaceChildren();if(job.report){const html=satEl('a','Open traceback report ↗');html.href=job.report;html.target='_blank';html.rel='noopener';const json=satEl('a','Download full evidence JSON');json.href=job.json;json.download='traceback.json';root.append(html,document.createTextNode(' · '),json);}}
async function pollTracebackJob(){clearTimeout(tracebackUI.timer);const id=tracebackUI.id;if(!id)return;try{const job=await request('/api/satellites/traceback-job?'+new URLSearchParams({id}));if(tracebackUI.id!==id)return;tracebackUI.failures=0;const active=['starting','running'].includes(job.state);$('traceback-cancel').disabled=!active||job.cancel_requested;$('traceback-retry').disabled=active;$('traceback-compare').disabled=active;$('traceback-gcat').disabled=active;tracebackJobMessage(`${job.action} · ${job.object} · ${job.state}${job.cancel_requested?' · cancellation requested':''}${job.error?' · '+job.error:''}`);tracebackJobResult(job);tracebackRanking(job);if(active)tracebackUI.timer=setTimeout(pollTracebackJob,1500);}catch(error){if(tracebackUI.id!==id)return;tracebackJobMessage('Traceback status unavailable: '+error.message);tracebackUI.timer=setTimeout(pollTracebackJob,Math.min(10000,1500*++tracebackUI.failures));}}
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
function tracebackOpen(norad,session){
  session=session||model.selected;
  if(session)$('traceback-session').value=session;
  if(norad!=null&&norad!==''){if(typeof traceSatellite==='function')traceSatellite(norad);else $('traceback-object').value=String(norad);}
  if(session)tracebackFindTraces(session);
}
