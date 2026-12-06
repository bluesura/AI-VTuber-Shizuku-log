"""Local job queue for AI Studio Writing Bridge. Python 3.9+, standard library."""
import argparse, base64, hashlib, json, os, re, secrets, sys, time, uuid, stat
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
ROOT = Path(os.environ.get('AI_STUDIO_BRIDGE_HOME', str(Path.cwd() / 'outputs' / 'ai-studio-writing-bridge'))).resolve()
VERSION = '0.5.3'  # protocol and existing job policy
BUILD = '0.5.4.2'
GUARDED_STOP_BUILDS = {'0.5.3.3','0.5.3.4','0.5.3.5','0.5.3.6','0.5.3.7','0.5.3.8','0.5.3.9','0.5.4','0.5.4.1',BUILD}
PREFLIGHT = 'preflight-v053.json'
PREFLIGHT_PHASES = {'awaiting-approval','approval-clicked','task-settings','tab-check','mode-check','composer-check','opening-session','authorized','approval-failed','diagnostic'}
PORT = 17387
JOBS = 'jobs-v053'
CONTROL = 'local-connection-v053.json'
EVENT = 'session-event-v053.json'
PHASES = {'authorized','next-task','next-chat','chat-ready','claimed','attachments','staging','manual-attachment','ready','send-attempt','send-clicked','capture','returned','stopped'}
EXTENSION_ID = 'ijbplpooahemnfecbijoikgnidbljlbn'
EXTENSION_ORIGIN = 'chrome-extension://' + EXTENSION_ID
TICKETS = {}
STOP_SERVER = False
PROVIDERS = {'ai-studio', 'gemini-chat', 'gemini-task'}

def provider(value):
    if value not in PROVIDERS: raise ValueError('Unknown provider')
    return value

def route(j, session):
    if j.get('provider', 'ai-studio') != session['provider']: raise ValueError('Provider does not match approved session')
REPO = Path(__file__).resolve().parents[2]
AUTO_EXTS = {'.txt','.md','.json','.wiki','.wikitext'}
AUTO_MAX = 512 * 1024
AUTO_SESSION = None
SECRET = re.compile(r"(?i)(?:-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,}|AIza[0-9A-Za-z_-]{30,}|sk-(?:proj-)?[A-Za-z0-9_-]{20,}|AKIA[A-Z0-9]{16})\b|(?:password|passwd|api[_-]?key|bot[_-]?password|access[_-]?token|authorization|cookie|secret)\s*[\"']?\s*[:=]\s*[\"']?[^\s\"'<>]{8,}|\bBearer\s+[A-Za-z0-9._~-]{16,})")
BLOCK_NAME = re.compile(r'(?i)(?:^\.|secret|credential|password|passwd|token|cookie|anon[_-]?map|private|未公開|機密|認証|生ログ)')

def auto_scope():
    if not (REPO/'AGENTS.md').is_file() or not (REPO/'tools/skills/shizuku-wiki/SKILL.md').is_file():
        raise ValueError('Automatic mode requires installation at tools/ai-studio-writing-bridge inside Shizuku Wiki')
    expected=REPO/'outputs'/'ai-studio-writing-bridge'
    if ROOT != expected or expected.resolve()!=expected: raise ValueError('Automatic mode requires the default repository queue')
    return expected/'public-outbox'

def no_links(p):
    for x in (p,*p.parents):
        st=x.lstat()
        if stat.S_ISLNK(st.st_mode) or getattr(st,'st_file_attributes',0)&0x400: raise ValueError('Symlink/junction not allowed')

def auto_bytes(path):
    scope=auto_scope(); p=Path(os.path.abspath(path)); rel=p.relative_to(scope)
    if not rel.parts or any(BLOCK_NAME.search(x) or x in ('.','..') for x in rel.parts) or p.suffix.lower() not in AUTO_EXTS: raise ValueError('Not an approved public text export')
    no_links(p)
    if p.resolve()!=p or not p.is_file() or p.stat().st_nlink>1 or p.stat().st_size>AUTO_MAX: raise ValueError('Invalid public export')
    b=p.read_bytes()
    if len(b)>AUTO_MAX: raise ValueError('Public export too large')
    t=b.decode('utf-8-sig'); check_text(t)
    return b,str(rel)

def check_text(t):
    if not t.strip() or any(ord(c)<32 and c not in '\t\r\n' for c in t) or SECRET.search(t): raise ValueError('Empty, binary or potential secret in public export; automatic transfer blocked')

