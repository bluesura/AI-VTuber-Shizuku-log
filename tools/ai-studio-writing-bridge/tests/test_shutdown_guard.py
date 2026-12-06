"""Approval guard regression tests; all process/network actions mocked or local."""
import pathlib, sys, tempfile, unittest
from unittest.mock import patch
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
import bridge as b

class ShutdownGuard(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        for n in ('ROOT','REPO','AUTO_SESSION','TICKETS','STOP_SERVER'):
            self.addCleanup(setattr,b,n,getattr(b,n))
        b.REPO=pathlib.Path(self.tmp.name); b.ROOT=b.REPO/'outputs'/'ai-studio-writing-bridge'
        b.AUTO_SESSION=None; b.TICKETS={}; b.STOP_SERVER=False
    def approved_stop(self,plan):
        return b.dispatch({'op':'stop_server','approved_plan':plan,'confirmation':'STOP '+str(plan['pid'])})
    def test_unapproved_rpc_refused(self):
        with self.assertRaises(ValueError): b.dispatch({'op':'stop_server'})
        self.assertFalse(b.STOP_SERVER)
    def test_approved_stop_keeps_queued(self):
        id=b.submit('public test',[]); plan=b.stop_plan()
        self.assertEqual(plan['pending_jobs'][0]['id'],id)
        self.approved_stop(plan); self.assertTrue(b.STOP_SERVER)
        self.assertEqual(b.state(b.jobdir(id))['status'],'queued')
    def test_claimed_job_blocks_stop(self):
        id=b.submit('test',[]);b.dispatch({'op':'claim','id':id})
        with self.assertRaises(ValueError):self.approved_stop(b.stop_plan())
        self.assertFalse(b.STOP_SERVER)
    def test_stopped_claim_allows_approved_shutdown_without_mutation(self):
        id=b.submit('test',[]); token=b.dispatch({'op':'claim','id':id})['token']
        b.dispatch({'op':'session_event','id':id,'token':token,'phase':'stopped','previous':'ready','reason':'fixture stopped'})
        d=b.jobdir(id); before={p.name:p.read_bytes() for p in d.iterdir()}
        self.approved_stop(b.stop_plan());self.assertTrue(b.STOP_SERVER)
        self.assertEqual(before,{p.name:p.read_bytes() for p in d.iterdir()})
        self.assertEqual(b.state(d)['phase'],'stopped')
    def test_stopped_claim_cannot_override_active_session(self):
        import time
        id=b.submit('test',[]); token=b.dispatch({'op':'claim','id':id})['token']
        b.dispatch({'op':'session_event','id':id,'token':token,'phase':'stopped','reason':'fixture stopped'})
        b.AUTO_SESSION={'provider':'ai-studio','expires':time.monotonic()+150}
        with self.assertRaises(ValueError): self.approved_stop(b.stop_plan())
        self.assertFalse(b.STOP_SERVER)
    def test_legacy_stopped_claim_remains_blocked(self):
        id=b.submit('test',[]); token=b.dispatch({'op':'claim','id':id})['token']
        b.dispatch({'op':'session_event','id':id,'token':token,'phase':'stopped','reason':'fixture stopped'})
        plan=b.stop_plan();plan['build']='0.5.3.5'
        self.assertTrue(b.shutdown_blockers(plan))
    def test_previous_054_build_is_eligible_for_guarded_stop(self):
        id=b.submit('test',[]);token=b.dispatch({'op':'claim','id':id})['token']
        b.dispatch({'op':'session_event','id':id,'token':token,'phase':'stopped','reason':'fixture stopped'})
        plan=b.stop_plan();plan['build']='0.5.4'
        self.assertIn('0.5.4',b.GUARDED_STOP_BUILDS)
        self.assertFalse(b.shutdown_blockers(plan))
        plan['active_provider']='gemini-task'
        self.assertTrue(b.shutdown_blockers(plan))
    def test_stopped_claim_requires_approval(self):
        id=b.submit('test',[]); token=b.dispatch({'op':'claim','id':id})['token']
        b.dispatch({'op':'session_event','id':id,'token':token,'phase':'stopped','reason':'fixture stopped'})
        with self.assertRaises(ValueError): b.dispatch({'op':'stop_server'})
        self.assertFalse(b.STOP_SERVER)
    def test_state_changed_after_approval(self):
        plan=b.stop_plan();b.submit('test',[])
        with self.assertRaises(ValueError):self.approved_stop(plan)
        self.assertFalse(b.STOP_SERVER)
    def test_active_session_blocks_stop(self):
        import time
        b.AUTO_SESSION={'provider':'ai-studio','expires':time.monotonic()+150}
        with self.assertRaises(ValueError):self.approved_stop(b.stop_plan())
        self.assertFalse(b.STOP_SERVER)
    def test_pending_connection_blocks_stop(self):
        import time
        b.TICKETS={'test':{'expires':time.monotonic()+120}}
        with self.assertRaises(ValueError):self.approved_stop(b.stop_plan())
        self.assertFalse(b.STOP_SERVER)
    def test_noninteractive_confirmation_refused(self):
        with patch.object(sys.stdin,'isatty',return_value=False),patch('builtins.input',side_effect=AssertionError('no prompt')):
            with self.assertRaises(ValueError):b.confirm_human('stop-server',{},'STOP 1')
    def test_denial_refused(self):
        with patch.object(sys.stdin,'isatty',return_value=True),patch('builtins.input',return_value='no'):
            with self.assertRaises(ValueError):b.confirm_human('stop-server',{},'STOP 1')
    def test_old_server_not_restarted(self):
        with patch.object(b,'auto_scope'),patch.object(b,'running_connection',return_value=('key',{'build':'0.5.3'})),patch('subprocess.Popen') as proc,patch.object(b,'local_rpc') as rpc:
            with self.assertRaisesRegex(ValueError,'mismatch'):b.ensure_server()
            proc.assert_not_called();rpc.assert_not_called()
    def test_unknown_port_preserved(self):
        with patch.object(b,'auto_scope'),patch.object(b,'running_connection',return_value=None),patch.object(b,'port_in_use',return_value=True),patch('subprocess.Popen') as proc:
            with self.assertRaisesRegex(ValueError,'occupied'):b.ensure_server()
            proc.assert_not_called()
    def test_legacy_cli_stop_refused(self):
        with patch.object(b,'running_connection',return_value=('key',{'build':'0.5.3'})),patch.object(sys,'argv',['bridge.py','stop-server']),patch.object(b,'local_rpc') as rpc:
            with self.assertRaises(ValueError):b.cli()
            rpc.assert_not_called()
    def test_job_mutations_noninteractive_blocked(self):
        id=b.submit('test',[])
        for cmd in ['abandon','purge']:
            with patch.object(sys.stdin,'isatty',return_value=False),patch.object(sys,'argv',['bridge.py',cmd,id]),patch.object(b,'port_in_use',return_value=False):
                with self.assertRaises(ValueError):b.cli()
            self.assertEqual(b.state(b.jobdir(id))['status'],'queued')
    def test_plan_only_metadata(self):
        b.submit('not in plan',[])
        self.assertNotIn('not in plan',str(b.stop_plan()))
    def test_cli_stop_needs_tty(self):
        plan=b.stop_plan()
        with patch.object(b,'running_connection',return_value=('key',{'build':b.BUILD,'pid':plan['pid']})),patch.object(sys,'argv',['bridge.py','stop-server']),patch.object(b,'local_rpc',return_value={'plan':plan}) as rpc,patch.object(sys.stdin,'isatty',return_value=False):
            with self.assertRaises(ValueError):b.cli()
            self.assertEqual([x.args[1] for x in rpc.call_args_list],['stop_plan'])

    def test_update_check_old_server_read_only(self):
        with patch.object(b,'running_connection',return_value=('key',{'build':'0.5.3.4','pid':123})),patch.object(sys,'argv',['bridge.py','update-check']),patch.object(b,'local_rpc') as rpc:
            self.assertEqual(b.cli(),6);rpc.assert_not_called()
    def test_update_check_free(self):
        with patch.object(b,'running_connection',return_value=None),patch.object(b,'port_in_use',return_value=False),patch.object(sys,'argv',['bridge.py','update-check']):
            self.assertEqual(b.cli(),0)
    def test_mismatch_status_nonzero(self):
        with patch.object(b,'running_connection',return_value=('key',{'build':'0.5.3.4','pid':123})),patch.object(sys,'argv',['bridge.py','connection-status']):
            self.assertEqual(b.cli(),6)
    def test_guarded_previous_server_stop_requires_human(self):
        plan=b.stop_plan();plan['build']='0.5.3.4'
        with patch.object(b,'running_connection',return_value=('key',{'build':plan['build'],'pid':plan['pid']})),patch.object(sys,'argv',['bridge.py','stop-server']),patch.object(b,'local_rpc',return_value={'plan':plan}) as rpc,patch.object(sys.stdin,'isatty',return_value=False):
            with self.assertRaisesRegex(ValueError,'Human confirmation'):b.cli()
            self.assertEqual([x.args[1] for x in rpc.call_args_list],['stop_plan'])
    def test_guarded_previous_server_graceful_approved(self):
        plan=b.stop_plan();plan['build']='0.5.3.4'
        with patch.object(b,'running_connection',return_value=('key',{'build':plan['build'],'pid':plan['pid']})),patch.object(sys,'argv',['bridge.py','stop-server']),patch.object(b,'local_rpc',side_effect=[{'plan':plan},{}]) as rpc,patch.object(sys.stdin,'isatty',return_value=True),patch('builtins.input',return_value='STOP '+str(plan['pid'])),patch.object(b,'port_in_use',return_value=False):
            self.assertEqual(b.cli(),0);self.assertEqual(rpc.call_args_list[-1].kwargs['approved_plan'],plan)
    def test_guarded_previous_server_identity_mismatch(self):
        plan=b.stop_plan();plan['build']='0.5.3.4'
        with patch.object(b,'running_connection',return_value=('key',{'build':plan['build'],'pid':plan['pid']+1})),patch.object(sys,'argv',['bridge.py','stop-server']),patch.object(b,'local_rpc',return_value={'plan':plan}) as rpc:
            with self.assertRaisesRegex(ValueError,'identity changed'):b.cli()
            self.assertEqual([x.args[1] for x in rpc.call_args_list],['stop_plan'])
