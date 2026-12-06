'use strict';

// Diagnostics contain bounded execution metadata, never request bodies or observer coordinates.
const diagnostics = {controller:null,loading:false,last:0,session:null,snapshot:null};
function diagnosticsRows(events,issuesOnly) {
  return events.filter(event=>!issuesOnly||event.status>=400||event.disconnected||event.elapsed_ms>=1000);
}
function diagnosticsRender(reply) {
  diagnostics.snapshot=reply;
  put('diagnostics-counters',`${reply.requests} requests · ${reply.errors} HTTP errors · ${reply.disconnected} disconnected · ${reply.retained}/${reply.capacity} retained`);
  put('diagnostics-scope',reply.scope);
  const root=$('diagnostics-events');root.replaceChildren();
  const events=diagnosticsRows(reply.events||[],$('diagnostics-issues').checked);
  for(const event of events){
    const row=document.createElement('tr');
    for(const text of [event.utc?.replace('T',' ').slice(0,23)+' UTC',event.method+' '+event.route,
      String(event.status)+(event.disconnected?' · disconnected':''),event.elapsed_ms+' ms',event.trace_id||'—',event.job_id||event.operation_id||'—']){
      const cell=document.createElement('td');cell.textContent=text;row.append(cell);
    }
    row.className=event.status>=400||event.disconnected?'diagnostic-error':event.elapsed_ms>=1000?'diagnostic-slow':'';
    root.append(row);
  }
  if(!events.length){const row=document.createElement('tr'),cell=document.createElement('td');cell.colSpan=6;cell.textContent='No matching requests in the recent window.';row.append(cell);root.append(row);}
  const report=reply.report;
  put('diagnostics-report',!report?'No session selected':report.status==='unavailable'?'Selected session has no published report manifest':
    JSON.stringify(report,null,2));
  put('diagnostics-status','Updated '+new Date().toISOString().replace('T',' ').slice(0,19)+' UTC');
}
function diagnosticsCancel(){diagnostics.controller?.abort();diagnostics.controller=null;diagnostics.loading=false;}
async function diagnosticsSync(force=false) {
  if(!$('diagnostics-dialog').open||document.hidden)return;
  if(diagnostics.loading||!force&&!$('diagnostics-live').checked)return;
  if(!force&&diagnostics.session===model.selected&&Date.now()-diagnostics.last<5000)return;
  diagnostics.controller?.abort();const controller=new AbortController();diagnostics.controller=controller;diagnostics.loading=true;
  const session=model.selected;put('diagnostics-status','Reading execution diagnostics…');
  try{
    const reply=await request('/api/diagnostics?limit=256'+(session?'&session='+encodeURIComponent(session):''),null,true,controller.signal);
    if(controller.signal.aborted||!$('diagnostics-dialog').open||session!==model.selected)return;
    diagnostics.session=session;diagnostics.last=Date.now();diagnosticsRender(reply);
  }catch(error){if(error.name!=='AbortError'&&!controller.signal.aborted&&$('diagnostics-dialog').open&&session===model.selected)put('diagnostics-status',error.message);}
  finally{if(diagnostics.controller===controller){diagnostics.loading=false;diagnostics.controller=null;}}
}
$('diagnostics-open').onclick=()=>{$('diagnostics-dialog').showModal();diagnosticsSync(true);};
$('diagnostics-close').onclick=()=>$('diagnostics-dialog').close();
$('diagnostics-dialog').addEventListener('close',diagnosticsCancel);
$('diagnostics-live').onchange=()=>{if($('diagnostics-live').checked)diagnosticsSync(true);else{diagnosticsCancel();put('diagnostics-status','Live updates paused; Refresh reads one snapshot.');}};
$('diagnostics-refresh').onclick=()=>diagnosticsSync(true);
$('diagnostics-issues').onchange=()=>{if(diagnostics.snapshot)diagnosticsRender(diagnostics.snapshot);};
$('diagnostics-copy').onclick=async()=>{
  if(!diagnostics.snapshot)return;
  const snapshot={...diagnostics.snapshot,event_filter:$('diagnostics-issues').checked?'issues-and-slow':'all',events:diagnosticsRows(diagnostics.snapshot.events||[],$('diagnostics-issues').checked)};
  try{await navigator.clipboard.writeText(JSON.stringify(snapshot,null,2));put('diagnostics-status','Diagnostic summary copied');}
  catch{put('diagnostics-status','Clipboard unavailable. Trace IDs can be selected in the table.');}
};
