"""Bounded file-only traceback workers. No SDR lease, tuning or arbitrary URLs."""
import argparse
import datetime as dt
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
import uuid

from soapypower.gui_jobs import publish
from soapypower.gui_service import file_lock

NAME=re.compile(r'^traceback-[0-9]{8}-[0-9]{6}-[a-f0-9]{8}$')


def folder(sessions, ident):
    root=Path(sessions).resolve()
    if not isinstance(ident,str) or not NAME.fullmatch(ident):
        raise ValueError('Invalid traceback job ID')
    path=root/ident
    if path.is_symlink() or not path.is_dir():
        raise ValueError('Unknown traceback job')
    return path


def status(sessions, ident):
    if ident=='active':
        active=Path(sessions)/'traceback-active.json'
        if not active.is_file():return dict(state='idle')
        try:ident=json.loads(active.read_text(encoding='utf-8'))['id']
        except (ValueError,KeyError):return dict(state='idle')
        if not isinstance(ident,str) or not NAME.fullmatch(ident) or not (Path(sessions)/ident).is_dir():return dict(state='idle')
    path=folder(sessions,ident)
    data=json.loads((path/'job.json').read_text(encoding='utf-8'))
    if data['state'] in ('starting','running') and not (data['state']=='starting' and time.time()-data['created_unix']<10):
        try:
            with file_lock(path/'.worker.lock',blocking=False):
                data=dict(data,state='interrupted',error='Traceback worker ended before publication; retry creates a fresh job')
        except BlockingIOError:
            pass
    return dict(data,cancel_requested=(path/'cancel.json').exists())


def cancel(sessions, ident):
    path=folder(sessions,ident)
    value=status(sessions,ident)
    if value['state'] not in ('starting','running'):
        return value
    publish(path/'cancel.json',dict(requested_utc=dt.datetime.now(dt.timezone.utc).isoformat()))
    return dict(value,cancel_requested=True)


def validate(payload, sessions):
    from soapypower.satellites import sources
    from soapypower.satellite_traceback import Archive
    if not isinstance(payload,dict) or set(payload)-{'action','object','session','trace','max_age_days','source_sha256','trace_origin','receptions'}:
        raise ValueError('Unknown traceback job fields')
    action=payload.get('action')
    if action not in ('compare','refresh-gcat'):
        raise ValueError('Choose compare or refresh-gcat')
    query=payload.get('object')
    if not isinstance(query,(str,int)) or isinstance(query,bool) or len(str(query))>16:
        raise ValueError('Enter a NORAD or COSPAR identifier')
    if action=='refresh-gcat':
        if set(payload)-{'action','object'}:
            raise ValueError('GCAT refresh uses only the current cache and a fixed official source')
        Archive(sessions).resolve(query)
    else:
        session=payload.get('session')
        if not session:
            raise ValueError('Choose the capture session for its frozen observer and elements')
        cache,qth,frozen=sources(sessions,session)
        if not frozen or not qth.is_file() or not cache.is_dir():
            raise ValueError('Capture-time comparison requires a frozen reference with qth.json and satdb')
        Archive(qth.parent).resolve(query)
        from soapypower.satellite_traceback import validate_trace
        validate_trace(payload.get('trace'))
        age=payload.get('max_age_days',7)
        if isinstance(age,bool) or not isinstance(age,(float,int)) or not 0<age<=30:
            raise ValueError('Element-age limit must be greater than zero and at most 30 days')
        origin=payload.get('trace_origin')
        if origin is not None and (not isinstance(origin,str) or len(origin)>240 or not origin.isprintable()):
            raise ValueError('Invalid trace origin')
        if not isinstance(payload.get('receptions',False),bool):raise ValueError('The receptions option is true or false')
        source=payload.get('source_sha256')
        if source is not None and (not isinstance(source,str) or not re.fullmatch('[0-9a-f]{64}',source)):
            raise ValueError('Invalid claimed capture SHA-256')
    return dict(payload)


def submit(repo,sessions,python,payload):
    if isinstance(payload,dict) and payload.get('action')=='retry' and set(payload)=={'action','id'}:
        request=folder(sessions,payload['id'])/'request.json'
        if request.stat().st_size>4*1024*1024:raise ValueError('Previous traceback request exceeds size budget')
        payload=json.loads(request.read_text(encoding='utf-8'))
    value=validate(payload,sessions)
    root=Path(sessions).resolve()
    with file_lock(root/'.traceback-submit.lock'):
        active=root/'traceback-active.json'
        if active.is_file():
            try:
                old=json.loads(active.read_text(encoding='utf-8'))
                running=status(root,old['id'])['state'] in ('starting','running')
            except (ValueError,KeyError,FileNotFoundError):
                running=False  # A deleted or invalid completed pointer must not block future jobs.
            if running:raise ValueError('A traceback worker is already running; cancel it or wait before starting another')
        ident='traceback-'+dt.datetime.now().strftime('%Y%m%d-%H%M%S-')+uuid.uuid4().hex[:8]
        path=root/ident;path.mkdir()
        publish(path/'request.json',value)
        publish(path/'job.json',dict(id=ident,action=value['action'],state='starting',created_unix=time.time(),object=str(value['object'])))
        publish(active,dict(id=ident))
        try:
            with (path/'worker.log').open('ab') as log:
                child=subprocess.Popen([python,'-m','soapypower.traceback_jobs','--sessions',str(root),'--job',ident],
                    cwd=repo,env=dict(os.environ,PYTHONPATH=str(repo)),stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True)
            threading.Thread(target=child.wait,daemon=True).start()
        except OSError as error:
            state=json.loads((path/'job.json').read_text(encoding='utf-8'));publish(path/'job.json',dict(state,state='failed',error=str(error)))
            raise
    return status(root,ident)