def check_auto(d,j):
    if j.get('mode')!='auto' or j.get('policy')!=VERSION: raise ValueError('Manual or outdated job')
    scope=auto_scope(); b,_=auto_bytes(scope/j['prompt_source']); text=b.decode('utf-8-sig').replace('\r\n','\n').replace('\r','\n')
    if text!=j['prompt']: raise ValueError('Prompt source changed')
    for n,f in enumerate(j['files']):
        source=scope/f['source']; b,_=auto_bytes(source); stored=(d/f'{n}.bin').read_bytes()
        ext=source.suffix.lower(); expected_name=source.stem+'.txt' if ext in {'.wiki','.wikitext','.md'} else source.name
        if f['name']!=expected_name or f['mime']!=MIMES[ext]: raise ValueError('Attachment metadata changed')
        if b!=stored or hashlib.sha256(b).hexdigest()!=f['sha256'] or len(b)!=f['size']: raise ValueError('Attachment source changed')
    if sum(f['size'] for f in j['files'])>2*1024*1024: raise ValueError('Automatic job too large')

def active_session(m):
    if not AUTO_SESSION or time.monotonic()>AUTO_SESSION['expires'] or not secrets.compare_digest(str(m.get('session','')),AUTO_SESSION['id']): raise ValueError('Auto session closed or expired')
    return AUTO_SESSION

MAX_FILE = 8 * 1024 * 1024
MAX_TOTAL = 12 * 1024 * 1024
CHUNK = 256 * 1024
MAX_TEXT = 120_000
MIMES = {'.txt':'text/plain','.md':'text/plain','.wikitext':'text/plain','.wiki':'text/plain','.json':'application/json','.csv':'text/csv','.pdf':'application/pdf','.png':'image/png','.jpg':'image/jpeg','.jpeg':'image/jpeg','.webp':'image/webp'}

