import pathlib, tempfile, unittest, sys, os, time
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
import bridge as b
class Auto(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        for name in ('REPO','ROOT','AUTO_SESSION'): self.addCleanup(setattr,b,name,getattr(b,name))
        b.REPO=pathlib.Path(self.tmp.name).resolve();b.ROOT=b.REPO/'outputs'/'ai-studio-writing-bridge';b.AUTO_SESSION=None
        (b.REPO/'AGENTS.md').write_text('test');p=b.REPO/'tools/skills/shizuku-wiki';p.mkdir(parents=True);(p/'SKILL.md').write_text('test')
        self.scope=b.auto_scope();self.scope.mkdir(parents=True);self.prompt=self.scope/'prompt.txt';self.prompt.write_text('文章を推敲',encoding='utf-8');self.file=self.scope/'selected.json';self.file.write_text('{"text":"公開済み文章"}',encoding='utf-8')
    def submit(self,files=None):return b.submit(None,[self.file] if files is None else files,True,self.prompt)
    def open(self):return b.dispatch({'op':'auto_open'})['session']
    def claim(self,id,s):return b.dispatch({'op':'auto_claim','id':id,'session':s})['token']
    def test_studio_fresh_chat_capability_and_events(self):
        s=b.dispatch({'op':'auto_open','provider':'ai-studio','client_build':b.BUILD,'fresh_chat_per_job':True})['session']
        self.assertTrue(b.dispatch({'op':'ping'})['fresh_chat_per_job'])
        b.dispatch({'op':'session_event','session':s,'phase':'next-chat','previous':'returned'})
        b.dispatch({'op':'session_event','session':s,'phase':'chat-ready','previous':'next-chat'})
        b.dispatch({'op':'auto_close','session':s});self.assertFalse(b.dispatch({'op':'ping'})['fresh_chat_per_job'])
    def test_session_roundtrip_multiple_jobs(self):
        s=self.open()
        for _ in range(2):
            id=self.submit();t=self.claim(id,s);self.assertEqual(b.dispatch({'op':'chunk','id':id,'token':t,'session':s,'index':0,'offset':0})['next'],self.file.stat().st_size);b.dispatch({'op':'finish','id':id,'token':t,'session':s,'status':'done','text':'修正済み'})
        b.dispatch({'op':'auto_close','session':s});id=self.submit()
        with self.assertRaises(ValueError):self.claim(id,s)
    def test_wait_no_authorization_returns_without_resubmit(self):
        from unittest.mock import patch
        id=self.submit();out=self.root if hasattr(self,'root') else b.ROOT/'result.txt'
        with patch.object(b,'running_connection',return_value=None),patch.object(sys,'argv',['bridge.py','wait',id,'--output',str(out),'--timeout','2100']):
            self.assertEqual(b.cli(),5)
        self.assertEqual(b.state(b.jobdir(id))['status'],'queued')
    def test_wait_wrong_provider_returns_without_resubmit(self):
        from unittest.mock import patch
        id=self.submit()
        with patch.object(b,'running_connection',return_value=('test',{'active_provider':'gemini-task'})),patch.object(sys,'argv',['bridge.py','wait',id,'--output',str(b.ROOT/'result.txt'),'--timeout','2100']):
            self.assertEqual(b.cli(),5)
        self.assertEqual(b.state(b.jobdir(id))['status'],'queued')
    def test_wait_manual_attachment_returns_action_without_mutation(self):
        from unittest.mock import patch
        id=self.submit();s=self.open();t=self.claim(id,s)
        b.dispatch({'op':'session_event','id':id,'session':s,'token':t,'phase':'manual-attachment','previous':'staging','reason':'user file selection'})
        d=b.jobdir(id);before={x.name:x.read_bytes() for x in d.iterdir()}
        with patch.object(b,'running_connection',return_value=('test',{'build':b.BUILD,'active_provider':'ai-studio'})),patch.object(sys,'argv',['bridge.py','wait',id,'--output',str(b.ROOT/'result.txt'),'--timeout','2100']):
            self.assertEqual(b.cli(),7)
        self.assertEqual(before,{x.name:x.read_bytes() for x in d.iterdir()})
    def test_manual_job_not_auto(self):
        s=self.open();id=b.submit('手動',[])
        with self.assertRaises(ValueError):self.claim(id,s)
    def test_outside_and_secret(self):
        outside=b.REPO/'outside.txt';outside.write_text('test')
        with self.assertRaises(ValueError):self.submit([outside])
        self.file.write_text('api_key = '+ 'A'*24)
        with self.assertRaises(ValueError):self.submit()
        self.prompt.write_text('password: '+ 'B'*16)
        with self.assertRaises(ValueError):self.submit([])
    def test_binary_and_filename(self):
        f=self.scope/'photo.png';f.write_bytes(b'abc')
        with self.assertRaises(ValueError):self.submit([f])
        f=self.scope/'secret.txt';f.write_text('test')
        with self.assertRaises(ValueError):self.submit([f])
    def test_mutation(self):
        id=self.submit();s=self.open();self.file.write_text('changed')
        with self.assertRaises(ValueError):self.claim(id,s)
    def test_mutation_after_claim(self):
        id=self.submit();s=self.open();t=self.claim(id,s);self.file.write_text('changed')
        with self.assertRaises(ValueError):b.dispatch({'op':'chunk','id':id,'session':s,'token':t,'index':0,'offset':0})
    def test_expiry_and_wrong_session(self):
        id=self.submit();s=self.open();t=self.claim(id,s)
        with self.assertRaises(ValueError):b.dispatch({'op':'chunk','id':id,'token':t,'index':0,'offset':0})
        b.AUTO_SESSION['expires']=time.monotonic()-1
        with self.assertRaises(ValueError):b.dispatch({'op':'chunk','id':id,'token':t,'session':s,'index':0,'offset':0})
    def test_link(self):
        p=self.scope/'link.txt';outside=b.REPO/'outside.txt';outside.write_text('test')
        try:p.symlink_to(outside)
        except OSError:self.skipTest('symlinks unavailable')
        with self.assertRaises(ValueError):self.submit([p])
    def test_only_one_session(self):
        self.open()
        with self.assertRaises(ValueError):self.open()
    def test_scope_must_be_repo(self):
        b.ROOT=b.REPO/'outside'
        with self.assertRaises(ValueError):self.submit()
    def test_provider_routing(self):
        ids={p:b.submit(None,[self.file],True,self.prompt,p) for p in b.PROVIDERS}
        for target in sorted(b.PROVIDERS):
            session=b.dispatch({'op':'auto_open','provider':target})['session']
            jobs=b.dispatch({'op':'auto_list','session':session})['jobs']
            self.assertEqual([j['id'] for j in jobs],[ids[target]])
            for other in b.PROVIDERS-{target}:
                for op in ('auto_inspect','auto_claim'):
                    with self.assertRaises(ValueError):b.dispatch({'op':op,'id':ids[other],'session':session})
            b.dispatch({'op':'auto_close','session':session})
    def test_unknown_provider(self):
        with self.assertRaises(ValueError):b.submit(None,[],True,self.prompt,'unknown')
        with self.assertRaises(ValueError):b.dispatch({'op':'auto_open','provider':'unknown'})
    def test_old_auto_jobs_not_routed(self):
        id=self.submit();path=b.jobdir(id)/'job.json';j=b.read(path);j['policy']='0.3.0';b.atomic(path,j)
        s=self.open();self.assertEqual(b.dispatch({'op':'auto_list','session':s})['jobs'],[])
        with self.assertRaises(ValueError):self.claim(id,s)
    def test_stopped_claim_reports_phase_without_requeue(self):
        id=self.submit([]);s=self.open();t=self.claim(id,s)
        event={'op':'session_event','id':id,'token':t,'session':s}
        b.dispatch({**event,'phase':'send-attempt','previous':'ready'})
        self.assertEqual(b.state(b.jobdir(id))['phase'],'send-attempt')
        b.dispatch({**event,'phase':'stopped','previous':'send-attempt','reason':'document changed'})
        self.assertEqual(b.state(b.jobdir(id))['status'],'claimed')
        self.assertEqual(b.state(b.jobdir(id))['previous'],'send-attempt')
        self.assertEqual(b.read(b.ROOT/b.EVENT)['reason'],'document changed')
        self.assertEqual(b.dispatch({'op':'auto_list','session':s})['jobs'],[])
        b.dispatch({'op':'auto_close','session':s})
    def test_event_wrong_token_rejected(self):
        id=self.submit([]);s=self.open();self.claim(id,s)
        with self.assertRaises(ValueError):b.dispatch({'op':'session_event','id':id,'token':'wrong','session':s,'phase':'stopped'})
        self.assertFalse((b.jobdir(id)/'progress.json').exists())
if __name__=='__main__':unittest.main()
