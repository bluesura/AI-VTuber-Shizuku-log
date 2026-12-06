import sys, tempfile, unittest, pathlib, json, base64, hashlib, subprocess, os, threading, urllib.request, urllib.error
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
import bridge
class Bridge(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=pathlib.Path(self.tmp.name);self.orig=bridge.ROOT;bridge.ROOT=self.root/'queue';self.addCleanup(setattr,bridge,'ROOT',self.orig)
    def test_roundtrip(self):
        f=self.root/'原稿.md';data=('テスト文章'*100000).encode();f.write_bytes(data);id=bridge.submit('推敲', [f]);j=bridge.dispatch({'op':'inspect','id':id})['job'];self.assertEqual(j['files'][0]['name'],'原稿.txt');self.assertEqual(j['files'][0]['sha256'],hashlib.sha256(data).hexdigest());token=bridge.dispatch({'op':'claim','id':id})['token'];off=0;result=b''
        while off<len(data):
            r=bridge.dispatch({'op':'chunk','id':id,'token':token,'index':0,'offset':off});result+=base64.b64decode(r['data']);off=r['next']
        self.assertEqual(result,data);bridge.dispatch({'op':'finish','id':id,'token':token,'status':'done','text':'修正結果'});self.assertEqual(bridge.state(bridge.jobdir(id))['text'],'修正結果')
        with self.assertRaises(ValueError):bridge.dispatch({'op':'finish','id':id,'token':token,'status':'done','text':'overwrite'})
    def test_claim_and_bad_token(self):
        id=bridge.submit('a',[]);bridge.dispatch({'op':'claim','id':id})
        with self.assertRaises(ValueError):bridge.dispatch({'op':'claim','id':id})
        with self.assertRaises(ValueError):bridge.dispatch({'op':'finish','id':id,'token':'bad','status':'done','text':'x'})
        with self.assertRaises(ValueError):bridge.jobdir('../secret')
    def test_bad_attachment(self):
        f=self.root/'secret.env';f.write_text('x')
        with self.assertRaises(ValueError):bridge.submit('x',[f])
        self.assertEqual(bridge.dispatch({'op':'list'})['jobs'],[])
    def test_http_pairing(self):
        server,key=bridge.make_server(0)
        t=threading.Thread(target=server.serve_forever,daemon=True);t.start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        url=f'http://127.0.0.1:{server.server_port}/rpc'
        def request(key,origin='chrome-extension://'+'a'*32,op='ping'):
            req=urllib.request.Request(url,data=json.dumps({'op':op}).encode(),headers={'Authorization':'Bearer '+key,'Content-Type':'application/json','Origin':origin})
            with urllib.request.urlopen(req,timeout=3) as r: return json.load(r),r.headers
        with self.assertRaises(urllib.error.HTTPError) as e: request('bad')
        self.assertEqual(e.exception.code,401)
        with self.assertRaises(urllib.error.HTTPError) as e: request(key,'https://untrusted.example')
        self.assertEqual(e.exception.code,403)
        r,h=request(key);self.assertTrue(r['ok']);self.assertEqual(h['Access-Control-Allow-Origin'],'chrome-extension://'+'a'*32)
        bridge.submit('文章',[]);r,_=request(key,op='list');self.assertEqual(len(r['jobs']),1)
    def test_preflight_does_not_authorize_or_claim(self):
        id=bridge.submit('public test',[])
        bridge.dispatch({'op':'preflight_event','provider':'gemini-task','phase':'approval-failed','previous':'task-settings','reason':'check required'})
        self.assertEqual(bridge.read(bridge.ROOT/bridge.PREFLIGHT)['previous'],'task-settings')
        self.assertEqual(bridge.state(bridge.jobdir(id))['status'],'queued')
        with self.assertRaises(ValueError): bridge.dispatch({'op':'preflight_event','provider':'gemini-task','phase':'invented'})
    def test_wait_new_file(self):
        id=bridge.submit('a',[]);token=bridge.dispatch({'op':'claim','id':id})['token'];bridge.dispatch({'op':'finish','id':id,'token':token,'status':'done','text':'日本語'});env={**os.environ,'AI_STUDIO_BRIDGE_HOME':str(bridge.ROOT)};out=self.root/'answer.txt';cmd=[sys.executable,bridge.__file__,'wait',id,'--output',str(out)];self.assertEqual(subprocess.run(cmd,env=env,capture_output=True).returncode,0);self.assertEqual(out.read_text(encoding='utf8'),'日本語');self.assertEqual(subprocess.run(cmd,env=env,capture_output=True).returncode,1)
if __name__=='__main__':unittest.main()