def atomic(p, data):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp=p.with_name(p.name+'.'+secrets.token_hex(8)+'.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
    os.replace(tmp,p)

def read(p): return json.loads(p.read_text(encoding='utf-8'))
def jobdir(id):
    if not isinstance(id,str) or not re.fullmatch('[a-f0-9]{32}',id): raise ValueError('Invalid job ID')
    return ROOT/JOBS/id

def submit(prompt, attachments, auto=False, prompt_path=None, target="ai-studio"):
    target=provider(target)
    prompt_source=None
    if auto:
        if prompt_path is None: raise ValueError("Automatic mode requires --prompt-file in public-outbox")
        b,prompt_source=auto_bytes(prompt_path); prompt=b.decode("utf-8-sig").replace("\r\n","\n").replace("\r","\n")
    if not isinstance(prompt,str) or not prompt.strip() or len(prompt.encode("utf-8"))>MAX_TEXT: raise ValueError('Prompt empty or too large')
    if len(attachments)>10: raise ValueError('Maximum 10 attachments')
    id=uuid.uuid4().hex; d=jobdir(id); d.mkdir(parents=True)
    files=[]; total=0; names=set()
    try:
        for n, path in enumerate(attachments):
            p=Path(path); ext=p.suffix.lower()
            if ext not in MIMES or p.name.startswith('.') or not p.is_file(): raise ValueError('Unsupported attachment: '+p.name)
            if p.stat().st_size>MAX_FILE: raise ValueError('Attachment exceeds 8 MiB')
            data,source=auto_bytes(p) if auto else (p.read_bytes(),None); total+=len(data)
            if len(data)>MAX_FILE or total>MAX_TOTAL: raise ValueError('Attachment size limit exceeded')
            name=p.stem+'.txt' if ext in {'.wiki','.wikitext','.md'} else p.name
            if name.casefold() in names: raise ValueError('Duplicate upload filename: '+name)
            names.add(name.casefold()); (d/f'{n}.bin').write_bytes(data)
            files.append(dict(name=name,size=len(data),mime=MIMES[ext],sha256=hashlib.sha256(data).hexdigest(),**({"source":source} if auto else {})))
        if auto and total>2*1024*1024: raise ValueError('Automatic job too large')
        atomic(d/'job.json',dict(id=id,prompt=prompt,files=files,created=time.time(),provider=target,mode='auto' if auto else 'manual',**({'policy':VERSION,'prompt_source':prompt_source} if auto else {})))
        return id
    except BaseException:
        import shutil; shutil.rmtree(d,ignore_errors=True); raise

def state(d):
    if (d/'result.json').exists(): return read(d/'result.json')
    if (d/'claim.json').exists():
        event=read(d/'progress.json') if (d/'progress.json').exists() else {}
        return {'status':'claimed',**event}
    return {'status':'queued'}

def pending_jobs():
    """Read-only metadata; never display prompts, attachments or credentials."""
    jobs=[]
    for p in sorted((ROOT/JOBS).glob('*/job.json')):
        j=read(p); st=state(p.parent)
        if st['status'] in ('queued','claimed'):
            jobs.append({'id':j['id'],'provider':j.get('provider','ai-studio'),
                         'status':st['status'],'phase':st.get('phase')})
    return jobs

def stop_plan():
    return {'pid':os.getpid(),'build':BUILD,'repository':str(REPO),'queue':str(ROOT/JOBS),
            'active_provider':AUTO_SESSION['provider'] if AUTO_SESSION and time.monotonic()<AUTO_SESSION['expires'] else None,
            'pending_connections':sum(v['expires']>time.monotonic() for v in TICKETS.values()),
            'pending_jobs':pending_jobs()}

def shutdown_blockers(plan):
    """Stopped jobs remain quarantined; legacy servers still reject every claim."""
    reasons=[]
    if plan['active_provider']: reasons.append('Active session')
    if plan['pending_connections']: reasons.append('Pending connection')
    for job in plan['pending_jobs']:
        if job['status']=='claimed' and (job.get('phase')!='stopped' or plan['build'] not in {'0.5.3.7','0.5.3.8','0.5.3.9','0.5.4','0.5.4.1',BUILD}):
            reasons.append('Claimed job '+job['id']+' ('+str(job.get('phase') or 'unknown')+')')
    return reasons

def confirm_human(action, detail, phrase):
    print(json.dumps({'action':action,'impact':detail},ensure_ascii=False,indent=2),file=sys.stderr)
    if not sys.stdin.isatty():
        raise ValueError('Human confirmation required in an interactive terminal; no changes made. Do not automate input.')
    print('本人が内容を確認し、承認する場合だけ '+phrase+' と入力してください: ',end='',file=sys.stderr,flush=True)
    if input().strip()!=phrase:
        raise ValueError('Not approved; no changes made')

def port_in_use():
    import socket
    with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as sock:
        sock.settimeout(.5)
        return sock.connect_ex(('127.0.0.1',PORT))==0

def require_build(info):
    if info.get('build')!=BUILD:
        raise ValueError('Server build mismatch: '+str(info.get('build','unknown'))+' / '+BUILD+' (PID '+str(info.get('pid','unknown'))+'). Existing server preserved. Run stop-plan and request explicit human approval. Never kill processes.')

def dispatch(m):
    global AUTO_SESSION, STOP_SERVER
    op=m.get('op')
    if op=='ping': return {'version':VERSION,'build':BUILD,'pid':os.getpid(),'queue':str(ROOT),'repository':str(REPO),'active_provider':AUTO_SESSION['provider'] if AUTO_SESSION and time.monotonic()<AUTO_SESSION['expires'] else None,'extension_build':AUTO_SESSION.get('extension_build') if AUTO_SESSION and time.monotonic()<AUTO_SESSION['expires'] else None,'fresh_chat_per_job':bool(AUTO_SESSION and time.monotonic()<AUTO_SESSION['expires'] and AUTO_SESSION.get('fresh_chat_per_job'))}
    if op=='stop_plan': return {'plan':stop_plan()}
    if op=='stop_server':
        plan=stop_plan()
        if m.get('approved_plan')!=plan or m.get('confirmation')!='STOP '+str(plan['pid']):
            raise ValueError('Explicit human approval of the current stop plan is required')
        if shutdown_blockers(plan):
            raise ValueError('Shutdown blocked: '+ '; '.join(shutdown_blockers(plan)))
        STOP_SERVER=True; return {}
    if op=='launch_ticket':
        auto_scope(); target=provider(m.get('provider','ai-studio'))
        for k in list(TICKETS):
            if TICKETS[k]['expires']<time.monotonic(): del TICKETS[k]
        if TICKETS:
            ticket, entry = next(iter(TICKETS.items()))
            if entry['provider'] != target: raise ValueError('Another provider connection is pending; wait for ticket expiry')
            return {'ticket':ticket}
        if AUTO_SESSION and time.monotonic()<AUTO_SESSION['expires']: raise ValueError('Stop the existing session first')
        ticket=secrets.token_urlsafe(32); TICKETS[ticket]={'provider':target,'expires':time.monotonic()+120}
        return {'ticket':ticket}
    if op=='launch_pending': return {'pending': bool(TICKETS.get(m.get('ticket'), {}).get('expires',0)>time.monotonic())}
    if op=='preflight_event':
        p=provider(m.get('provider')); phase=m.get('phase'); previous=m.get('previous',''); reason=m.get('reason','')
        if phase not in PREFLIGHT_PHASES or (previous and previous not in PREFLIGHT_PHASES) or not isinstance(reason,str) or len(reason)>1000: raise ValueError('Invalid preflight event')
        # Diagnostics only; never grants permission, claims jobs or accepts payloads.
        if AUTO_SESSION and time.monotonic()<AUTO_SESSION['expires'] and phase!='authorized': raise ValueError('Active session; preflight unavailable')
        atomic(ROOT/PREFLIGHT,{'provider':p,'phase':phase,'previous':previous,'reason':reason,'updated':time.time()}); return {}
    if op=='session_event':
        phase=m.get('phase'); reason=m.get('reason',''); id=m.get('id'); prior=m.get('previous','')
        if phase not in PHASES or not isinstance(reason,str) or len(reason)>1000 or (prior and prior not in PHASES): raise ValueError('Invalid progress event')
        if id is not None:
            d=jobdir(id); j=read(d/'job.json'); c=read(d/'claim.json')
            if not secrets.compare_digest(str(m.get('token','')),c['token']) or c.get('session')!=m.get('session'): raise ValueError('Invalid event claim')
            if phase!='stopped': route(j,active_session(m))
        else:
            active_session(m)
        event={'phase':phase,'previous':prior,'reason':reason,'updated':time.time()}
        if id is not None: atomic(d/'progress.json',event)
        atomic(ROOT/EVENT,{'id':id,**event}); return {}
    if op=='auto_scope': return {'scope':str(auto_scope()),'repository':str(REPO)}
    if op=='auto_open':
        scope=auto_scope()
        if AUTO_SESSION and time.monotonic()<AUTO_SESSION['expires']: raise ValueError('Another automatic session is active')
        if m.get('client_build') is not None and m['client_build']!=BUILD: raise ValueError('Extension build mismatch')
        AUTO_SESSION={'id':secrets.token_hex(24),'expires':time.monotonic()+150,'provider':provider(m.get('provider','ai-studio')),'extension_build':m.get('client_build'),'fresh_chat_per_job':m.get('fresh_chat_per_job') is True and m.get('provider')=='ai-studio'}
        return {'session':AUTO_SESSION['id'],'scope':str(scope)}
    if op=='auto_heartbeat':
        active_session(m)['expires']=time.monotonic()+150; return {}
    if op=='auto_close':
        active_session(m); AUTO_SESSION=None; return {}
    if op in ('list','auto_list'):
        if op=='auto_list': session=active_session(m)
        jobs=[]
        for p in sorted((ROOT/JOBS).glob('*/job.json'),key=lambda p:p.stat().st_mtime):
            j=read(p); s=state(p.parent)['status']
            if s=='queued' and (op=='list' or (j.get('mode')=='auto' and j.get('provider','ai-studio')==session['provider'] and j.get('policy')==VERSION)): jobs.append(dict(id=j['id'],files=j['files'],preview=j['prompt'][:180],created=j['created'],mode=j.get('mode','manual'),provider=j.get('provider','ai-studio')))
        return {'jobs':jobs[:50]}
    d=jobdir(m.get('id')); j=read(d/'job.json')
    if op=='inspect': return {'job':j,'status':state(d)['status']}
    if op=='auto_inspect':
        route(j,active_session(m)); check_auto(d,j); return {'job':j,'status':state(d)['status']}
    if op in ('claim','auto_claim'):
        if op=='auto_claim':
            route(j,active_session(m)); check_auto(d,j)
        if state(d)['status']!='queued': raise ValueError('Job is not queued')
        token=secrets.token_hex(24)
        with (d/'claim.json').open('x',encoding='utf-8') as f: json.dump({'token':token,'session':m.get('session') if op=='auto_claim' else None},f)
        return {'token':token}
    if not (d/'claim.json').exists() or not secrets.compare_digest(str(m.get('token','')),read(d/'claim.json')['token']): raise ValueError('Invalid claim')
    if (d/'result.json').exists(): raise ValueError('Job already finished')
    if m.get('session') is not None:
        route(j,active_session(m))
        if read(d/'claim.json').get('session')!=m['session']: raise ValueError('Wrong auto session')
    if op in ('chunk','auto_validate') and read(d/'claim.json').get('session'):
        if not m.get('session'): raise ValueError('Auto session required for chunk')
        check_auto(d,j)
    if op=='auto_validate':
        route(j,active_session(m)); check_auto(d,j); return {}
    if op=='chunk':
        n=m.get('index'); off=m.get('offset')
        if type(n)!=int or not 0<=n<len(j['files']) or type(off)!=int or not 0<=off<=j['files'][n]['size']: raise ValueError('Invalid chunk')
        with (d/f'{n}.bin').open('rb') as f: f.seek(off); b=f.read(CHUNK)
        return {'data':base64.b64encode(b).decode('ascii'),'next':off+len(b)}
    if op=='finish':
        status=m.get('status'); result=m.get('text','')
        if status not in ('done','failed','cancelled') or not isinstance(result,str) or len(result.encode("utf-8"))>MAX_TEXT or (status=='done' and not result.strip()): raise ValueError('Invalid result')
        atomic(d/'result.json',{'status':status,'text':result,'finished':time.time()}); return {}
    raise ValueError('Unknown operation')

def make_server(port=PORT, pairing=None):
    """Loopback only; each run has a fresh random bearer token. No registry or service."""
    pairing = pairing or secrets.token_urlsafe(24)
    allowed_origin = re.compile(r'chrome-extension://[a-p]{32}\Z')
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(15)
        def log_message(self, *args):
            pass  # no prompts, tokens, or response content in logs
        def origin_ok(self):
            origin = self.headers.get('Origin')
            return origin is None or origin == f'http://127.0.0.1:{self.server.server_port}' or bool(allowed_origin.fullmatch(origin))
        def host_ok(self):
            return self.headers.get('Host') == f'127.0.0.1:{self.server.server_port}'
        def reply(self, status, data=None):
            body = b'' if data is None else json.dumps(data, ensure_ascii=False).encode('utf-8')
            self.send_response(status)
            origin = self.headers.get('Origin')
            if origin and allowed_origin.fullmatch(origin):
                self.send_header('Access-Control-Allow-Origin', origin)
                self.send_header('Vary', 'Origin')
                self.send_header('Access-Control-Allow-Headers', 'Authorization, Content-Type')
                self.send_header('Access-Control-Allow-Methods', 'POST, OPTIONS')
            self.send_header('Cache-Control','no-store')
            self.send_header('Content-Type','application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            if body: self.wfile.write(body)
        def do_OPTIONS(self):
            if self.path != '/rpc' or not self.host_ok() or not self.origin_ok():
                return self.reply(403, {'ok':False,'error':'Forbidden'})
            self.reply(204)
        def do_POST(self):
            if self.path != '/rpc' or not self.host_ok() or not self.origin_ok():
                return self.reply(403, {'ok':False,'error':'Forbidden'})
            supplied = self.headers.get('Authorization','').encode('utf-8')
            if self.headers.get('Content-Type','').split(';')[0].strip().lower() != 'application/json' or self.headers.get('Transfer-Encoding'):
                return self.reply(415, {'ok':False,'error':'JSON required'})
            try:
                n=int(self.headers.get('Content-Length','0'))
                if not 0<n<=1_000_000: raise ValueError('Invalid request length')
                m=json.loads(self.rfile.read(n))
                if not isinstance(m,dict): raise ValueError('Invalid request')
                authenticated=secrets.compare_digest(supplied, ('Bearer '+pairing).encode('utf-8'))
                if m.get('op') in ('exchange_ticket','exchange_pending'):
                    origin=self.headers.get('Origin')
                    if origin not in (EXTENSION_ORIGIN, f'http://127.0.0.1:{self.server.server_port}'):
                        return self.reply(403, {'ok':False,'error':'Forbidden launch origin'})
                    if origin==EXTENSION_ORIGIN and m.get('client_build')!=BUILD:
                        return self.reply(409, {'ok':False,'error':'Extension build mismatch; reload the correct extension after human approval'})
                    if m['op']=='exchange_pending':
                        if origin!=EXTENSION_ORIGIN: return self.reply(403, {'ok':False,'error':'Forbidden pending connection origin'})
                        for k in list(TICKETS):
                            if TICKETS[k]['expires']<=time.monotonic(): del TICKETS[k]
                        if not TICKETS: return self.reply(200, {'ok':True,'pending':False})
                        ticket=next(iter(TICKETS))
                    else: ticket=m.get('ticket')
                    entry=TICKETS.pop(ticket,None) if isinstance(ticket,str) else None
                    if not entry or time.monotonic()>entry['expires']:
                        return self.reply(401, {'ok':False,'error':'Launch ticket invalid or expired'})
                    result={'pairing':pairing,'provider':entry['provider'],'version':VERSION}
                elif not authenticated:
                    return self.reply(401, {'ok':False,'error':'Pairing code invalid'})
                else:
                    if m.get('op')=='stop_server' and self.headers.get('Origin') is not None:
                        return self.reply(403, {'ok':False,'error':'Browser cannot stop server'})
                    result=dispatch(m)
                self.reply(200, {'ok':True,**result})
            except Exception as e:
                self.reply(400, {'ok':False,'error':str(e)})
    server=HTTPServer(('127.0.0.1',port),Handler)
    return server,pairing

def serve(port, minutes):
    if not 0<=minutes<=240: raise ValueError('Minutes must be 0–240; 0 means until stopped')
    server,pairing=make_server(port)
    server.timeout=1
    control=ROOT/CONTROL
    try:
        control.parent.mkdir(parents=True,exist_ok=True)
        no_links(control.parent)
        if control.exists(): no_links(control)
        # Atomic replacement; private on POSIX, inherits queue ACL on Windows.
        tmp=control.with_name('.connection-'+secrets.token_hex(8))
        fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,'w',encoding='utf-8') as f: json.dump({'pairing':pairing,'version':VERSION,'queue':str(ROOT)},f)
        os.replace(tmp,control)
        atomic(ROOT/PREFLIGHT,{'phase':'server-started','updated':time.time()})
    except BaseException:
        server.server_close(); raise
    print(f'Portable bridge: http://127.0.0.1:{server.server_port}\nPairing code: {pairing}\nQueue: {ROOT}\nStop: Ctrl+C / limit {minutes} minutes (0 = no time limit)',flush=True)
    until=time.monotonic()+minutes*60 if minutes else float("inf")
    try:
        while time.monotonic()<until and not STOP_SERVER: server.handle_request()
    except KeyboardInterrupt: pass
    finally:
        server.server_close()
        try:
            if read(control).get('pairing')==pairing: control.unlink()
        except (OSError,ValueError): pass
    return 0

def local_rpc(key,op,**args):
    import urllib.request
    req=urllib.request.Request(f'http://127.0.0.1:{PORT}/rpc',data=json.dumps({'op':op,**args}).encode(),headers={'Authorization':'Bearer '+key,'Content-Type':'application/json'})
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),_NoRedirect())
    with opener.open(req,timeout=2) as r: result=json.load(r)
    if not result.get('ok'): raise ValueError(result.get('error','Local bridge error'))
    return result

