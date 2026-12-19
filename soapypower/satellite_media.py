"""Local illustrative satellite icons and bounded, catalog-derived image caching."""
import hashlib
import json
import re
from pathlib import Path,PurePosixPath
import urllib.request
import urllib.parse
import threading
from datetime import datetime,timezone

PHOTO_LOCK=threading.Lock()

class CatalogRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        u=urllib.parse.urlparse(newurl)
        if u.scheme != "https" or u.hostname not in ("db.satnogs.org","db-satnogs.freetls.fastly.net"):
            raise ValueError("Unexpected catalog image redirect")
        return super().redirect_request(req,fp,code,msg,headers,newurl)


def norad_id(value):
    if isinstance(value,bool) or not str(value).isdigit() or not 0<int(value)<1000000000:raise ValueError('Invalid NORAD ID')
    return int(value)


def icon(norad):
    n=norad_id(norad);h=(n*137)%360
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="128" height="96" viewBox="0 0 128 96" role="img"><title>NORAD {n} — illustrative satellite icon, not a spacecraft photograph</title><rect width="128" height="96" rx="10" fill="#142332"/><g stroke="#9fd7ef" stroke-width="2"><path fill="hsl({h},60%,35%)" d="M5 29h38v34H5zm80 0h38v34H85z"/><path d="M17 29v34m13-34v34m68-34v34m13-34v34M5 46h38m42 0h38"/><path fill="#bdcbd7" d="m45 30 19-11 19 11v34L64 77 45 64z"/><path fill="#738b9e" d="m64 42 19-12v34L64 77z"/><path d="M64 42 45 30m19 12v35m0-58V9m-8 0h16"/></g><text x="64" y="91" fill="#dcebf2" font-family="sans-serif" font-size="10" text-anchor="middle">NORAD {n}</text></svg>').encode()


def photo(sessions,norad):
    n=norad_id(norad);root=Path(sessions)
    satellites=json.loads((root/'satdb/satellites.json').read_bytes())
    row=next((s for s in satellites if s.get('norad_cat_id')==n),None)
    if not row or not row.get('image'):raise ValueError('No cached catalog image reference for this satellite')
    path=row['image']
    if not isinstance(path,str) or not re.fullmatch(r'satellites/[A-Za-z0-9_./() -]+',path) or '..' in PurePosixPath(path).parts:raise ValueError('Unsupported catalog image path')
    key=hashlib.sha256(path.encode()).hexdigest();folder=root/'satellite-images';cached=folder/(key+'.bin')
    if cached.is_file():raw=cached.read_bytes()
    else:
        url='https://db.satnogs.org/media/'+urllib.parse.quote(path,safe='/')
        req=urllib.request.Request(url,headers={'User-Agent':'soapy_power-satellite-media/1'})
        with urllib.request.build_opener(CatalogRedirect()).open(req,timeout=10) as response:
            host=urllib.parse.urlparse(response.url).hostname
            if host not in ('db.satnogs.org','db-satnogs.freetls.fastly.net'):raise ValueError('Unexpected image redirect destination')
            raw=response.read(3*1024*1024+1)
    if len(raw)>3*1024*1024:raise ValueError('Catalog image exceeds 3 MiB')
    kind='image/png' if raw.startswith(b'\x89PNG\r\n\x1a\n') else 'image/jpeg' if raw.startswith(b'\xff\xd8\xff') else 'image/gif' if raw.startswith((b'GIF87a',b'GIF89a')) else 'image/webp' if raw[:4]==b'RIFF' and raw[8:12]==b'WEBP' else None
    if not kind:raise ValueError('Unsupported catalog image content')
    if not cached.is_file():
        with PHOTO_LOCK:
            folder.mkdir(parents=True,exist_ok=True);temp=folder/(key+'.tmp');temp.write_bytes(raw);temp.replace(cached)
            (folder/(key+'.json')).write_text(json.dumps(dict(norad=n,catalog_image=path,citation=row.get('citation'),catalog_updated=row.get('updated'),content_sha256=hashlib.sha256(raw).hexdigest(),cached_utc=datetime.now(timezone.utc).isoformat(),scope='Catalog image assertion; original source licensing applies. Not live imagery.')),encoding='utf-8')
    return raw,kind