def worker(sessions,ident):
    from soapypower.satellite_traceback import Archive, compare, export, import_gcat, read
    from soapypower.traceback_sources import register
    from soapypower.satellites import backend, sources
    root=Path(sessions).resolve();path=folder(root,ident)
    state=json.loads((path/'job.json').read_text(encoding='utf-8'))
    def cancelled():
        return (path/'cancel.json').exists()
    def check():
        if cancelled():raise InterruptedError('Traceback job cancelled; previous reports preserved')
    import signal
    previous_alarm=signal.getsignal(signal.SIGALRM) if hasattr(signal,'SIGALRM') else None
    def expired(*_):raise TimeoutError('Traceback worker exceeded its 90-second budget')
    with file_lock(root/'.traceback-worker.lock',blocking=False), file_lock(path/'.worker.lock',blocking=False):
        try:
            publish(path/'job.json',dict(state,state='running'))
            if hasattr(signal,'SIGALRM'):
                signal.signal(signal.SIGALRM,expired);signal.alarm(90)
            request_path=path/'request.json'
            payload=validate(read(request_path),root)
            check()
            if payload['action']=='refresh-gcat':
                with file_lock(root/'.traceback-gcat.lock'):
                    import_gcat(root,payload['object'],cancelled=cancelled)
                check()
                from tools.report_bundle import bundle
                import shutil
                current=Archive(root)
                with bundle(path/'reference',list(current.source_files.values())) as out:
                    for name,source in current.source_files.items():
                        target=out/name;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(source,target)
                reference=(path/'reference').resolve()
                dossier=Archive(reference).dossier(payload['object'])
                dossier['reference_scope']='Public cache snapshot after GCAT refresh; not capture-time identity'
                inputs=[request_path,reference]
            else:
                cache,qth,_=sources(root,payload['session'])
                reference=qth.parent
                from tools.report_bundle import verify
                verify(reference)
                archive=Archive(reference)
                dossier=archive.dossier(payload['object'])
                dossier['reference_scope']='Frozen capture reference; no live catalog substitution'
                sd=backend(Path(__file__).resolve().parents[1])
                dossier['doppler_comparison']=compare(archive,payload['object'],payload['trace'],read(qth),sd,payload.get('max_age_days',7),cancelled=cancelled)
                comparison=dossier['doppler_comparison']
                from soapypower.observed_traces import match
                measured=match(root/payload['session'],payload.get('trace_origin'),payload['trace'])
                dossier['source_register']=register(archive.sources,payload.get('trace_origin'),dict(sha256=comparison['trace_sha256'],samples=len(comparison['observed_trace']['points'])))
                dossier['capture_reference']=dict(session=payload['session'],trace_origin=payload.get('trace_origin'),scope='frozen capture reference; no live catalog substitution',
                    claimed_capture_sha256=payload.get('source_sha256'),measured_trace=measured,
                    source_association='Verified: samples are identical to this trace in the capture session' if measured else 'Imported trace is user supplied; capture SHA claim is not independently verified')
                from soapypower import external_sources
                notes=[]
                if payload.get('receptions'):
                    ranked=comparison['ranking'];middle=(comparison['measurement']['start_unix']+comparison['measurement']['end_unix'])/2
                    for n in dict.fromkeys(x for x in (ranked['best_norad'],ranked['queried_norad']) if x is not None):
                        check()
                        got=external_sources.refresh_receptions(root,n,middle)
                        if got['state'] in ('failed','waiting'):notes.append(f"SatNOGS Network, NORAD {n}: {got.get('error') or 'waiting before the next request'}")
                # embedded with its hashes, not listed as bundle inputs: a refresh may replace those files while this runs
                external_sources.attach(dossier,root,payload['trace'],read(qth),sd,notes)
                inputs=[request_path,reference]
            from tools.report_bundle import bundle
            check()
            repo=Path(__file__).resolve().parents[1]
            algorithms=[repo/'tools/satdb.py',repo/'soapypower/horizon.py',repo/'soapypower/satellites.py']
            with bundle(path/'analysis',inputs+[Path(__file__),Path(__file__).with_name('satellite_traceback.py'),Path(__file__).with_name('trace_analysis.py'),Path(__file__).with_name('traceback_report.py'),Path(__file__).with_name('external_sources.py')]+algorithms) as out:
                export(dossier,out)
                check()
            publish(path/'job.json',dict(state,state='finished',finished_utc=dt.datetime.now(dt.timezone.utc).isoformat(),
                report=f'/files/{ident}/analysis/index.html',json=f'/files/{ident}/analysis/traceback.json',
                trace_verified=bool((dossier.get('capture_reference') or {}).get('measured_trace')),
                conclusion=(dossier.get('doppler_comparison') or {}).get('conclusion'),
                outside=dossier.get('outside_evidence'),
                ranking=(dossier.get('doppler_comparison') or {}).get('ranking')))
        except Exception as error:
            publish(path/'job.json',dict(state,state='cancelled' if isinstance(error,InterruptedError) else 'failed',error=str(error)))
        finally:
            if hasattr(signal,'SIGALRM'):
                signal.alarm(0);signal.signal(signal.SIGALRM,previous_alarm)
    return 0


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sessions',type=Path,required=True);parser.add_argument('--job',required=True)
    args=parser.parse_args();sys.exit(worker(args.sessions,args.job))