from urllib.request import HTTPRedirectHandler
class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None

def running_connection():
    try:
        path=ROOT/CONTROL; no_links(path); c=read(path)
        if c.get('version')!=VERSION or c.get('queue')!=str(ROOT): return None
        r=local_rpc(c['pairing'],'ping')
        if r.get('version')!=VERSION or r.get('queue')!=str(ROOT) or r.get('repository')!=str(REPO): return None
        return c['pairing'],r
    except (OSError,ValueError,KeyError): return None

def ensure_server():
    import subprocess
    auto_scope()
    c=running_connection()
    if c:
        require_build(c[1]); return c
    if port_in_use():
        raise ValueError('Port 17387 is occupied by an unverified server. No process stopped. Ask user to review before any shutdown.')
    flags={'creationflags':subprocess.DETACHED_PROCESS|subprocess.CREATE_NEW_PROCESS_GROUP} if os.name=='nt' else {'start_new_session':True}
    process=subprocess.Popen([sys.executable,str(Path(__file__).resolve()),'serve'],cwd=str(REPO),stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,**flags)
    for _ in range(40):
        c=running_connection()
        if c:
            require_build(c[1]); return c
        if process.poll() is not None: break
        time.sleep(.15)
    raise ValueError('Cannot start local server. Existing processes preserved; inspect status and ask user before any stop or restart.')

