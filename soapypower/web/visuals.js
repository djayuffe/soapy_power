'use strict';

// Only the selected asset is loaded. Polling does not reconstruct the viewer or reset its zoom.
const visualBrowser = {session:null,key:null,items:[],total:0,offset:0,limit:200,selected:null,
  loading:false,searchTimer:null,controller:null,previewController:null,serial:0,node:null,zoom:1,fit:true,requested:null,pdfPage:1,pdfPages:1,objectURL:null,revision:null,observatoryURL:null,pdfReady:false,lastCatalog:0,previewTimer:null};
const visualMath = {
  extension(name) {return String(name).split('.').pop().toLowerCase();},
  kind(name) {const ext=this.extension(name);return ['png','jpg','jpeg','webp','gif','svg'].includes(ext)?'image':ext==='pdf'?'pdf':ext==='html'?'html':'data';},
  path(value,session) {
    try {const url=new URL(value,location.href);if(url.origin!==location.origin)return null;
      const prefixes=['/files/'+encodeURIComponent(session)+'/','/artifacts/'+encodeURIComponent(session)+'/'];
      const path=decodeURIComponent(url.pathname);if(path.split('/').some(part=>part==='..'||part==='.'||part.includes('\\')))return null;
      return prefixes.some(prefix=>url.pathname.startsWith(prefix))?url.pathname:null;
    } catch {return null;}
  },
  filter(items,query,kind) {const q=query.trim().toLowerCase();return items.filter(item=>(kind==='all'||this.kind(item.name)===kind)&&item.name.toLowerCase().includes(q));}
};
function visualFiltered() {return visualMath.filter(visualBrowser.items,$('visual-search').value,$('visual-type').value);}
function visualBrowserSync(force=false) {
  if(document.body.dataset.view!=='visuals')return;
  const row=model.state?.sessions?.find(s=>s.id===model.selected);
  if(!model.selected){if(visualBrowser.session!==null){visualBrowser.controller?.abort();visualBrowser.session=null;visualBrowser.items=[];visualBrowser.selected=null;visualBrowser.total=0;visualBrowser.offset=0;visualBrowser.key=null;visualClear('Choose a session to load its visualizations.');visualList();}put('visual-subtitle','Choose a session from the Session library.');put('visual-status','No session selected');return;}
  const key=JSON.stringify([model.selected,row?.modified,row?.status,row?.report_revision]);
  if(!force&&visualBrowser.key===key&&(visualBrowser.loading||Date.now()-visualBrowser.lastCatalog<15000))return;
  const republished=visualBrowser.session===model.selected&&row?.report_revision&&visualBrowser.revision&&row.report_revision!==visualBrowser.revision;
  visualBrowser.key=key;visualLoad(model.selected,visualBrowser.session===model.selected?visualBrowser.offset:0,force||!!republished);
}
async function visualLoad(session,offset=0,force=false) {
  visualBrowser.controller?.abort();
  const controller=new AbortController();visualBrowser.controller=controller;visualBrowser.loading=true;
  const changed=visualBrowser.session!==session;
  if(changed||force)visualBrowser.previewController?.abort();
  visualBrowser.session=session;visualBrowser.offset=offset;
  if(changed){visualBrowser.items=[];visualBrowser.selected=null;visualBrowser.revision=null;if(!visualMath.path(visualBrowser.requested,session))visualBrowser.requested=null;visualClear('Loading session visualizations…');}
  put('visual-status','Reading visualization library…');
  try {
    const reply=await request('/api/visuals?id='+encodeURIComponent(session)+'&offset='+offset+'&limit='+visualBrowser.limit+'&q='+encodeURIComponent($('visual-search').value)+'&kind='+encodeURIComponent($('visual-type').value)+(force?'&refresh=1':''),null,true,controller.signal);
    if(controller.signal.aborted||model.selected!==session||visualBrowser.session!==session)return;
    if(document.body.dataset.view!=='visuals'){visualBrowser.key=null;return;}
    visualBrowser.items=(reply.items||[]).filter(item=>typeof item.name==='string'&&visualMath.path(item.url,session));
    visualBrowser.lastCatalog=Date.now();
    visualBrowser.observatoryURL=visualMath.path(reply.observatory_url,session);visualBrowser.total=reply.total;visualBrowser.offset=reply.offset??offset;visualBrowser.truncated=reply.truncated;visualBrowser.revision=reply.revision??null;
    put('visual-subtitle',`${session} · ${reply.total} matching / ${reply.available??reply.total}${reply.truncated?'+':''} available report files${reply.truncation_reason?' · '+reply.truncation_reason:''}`);
    visualList();
    const requested=visualBrowser.requested;visualBrowser.requested=null;
    const current=visualBrowser.items.find(item=>item.url===(requested||visualBrowser.selected?.url));
    const updated=current&&current.url===visualBrowser.selected?.url&&current.modified_ns!==visualBrowser.selected?.modified_ns;
    const preferred=current||visualBrowser.items.find(item=>/\/atlas\.html$/.test(item.url))||visualBrowser.items.find(item=>/\/index\.html$/.test(item.url))||visualBrowser.items.find(item=>visualMath.kind(item.name)==='image')||visualBrowser.items[0];
    if(requested&&!current){
      const url=visualMath.path(requested,session);if(url){visualSelect({url,name:decodeURIComponent(url.split('/').pop())});return;}
    }
    if(preferred&&(force||updated||changed||!visualBrowser.selected||!visualBrowser.node||requested)){const same=preferred.url===visualBrowser.selected?.url;visualSelect(preferred,same?visualBrowser.pdfPage:1,same&&!requested);}
    else if(!preferred&&!visualBrowser.selected)visualClear('No matching figures yet. Finish the scan, generate its report or change the file filter.');
    else put('visual-status','Library refreshed; current visualization retained');
  } catch(error) {
    if(error.name==='AbortError')return;
    if(model.selected!==session)return;
    visualBrowser.key=null;put('visual-status',error.message);
  } finally {if(visualBrowser.controller===controller){visualBrowser.loading=false;visualBrowser.controller=null;visualList();}}
}
function visualSettled() {clearTimeout(visualBrowser.previewTimer);visualBrowser.previewTimer=null;$('visual-stage').setAttribute('aria-busy','false');}
function visualSuspend() {
  visualSettled();
  visualBrowser.controller?.abort();visualBrowser.previewController?.abort();visualBrowser.loading=false;visualBrowser.key=null;
  visualBrowser.serial++;
  if(visualBrowser.node?.tagName==='IFRAME'||visualBrowser.node?.tagName==='IMG'&&!visualBrowser.node.complete)visualClear('Reopen Visuals to resume the interactive report.');
}
function visualSelectionChanged() {
  if(visualBrowser.session===model.selected)return;
  visualSuspend();visualBrowser.requested=null;visualBrowser.session=null;visualBrowser.observatoryURL=null;visualBrowser.selected=null;visualBrowser.revision=null;
  visualBrowser.items=[];visualBrowser.total=0;visualBrowser.offset=0;visualClear('Select Visuals to load this session’s report files.');visualList();
}
function visualFailure(message,item,page) {
  visualSettled();
  const note=document.createElement('div'),text=document.createElement('p'),retry=document.createElement('button');note.className='visual-empty';text.textContent=message;
  retry.textContent='Retry preview';retry.onclick=()=>visualSelect(item,page,true);note.append(text,retry);if(visualMath.kind(item.name)==='pdf'&&page>1){const first=document.createElement('button');first.textContent='Open first page';first.onclick=()=>visualSelect(item,1,true);note.append(first);}$('visual-stage').replaceChildren(note);visualBrowser.node=null;
  put('visual-status',message);
}
function visualList() {
  const items=visualFiltered(),root=$('visual-list');root.replaceChildren();
  for(const item of items){const row=document.createElement('div'),button=document.createElement('button'),format=document.createElement('span'),name=document.createElement('span');
    row.setAttribute('role','listitem');button.className='visual-file';button.dataset.url=item.url;
    button.setAttribute('aria-current',item.url===visualBrowser.selected?.url?'true':'false');
    format.className='visual-file-type';format.textContent=visualMath.extension(item.name).toUpperCase();
    name.textContent=item.name.replace(/^(analysis|report)\//,'');button.title=item.name;button.setAttribute('aria-label',format.textContent+' · '+item.name);
    button.append(format,name);button.onclick=()=>visualSelect(item);row.append(button);root.append(row);
  }
  if(!items.length){const empty=document.createElement('p');empty.className='subtle';empty.textContent='No report files match these filters.';root.append(empty);}
  $('visual-page-prev').disabled=visualBrowser.loading||visualBrowser.offset===0;
  $('visual-page-next').disabled=visualBrowser.loading||visualBrowser.offset+visualBrowser.items.length>=visualBrowser.total;
  put('visual-page-info',`${visualBrowser.total?visualBrowser.offset+1:0}–${visualBrowser.offset+visualBrowser.items.length} / ${visualBrowser.total}${visualBrowser.truncated?'+':''}`);
  visualControls();
}
function visualControls() {
  $('visual-observatory').disabled=!visualBrowser.observatoryURL||visualBrowser.session!==model.selected;
  const index=visualFiltered().findIndex(item=>item.url===visualBrowser.selected?.url),n=visualFiltered().length;
  $('visual-prev').disabled=index<=0;$('visual-next').disabled=index<0||index>=n-1;
  const image=!!visualBrowser.selected&&['image','pdf'].includes(visualMath.kind(visualBrowser.selected.name));
  for(const id of ['visual-zoom-in','visual-zoom-out','visual-fit','visual-actual'])$(id).disabled=!image;
}
function visualClear(message) {
  visualSettled();$('visual-stage').classList.remove('visual-data');
  visualBrowser.serial++;visualBrowser.previewController?.abort();visualRevoke();visualBrowser.node=null;
  $('visual-pdf-controls').hidden=true;
  const empty=document.createElement('div');empty.className='visual-empty';empty.textContent=message;
  $('visual-stage').replaceChildren(empty);put('visual-name','No file selected');put('visual-dimensions','');put('visual-status',message);
  $('visual-original').hidden=true;visualControls();
}
function visualRevoke() {if(visualBrowser.objectURL){URL.revokeObjectURL(visualBrowser.objectURL);visualBrowser.objectURL=null;}}
function visualHTTPError(response,message){const trace=response.headers?.get?.('X-Trace-ID');return Error(message+(/^[a-f0-9]{32}$/.test(trace||'')?' [trace '+trace+']':''));}
async function visualSelect(item,pdfPage=1,preserveView=false) {
  const url=visualMath.path(item.url,visualBrowser.session);if(!url)return;
  const serial=++visualBrowser.serial;visualBrowser.previewController?.abort();
  const controller=new AbortController();visualBrowser.previewController=controller;
  const same=visualBrowser.selected?.url===url,previousPage=visualBrowser.pdfPage;visualRevoke();visualBrowser.pdfPage=pdfPage;visualBrowser.pdfReady=false;
  if(!same){visualBrowser.pdfPages=1;put('visual-pdf-pages','');}
  $('visual-pdf-prev').disabled=true;$('visual-pdf-next').disabled=true;$('visual-pdf-page').disabled=true;$('visual-pdf-page').value=pdfPage;
  visualBrowser.selected={...item,url};visualBrowser.node=null;if(!preserveView){visualBrowser.zoom=1;visualBrowser.fit=true;}
  clearTimeout(visualBrowser.previewTimer);
  const stage=$('visual-stage');if(!same||previousPage!==pdfPage)stage.scrollTop=0;if(!same)stage.scrollLeft=0;stage.setAttribute('aria-busy','true');stage.replaceChildren();
  visualBrowser.previewTimer=setTimeout(()=>{if(serial===visualBrowser.serial){controller.abort();visualFailure('Preview timed out. Retry or open the original file.',item,pdfPage);}},45000);stage.classList.remove('visual-data');
  put('visual-name',item.name);$('visual-name').title=item.name;put('visual-status','Loading original file…');put('visual-dimensions','');
  $('visual-original').href=url;$('visual-original').hidden=false;
  const kind=visualMath.kind(item.name);$('visual-pdf-controls').hidden=kind!=='pdf';
  visualList();
  try {
    if(kind==='image'){
      const image=document.createElement('img');image.alt=item.name;image.className='visual-image fit';
      image.onload=()=>{if(serial!==visualBrowser.serial)return;visualSettled();put('visual-dimensions',`${image.naturalWidth} × ${image.naturalHeight} px`);put('visual-status',visualMath.extension(item.name)==='gif'?'Original animation · fit to view':'Original-resolution figure · fit to view');visualScale();};
      image.onerror=()=>{if(serial===visualBrowser.serial)visualFailure('Image unavailable. Refresh files or open the original.',item,pdfPage);};
      visualBrowser.node=image;stage.append(image);image.src=url;
    } else if(kind==='pdf'){
      const path=decodeURIComponent(url.split('/').slice(3).join('/'));
      const response=await fetch('/api/visual-page?id='+encodeURIComponent(visualBrowser.session)+'&path='+encodeURIComponent(path)+'&page='+pdfPage,{signal:controller.signal,cache:'no-store'});
      if(!response.ok){let detail;try{detail=await response.json();}catch{}throw visualHTTPError(response,detail?.error||'PDF preview unavailable; open the original PDF');}
      const blob=await response.blob();if(serial!==visualBrowser.serial)return;
      if(!blob.type.startsWith('image/png'))throw Error('Invalid PDF preview response; open the original or retry');
      visualBrowser.pdfPages=Math.max(1,Math.min(10000,Number(response.headers.get('X-PDF-Pages'))||1));visualBrowser.pdfReady=true;$('visual-pdf-page').disabled=false;
      $('visual-pdf-page').value=pdfPage;$('visual-pdf-page').max=visualBrowser.pdfPages;put('visual-pdf-pages','/ '+visualBrowser.pdfPages);
      $('visual-pdf-prev').disabled=pdfPage<=1;$('visual-pdf-next').disabled=pdfPage>=visualBrowser.pdfPages;
      const image=document.createElement('img');image.alt=item.name+' · page '+pdfPage;image.className='visual-image fit';
      image.onload=()=>{if(serial!==visualBrowser.serial)return;visualSettled();put('visual-dimensions',`Page ${pdfPage} / ${visualBrowser.pdfPages} · ${image.naturalWidth} × ${image.naturalHeight} px`);visualScale();};
      image.onerror=()=>{if(serial===visualBrowser.serial)visualFailure('PDF preview could not be displayed; retry or open the original.',item,pdfPage);};
      visualBrowser.objectURL=URL.createObjectURL(blob);visualBrowser.node=image;stage.append(image);image.src=visualBrowser.objectURL;
    } else if(kind==='html'){
      const response=await fetch(url,{method:'HEAD',cache:'no-store',signal:controller.signal});
      if(!response.ok)throw visualHTTPError(response,'Report is no longer available (HTTP '+response.status+')');
      if(serial!==visualBrowser.serial)return;
      const frame=document.createElement('iframe');frame.title=item.name;frame.className='visual-document';frame.referrerPolicy='no-referrer';
      frame.setAttribute('sandbox','allow-scripts allow-downloads');
      frame.onload=()=>{if(serial===visualBrowser.serial){visualSettled();put('visual-status','Interactive report · controls belong to this report');}};
      visualBrowser.node=frame;stage.append(frame);frame.src=url;
    } else if(['json','jsonl','csv','txt','log'].includes(visualMath.extension(item.name))){
      const response=await fetch(url,{headers:{Range:'bytes=0-262143'},cache:'no-store',signal:controller.signal});
      if(!response.ok)throw visualHTTPError(response,'Data preview unavailable (HTTP '+response.status+')');
      const reader=response.body.getReader(),chunks=[];let total=0;
      try {while(total<262144){const part=await reader.read();if(part.done)break;const chunk=part.value.slice(0,262144-total);chunks.push(chunk);total+=chunk.length;}}finally{await reader.cancel();}
      if(serial!==visualBrowser.serial)return;
      const buffer=new Uint8Array(total);let at=0;for(const chunk of chunks){buffer.set(chunk,at);at+=chunk.length;}
      let text=new TextDecoder().decode(buffer);if(visualMath.extension(item.name)==='json'&&total<262144){try{text=JSON.stringify(JSON.parse(text),null,2);}catch{/* Partial/nonstandard JSON stays text. */}}
      visualSettled();
      const pre=document.createElement('pre');pre.textContent=text;stage.classList.add('visual-data');stage.append(pre);visualBrowser.node=pre;
      put('visual-status',total>=262144?'Data preview limited to 256 KiB · open original for the complete file':'Complete text preview');
    } else {
      visualSettled();
      const note=document.createElement('div');note.className='visual-empty';note.textContent='Numerical artifact. Open in Workbench for analysis, or download the original file.';
      const workbench=document.createElement('button');workbench.textContent='Open Workbench';workbench.onclick=()=>openWorkbench();note.append(workbench);stage.append(note);
      put('visual-status','Binary numerical data · original download available');
    }
  } catch(error){if(error.name!=='AbortError'&&serial===visualBrowser.serial)visualFailure(error.message,item,pdfPage);}
}
function visualScale() {
  const node=visualBrowser.node;if(!node||node.tagName!=='IMG')return;
  node.classList.toggle('fit',visualBrowser.fit);
  node.style.width=visualBrowser.fit?'':Math.max(1,node.naturalWidth*visualBrowser.zoom)+'px';
  const label=visualBrowser.selected&&visualMath.kind(visualBrowser.selected.name)==='pdf'?'PDF page preview':'Original figure';
  put('visual-status',visualBrowser.fit?label+' · fit to view':`${label} · ${Math.round(visualBrowser.zoom*100)}%`);
}
function visualZoom(factor) {visualBrowser.fit=false;visualBrowser.zoom=Math.max(.1,Math.min(8,visualBrowser.zoom*factor));visualScale();}
function visualStep(step) {const items=visualFiltered(),index=items.findIndex(item=>item.url===visualBrowser.selected?.url),item=items[index+step];if(item)visualSelect(item);}
function openVisualization(value) {
  const url=visualMath.path(value,model.selected);if(!url){notify('Only report files from the selected session can be previewed');return;}
  visualBrowser.requested=url;setConsoleView('visuals');
  if(visualBrowser.session===model.selected&&!visualBrowser.loading){const item=visualBrowser.items.find(item=>item.url===url)||{url,name:decodeURIComponent(url.split('/').pop())};visualBrowser.requested=null;visualSelect(item);}
}
// Binding follows pure helpers so validation can exercise filtering without a browser.
$('visual-search').oninput=()=>{clearTimeout(visualBrowser.searchTimer);visualBrowser.searchTimer=setTimeout(()=>{if(model.selected)visualLoad(model.selected,0);},200);};
$('visual-type').onchange=()=>{clearTimeout(visualBrowser.searchTimer);if(model.selected)visualLoad(model.selected,0);};
$('visual-observatory').onclick=()=>{if(visualBrowser.observatoryURL)openVisualization(visualBrowser.observatoryURL);};
$('visual-reload').onclick=()=>visualBrowserSync(true);$('visual-sessions').onclick=()=>setConsoleView('sessions');
$('visual-page-prev').onclick=()=>visualLoad(model.selected,Math.max(0,visualBrowser.offset-visualBrowser.limit));
$('visual-page-next').onclick=()=>visualLoad(model.selected,visualBrowser.offset+visualBrowser.limit);
$('visual-prev').onclick=()=>visualStep(-1);$('visual-next').onclick=()=>visualStep(1);
$('visual-zoom-in').onclick=()=>visualZoom(1.25);$('visual-zoom-out').onclick=()=>visualZoom(.8);
$('visual-fit').onclick=()=>{visualBrowser.fit=true;visualScale();};$('visual-actual').onclick=()=>{visualBrowser.fit=false;visualBrowser.zoom=1;visualScale();};
function visualPDFPage(page){if(!visualBrowser.selected||visualMath.kind(visualBrowser.selected.name)!=='pdf'||!visualBrowser.pdfReady)return;page=Math.max(1,Math.min(visualBrowser.pdfPages,Math.round(Number(page)||1)));visualSelect(visualBrowser.selected,page,true);}
$('visual-pdf-prev').onclick=()=>visualPDFPage(visualBrowser.pdfPage-1);$('visual-pdf-next').onclick=()=>visualPDFPage(visualBrowser.pdfPage+1);
$('visual-pdf-page').onchange=event=>visualPDFPage(event.target.value);
$('visual-fullscreen').hidden=!document.fullscreenEnabled;
$('visual-fullscreen').onclick=async()=>{try{if(document.fullscreenElement)await document.exitFullscreen();else await $('visual-inspector').requestFullscreen();}catch(error){notify(error.message);}};
window.addEventListener('pagehide',()=>{visualSuspend();visualRevoke();});
document.addEventListener('fullscreenchange',()=>put('visual-fullscreen',document.fullscreenElement?'Collapse':'Expand'));
$('visual-stage').addEventListener('keydown',event=>{if(!['ArrowLeft','ArrowRight','+','=','-','0'].includes(event.key))return;event.preventDefault();if(event.key==='ArrowLeft')visualStep(-1);else if(event.key==='ArrowRight')visualStep(1);else if(event.key==='0'){$('visual-fit').click();}else visualZoom(event.key==='-' ? 0.8 : 1.25);});
visualBrowserSync();
