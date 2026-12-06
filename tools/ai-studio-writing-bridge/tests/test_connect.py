import base64,hashlib,json,pathlib,sys,tempfile,threading,time,unittest,urllib.request,urllib.error
from unittest.mock import patch
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
import bridge as b

class QuickConnect(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        for name in ('REPO','ROOT','AUTO_SESSION','TICKETS'):
            self.addCleanup(setattr,b,name,getattr(b,name))
        b.REPO=pathlib.Path(self.tmp.name).resolve(); b.ROOT=b.REPO/'outputs'/'ai-studio-writing-bridge'; b.AUTO_SESSION=None;b.TICKETS={}
        (b.REPO/'AGENTS.md').write_text('test');p=b.REPO/'tools/skills/shizuku-wiki';p.mkdir(parents=True);(p/'SKILL.md').write_text('test')
        self.server,self.key=b.make_server(0); threading.Thread(target=self.server.serve_forever,daemon=True).start()
        self.addCleanup(self.server.server_close); self.addCleanup(self.server.shutdown)
        self.origin=f'http://127.0.0.1:{self.server.server_port}'
    def call(self,op,key=None,origin=None,**kw):
        headers={'Content-Type':'application/json'}
        if origin==b.EXTENSION_ORIGIN: kw.setdefault('client_build',b.BUILD)
        if key:headers['Authorization']='Bearer '+key
        if origin:headers['Origin']=origin
        req=urllib.request.Request(self.origin+'/rpc',data=json.dumps({'op':op,**kw}).encode(),headers=headers)
        with urllib.request.urlopen(req,timeout=3) as r:return json.load(r)
    def ticket(self,provider='gemini-task'):return self.call('launch_ticket',key=self.key,provider=provider)['ticket']
    def reject(self,code,op,**kw):
        with self.assertRaises(urllib.error.HTTPError) as cm:self.call(op,**kw)
        self.assertEqual(cm.exception.code,code)
    def test_ticket_single_use_provider_bound(self):
        t=self.ticket();r=self.call('exchange_ticket',origin=b.EXTENSION_ORIGIN,ticket=t)
        self.assertEqual((r['provider'],r['pairing']),('gemini-task',self.key));self.assertIsNone(b.AUTO_SESSION)
        self.reject(401,'exchange_ticket',origin=b.EXTENSION_ORIGIN,ticket=t)
    def test_stale_extension_cannot_consume_ticket(self):
        t=self.ticket();self.reject(409,'exchange_ticket',origin=b.EXTENSION_ORIGIN,ticket=t,client_build='0.5.3.4')
        self.assertTrue(self.call('launch_pending',key=self.key,ticket=t)['pending'])
        self.assertEqual(self.call('exchange_ticket',origin=b.EXTENSION_ORIGIN,ticket=t)['provider'],'gemini-task')
    def test_origin_restrictions(self):
        t=self.ticket();self.reject(403,'exchange_ticket',origin='https://example.org',ticket=t)
        self.reject(403,'exchange_ticket',origin='chrome-extension://'+'a'*32,ticket=t)
        self.reject(403,'exchange_ticket',ticket=t)
        self.assertEqual(self.call('exchange_ticket',origin=self.origin,ticket=t)['provider'],'gemini-task')
    def test_expiration_and_no_unauthenticated_ticket(self):
        self.reject(401,'launch_ticket',provider='ai-studio');t=self.ticket();b.TICKETS[t]['expires']=time.monotonic()-1
        self.reject(401,'exchange_ticket',origin=b.EXTENSION_ORIGIN,ticket=t)
    def test_launch_key_matches_manifest(self):
        m=json.loads((pathlib.Path(b.__file__).parent/'extension/manifest.json').read_text())
        id=''.join(chr(97+int(c,16)) for c in hashlib.sha256(base64.b64decode(m['key'])).hexdigest()[:32])
        self.assertEqual(id,b.EXTENSION_ID);self.assertEqual(m['version'],b.BUILD)
    def test_connect_reuses_active_provider(self):
        with patch.object(b,'ensure_server',return_value=(self.key,{'active_provider':'ai-studio'})),patch.object(b,'chrome_path',side_effect=AssertionError('must not launch browser')):
            self.assertEqual(b.connect('ai-studio'),0)
            with self.assertRaises(ValueError):b.connect('gemini-task')
    def test_connect_launches_fixed_extension_not_google_with_ticket(self):
        with patch.object(b,'ensure_server',return_value=(self.key,{'active_provider':None})),patch.object(b,'chrome_path',return_value='chrome'),patch.object(b,'local_rpc',side_effect=lambda key,op,**kw: {'ticket':'TEST'} if op=='launch_ticket' else {'pending':True}),patch.object(b.time,'sleep'),patch('subprocess.Popen') as launch:
            self.assertEqual(b.connect('gemini-chat'),0)
            args=launch.call_args.args[0];self.assertEqual(args,['chrome','--new-tab',b.EXTENSION_ORIGIN+'/dashboard.html#ticket=TEST'])

    def test_open_dashboard_claims_pending_once(self):
        t=self.ticket('ai-studio')
        self.assertTrue(self.call('launch_pending',key=self.key,ticket=t)['pending'])
        self.reject(403,'exchange_pending',origin=self.origin)
        self.reject(403,'exchange_pending',origin='chrome-extension://'+'a'*32)
        self.reject(403,'exchange_pending')
        r=self.call('exchange_pending',origin=b.EXTENSION_ORIGIN)
        self.assertEqual((r['provider'],r['pairing'],r['version']),('ai-studio',self.key,b.VERSION))
        self.assertFalse(self.call('exchange_pending',origin=b.EXTENSION_ORIGIN)['pending'])
        self.assertFalse(self.call('launch_pending',key=self.key,ticket=t)['pending'])
        self.assertIsNone(b.AUTO_SESSION)
    def test_legacy_jobs_isolated(self):
        import uuid
        d=b.ROOT/'jobs'/uuid.uuid4().hex;d.mkdir(parents=True)
        (d/'job.json').write_text(json.dumps({'id':d.name,'prompt':'old','files':[],'mode':'auto','policy':'0.3.0'}))
        self.assertEqual(self.call('list',key=self.key)['jobs'],[])
        self.assertTrue((d/'job.json').exists())
    def test_reuses_pending_request(self):
        t=self.ticket('ai-studio');self.assertEqual(t,self.ticket('ai-studio'))
        self.reject(400,'launch_ticket',key=self.key,provider='gemini-task')
    def test_existing_dashboard_skips_browser_launch(self):
        with patch.object(b,'ensure_server',return_value=(self.key,{'active_provider':None})),patch.object(b,'local_rpc',side_effect=[{'ticket':'TEST'},{'pending':False}]),patch.object(b.time,'sleep'),patch.object(b,'chrome_path',side_effect=AssertionError('must not launch')):
            self.assertEqual(b.connect('ai-studio'),0)
    def test_actual_cli_rpc_headers(self):
        with patch.object(b,'PORT',self.server.server_port):
            self.assertEqual(b.local_rpc(self.key,'ping')['version'],b.VERSION)