def chrome_path():
    import shutil
    if os.name=='nt':
        import winreg
        for root in (winreg.HKEY_CURRENT_USER,winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(root,r'SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe') as k:
                    p=Path(winreg.QueryValue(k,None))
                    if p.is_file(): return str(p)
            except OSError: pass
        for env in ('PROGRAMFILES','PROGRAMFILES(X86)','LOCALAPPDATA'):
            if os.environ.get(env):
                p=Path(os.environ[env])/'Google/Chrome/Application/chrome.exe'
                if p.is_file(): return str(p)
    for name in ('chrome.exe','google-chrome','google-chrome-stable','chromium','chromium-browser'):
        p=shutil.which(name)
        if p: return p
    raise ValueError('Chrome not found. Use the manual connection fallback.')

def connect(target):
    import subprocess
    key,info=ensure_server()
    if info.get('active_provider')==target:
        print('Session already authorized: '+target); return 0
    if info.get('active_provider'): raise ValueError('Another provider is authorized. Preserve the existing session; ask the user before stopping it in the dashboard.')
    ticket=local_rpc(key,'launch_ticket',provider=target)['ticket']
    # Let an already-open dashboard claim the pending request first.
    for _ in range(6):
        time.sleep(.4)
        if not local_rpc(key,'launch_pending',ticket=ticket)['pending']:
            print('Dashboard connected. Approve the dedicated target tab once.');return 0
    try:
        chrome=chrome_path()
        url=EXTENSION_ORIGIN+'/dashboard.html#ticket='+ticket
        subprocess.Popen([chrome,'--new-tab',url],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    except (OSError,ValueError):
        print('Chrome could not be launched automatically. Click the AI Studio Writing Bridge extension icon; it will connect without a code.');return 0
    print('Chrome launch requested. If no dashboard opens, click the AI Studio Writing Bridge icon within 2 minutes. Approve the dedicated target tab once.');return 0

def cli():
    p=argparse.ArgumentParser(description=__doc__); sub=p.add_subparsers(dest='cmd',required=True)
    s=sub.add_parser('submit'); g=s.add_mutually_exclusive_group(required=True); g.add_argument('--prompt');g.add_argument('--prompt-file');s.add_argument('--attach',action='append',default=[]);s.add_argument('--auto',action='store_true');s.add_argument('--provider',choices=sorted(PROVIDERS),default='ai-studio')
    for name in ('status','wait','purge','abandon'):
        s=sub.add_parser(name);s.add_argument('id')
        if name=='wait': s.add_argument('--output',required=True);s.add_argument('--timeout',type=int,default=180)
    sub.add_parser('list'); sub.add_parser('doctor'); sub.add_parser('connection-status'); sub.add_parser('update-check',help='Read-only: exit 0 only when the current bridge port is free'); sv=sub.add_parser('serve'); sv.add_argument('--port',type=int,choices=[PORT],default=PORT);sv.add_argument('--minutes',type=int,default=0)
    sub.add_parser('stop-plan',help='Read-only shutdown impact report'); sub.add_parser('stop-server',help='Human-only interactive approved graceful shutdown')
    co=sub.add_parser('connect');co.add_argument('--provider',choices=sorted(PROVIDERS),default='ai-studio')
    a=p.parse_args()
    if a.cmd=='connect': return connect(a.provider)
    if a.cmd=='update-check':
        c=running_connection(); occupied=bool(c) or port_in_use()
        info=c[1] if c else {}
        print(json.dumps({'ready_to_update':not occupied,'port':PORT,'server_build':info.get('build'),'server_pid':info.get('pid'),'active_provider':info.get('active_provider'),'pending_jobs':pending_jobs(),'note':'No process or job changed. If occupied, run stop-plan; ask for explicit human approval before stopping.'},ensure_ascii=False))
        return 6 if occupied else 0
    if a.cmd in ('stop-plan','stop-server'):
        c=running_connection()
        if not c:
            if a.cmd=='stop-plan':
                print(json.dumps({'connected':False,'port_occupied':port_in_use(),'pending_jobs':pending_jobs()},ensure_ascii=False)); return 0
            raise ValueError('No matching server found; nothing stopped')
        if c[1].get('build') not in GUARDED_STOP_BUILDS:
            print(json.dumps({'server_build':c[1].get('build'),'pid':c[1].get('pid'),'active_provider':c[1].get('active_provider'),'pending_jobs':pending_jobs(),'note':'Older server: no automated stop; ask user to review and stop manually.'},ensure_ascii=False))
            if a.cmd=='stop-plan': return 0
            raise ValueError('Older server preserved; manual human-approved stop only')
        plan=local_rpc(c[0],'stop_plan')['plan']
        if (plan.get('pid')!=c[1].get('pid') or plan.get('build')!=c[1].get('build') or plan.get('repository')!=str(REPO) or plan.get('queue')!=str(ROOT/JOBS)):
            raise ValueError('Server identity changed or does not match this repository; no stop performed')
        if a.cmd=='stop-plan': print(json.dumps(plan,ensure_ascii=False)); return 0
        if shutdown_blockers(plan):
            print(json.dumps(plan,ensure_ascii=False),file=sys.stderr)
            raise ValueError('Shutdown blocked: '+ '; '.join(shutdown_blockers(plan))+'; no stop performed')
        phrase='STOP '+str(plan['pid'])
        confirm_human('stop-server',plan,phrase)
        local_rpc(c[0],'stop_server',approved_plan=plan,confirmation=phrase)
        for _ in range(30):
            if not port_in_use():
                print('Local server stopped gracefully; jobs preserved'); return 0
            time.sleep(.1)
        print('Shutdown requested, but port is still occupied. Do not restart or kill; run update-check.',file=sys.stderr); return 6
    if a.cmd=='serve': return serve(a.port,a.minutes)
    if a.cmd=='connection-status':
        c=running_connection(); event=read(ROOT/EVENT) if (ROOT/EVENT).exists() else None; preflight=read(ROOT/PREFLIGHT) if (ROOT/PREFLIGHT).exists() else None; print(json.dumps({'version':VERSION,'build':BUILD,'server_build':c[1].get('build','0.5.3') if c else None,'server_pid':c[1].get('pid') if c else None,'build_match':bool(c and c[1].get('build')==BUILD),'port':PORT,'connected':bool(c),'port_occupied':bool(c) or port_in_use(),'active_provider':c[1].get('active_provider') if c else None,'extension_build':c[1].get('extension_build') if c else None,'fresh_chat_per_job':bool(c and c[1].get('fresh_chat_per_job')),'preflight':preflight,'last_event':event},ensure_ascii=False));return (0 if c[1].get('build')==BUILD else 6) if c else (6 if port_in_use() else 3)
    if a.cmd=='doctor': print(json.dumps({'version':VERSION,'queue':str(ROOT),'python':sys.version.split()[0]},ensure_ascii=False));return 0
    if a.cmd=='submit':
        if a.auto:
            c=running_connection()
            if c: require_build(c[1])
            elif port_in_use(): raise ValueError('Port occupied by unverified server; no job registered')
        if a.auto and not a.prompt_file: raise ValueError('--auto requires --prompt-file')
        prompt=a.prompt if a.prompt is not None else (None if a.auto else Path(a.prompt_file).read_text(encoding='utf-8-sig'))
        print(submit(prompt,a.attach,a.auto,a.prompt_file,a.provider));return 0
    if a.cmd=='list': print(json.dumps(dispatch({'op':'list'}),ensure_ascii=False));return 0
    d=jobdir(a.id); job=read(d/'job.json')
    if a.cmd=='status':
        st=state(d); print(json.dumps({'id':a.id,**{k:v for k,v in st.items() if k!='text'}},ensure_ascii=False));return 0
    if a.cmd in ('abandon','purge'):
        if port_in_use(): raise ValueError('Server is running or port occupied; preserve jobs and ask user before any shutdown')
        before=state(d)
        if a.cmd=='abandon' and before['status'] not in ('queued','claimed'): raise ValueError('Already finished')
        if a.cmd=='purge' and before['status']=='claimed': raise ValueError('Claimed job: review delivery before any cancellation')
        confirm_human(a.cmd,{'id':a.id,'status':before['status'],'provider':job.get('provider','ai-studio'),'phase':before.get('phase'),'note':'Local operation only; does not cancel Google-side work'},a.cmd.upper()+' '+a.id)
        if port_in_use() or state(d)!=before: raise ValueError('State changed; no changes made')
    if a.cmd=='abandon':
        if state(d)['status'] not in ('queued','claimed'): raise ValueError('Already finished')
        atomic(d/'result.json',{'status':'cancelled','text':'Abandoned locally; check AI Studio before retrying','finished':time.time()});return 0
    if a.cmd=='purge':
        if state(d)['status']=='claimed': raise ValueError('Active job: cancel in dashboard first')
        import shutil;shutil.rmtree(d);return 0
    until=time.monotonic()+a.timeout
    presend_until=time.monotonic()+150
    presend_phase=None
    queued_until=time.monotonic()+30
    next_check=0
    while True:
        s=state(d)
        if s['status']=='done':
            out=Path(a.output);out.parent.mkdir(parents=True,exist_ok=True)
            with out.open('x',encoding='utf-8',newline='') as f:f.write(s['text'])
            print(str(out));return 0
        if s['status'] in ('failed','cancelled'): print(s.get('text',''),file=sys.stderr);return 2
        if s.get('phase')=='stopped': print(json.dumps(s,ensure_ascii=False),file=sys.stderr);return 4
        now=time.monotonic()
        if job.get('mode')=='auto':
            if now>=next_check:
                conn=running_connection(); next_check=now+5
                active=conn[1].get('active_provider') if conn else None
                if conn and conn[1].get('build')!=BUILD:
                    print('Server build mismatch; existing server and job preserved. Ask user before any shutdown.',file=sys.stderr);return 5
                if active!=job.get('provider','ai-studio'):
                    preflight=read(ROOT/PREFLIGHT) if (ROOT/PREFLIGHT).exists() else None
                    print(json.dumps({'id':a.id,'status':s['status'],'phase':s.get('phase'),'active_provider':active,'preflight':preflight,'reason':'No matching authorized session; check approval or stopped session. Do not resubmit.'},ensure_ascii=False),file=sys.stderr);return 5
            if s['status']=='queued' and now>=queued_until:
                print('Queued for 30s despite authorized session; check dashboard. Keep this job ID.',file=sys.stderr);return 5
            if s['status']=='claimed':
                phase=s.get('phase')
                if phase=='manual-attachment':
                    print(json.dumps({'id':a.id,'status':s['status'],'phase':phase,'reason':s.get('reason'),'action':'User: attach the specified files in Gemini and confirm in the dashboard. Then wait on the same job ID; no resubmit.'},ensure_ascii=False),file=sys.stderr);return 7
                if phase!=presend_phase:
                    presend_phase=phase;presend_until=now+150
                if phase not in ('send-clicked','capture','returned') and now>=presend_until:
                    print(json.dumps({'id':a.id,'status':s['status'],'phase':phase,'last_reason':s.get('reason'),'reason':'Pre-send phase timeout; check dashboard. Do not resubmit.'},ensure_ascii=False),file=sys.stderr);return 5
        if now>=until: print('Pending; reuse same job ID, do not resubmit.',file=sys.stderr);return 3
        time.sleep(1)
if __name__=='__main__':
    try: sys.exit(cli())
    except Exception as e: print(str(e),file=sys.stderr);sys.exit(1)
