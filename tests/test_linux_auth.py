import pathlib,sys,threading,unittest,time
from unittest.mock import patch,MagicMock
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'app'))
import linux_auth,pam_auth
class LinuxAuthTests(unittest.TestCase):
    def test_missing_session_rejected_before_dispatch(self):
        with patch.object(linux_auth,'allowed') as allowed:
            self.assertFalse(linux_auth.handle({'action':'stop','actor':'alice'})['ok'])
            allowed.assert_not_called()
    def test_invalid_password_never_spawns_sudo(self):
        with patch.object(linux_auth.pam_auth,'authenticate',return_value=False), patch.object(linux_auth.subprocess,'Popen') as popen:
            self.assertFalse(linux_auth.handle({'action':'linux_login','username':'test-user','password':'incorrect'})['ok'])
            popen.assert_not_called()
    def test_expired_session_is_closed(self):
        p=MagicMock();linux_auth.SESSIONS['expired']={'expires':0,'process':p,'lock':__import__('threading').Lock(),'user':'alice'}
        self.assertFalse(linux_auth.handle({'action':'status','_session':'expired'})['ok'])
        p.stdin.close.assert_called_once()
    def signed_in(self,program):
        """A login whose worker is the given program, with a wait of half a second for its answers."""
        import subprocess
        worker=subprocess.Popen([sys.executable,'-c',program],stdin=subprocess.PIPE,stdout=subprocess.PIPE,bufsize=0)
        self.addCleanup(worker.stdout.close);self.addCleanup(worker.wait,10);self.addCleanup(worker.stdin.close)
        real=linux_auth.read_line
        for stub in [patch.dict(linux_auth.SESSIONS,{'s':{'expires':time.monotonic()+60,'process':worker,'lock':threading.Lock(),'user':'alice'}}),
                     patch.object(linux_auth,'allowed',return_value=True),patch.object(linux_auth,'read_line',lambda process,wait,*late:real(process,min(wait,.5),*late))]:
            stub.start();self.addCleanup(stub.stop)
        return worker
    def test_a_late_answer_is_not_given_to_the_next_request(self):
        self.signed_in('import json,sys,time\n'
            'for line in sys.stdin:\n'
            '    action=json.loads(line)["action"]\n'
            '    if action=="slow": time.sleep(1)\n'
            '    print(json.dumps({"ok":True,"data":action}),flush=True)\n')
        ask=lambda action:linux_auth.handle({'action':action,'_session':'s'})
        self.assertEqual(ask('status')['data'],'status')
        self.assertEqual(ask('slow'),{'ok':False,'error':'작업이 아직 끝나지 않았습니다. 결과는 작업 기록에서 확인하세요.'})
        time.sleep(.8)
        self.assertEqual([ask(action)['data'] for action in ['status','catalog','records']],['status','catalog','records'])
    def test_what_waits_behind_a_long_action_is_refused_and_not_done_later(self):
        self.signed_in('import json,sys,time\n'
            'done=[]\n'
            'for line in sys.stdin:\n'
            '    done.append(json.loads(line)["action"])\n'
            '    if done[-1]=="recreate": time.sleep(1.5)\n'
            '    print(json.dumps({"ok":True,"data":done}),flush=True)\n')
        ask=lambda action:linux_auth.handle({'action':action,'_session':'s'})
        first=threading.Thread(target=ask,args=('recreate',))
        with patch.object(linux_auth,'SOON',.2),patch.object(linux_auth,'LATER',.2):
            first.start();time.sleep(.1)
            # In another window of the same administrator, while the page of the first one still waits and after it has given up.
            self.assertEqual(ask('restart'),{'ok':False,'error':'다른 관리 작업이 진행 중입니다.'})
            first.join()
            self.assertEqual(ask('restart'),{'ok':False,'error':'다른 관리 작업이 진행 중입니다.'})
        time.sleep(1.2)
        self.assertEqual(ask('status')['data'],['recreate','status'])
    def test_a_page_waits_longer_for_an_ordinary_action_than_what_is_asked_again_anyway(self):
        self.signed_in('import json,sys,time\n'
            'for line in sys.stdin: time.sleep(.4);print(json.dumps({"ok":True,"data":json.loads(line)}),flush=True)\n')
        ask=lambda **more:linux_auth.handle({'action':'status','_session':'s',**more})
        with patch.object(linux_auth,'SOON',.1),patch.object(linux_auth,'LATER',2):
            first=threading.Thread(target=ask);first.start();time.sleep(.1)
            self.assertEqual(ask(_poll=True),{'ok':False,'error':linux_auth.BUSY})
            self.assertEqual(ask(_poll=False),{'ok':True,'data':{'action':'status'}})
            first.join()
        self.assertLess(linux_auth.PATIENCE,150)
    def test_signing_out_waits_for_no_action_and_leaves_no_worker(self):
        worker=self.signed_in('import json,sys,time\n'
            'for line in sys.stdin: time.sleep(1.5);print(json.dumps({"ok":True,"data":"x"*300000}),flush=True)\n')
        self.assertFalse(linux_auth.handle({'action':'recreate','_session':'s'})['ok'])
        began=time.monotonic()
        self.assertTrue(linux_auth.handle({'action':'linux_logout','_session':'s'})['ok'])
        self.assertLess(time.monotonic()-began,.9)
        # Its answer is larger than what a pipe holds, and nobody asked for it any more.
        self.assertEqual(worker.wait(10),0)
        for reader in threading.enumerate():
            if reader.daemon: reader.join(5)
    def test_a_long_answer_is_read_to_its_end(self):
        self.signed_in('import json,sys\n'
            'for line in sys.stdin: print(json.dumps({"ok":True,"data":json.loads(line)["action"]*400000}),flush=True)\n')
        self.assertEqual([len(linux_auth.handle({'action':action,'_session':'s'})['data']) for action in ['long','no']],[1600000,800000])
    def test_an_ended_worker_ends_the_login(self):
        self.signed_in('').wait(10)
        self.assertIn('다시 로그인하세요',linux_auth.handle({'action':'linux_session','_session':'s'})['error'])
    def test_restricted_sudo_rejected(self):
        user=MagicMock(pw_uid=1000,pw_shell='/bin/bash')
        with patch.object(linux_auth.pwd,'getpwnam',return_value=user),patch.object(linux_auth.spwd,'getspnam',return_value=MagicMock(sp_pwdp='hash')),patch.object(linux_auth.pam_auth,'authenticate',return_value=True),patch.object(linux_auth.subprocess,'run',return_value=MagicMock(returncode=1)):
            self.assertFalse(linux_auth.allowed('alice'))
    def test_locked_account_rejected(self):
        with patch.object(linux_auth.pwd,'getpwnam',return_value=MagicMock(pw_uid=1000,pw_shell='/bin/bash')),patch.object(linux_auth.spwd,'getspnam',return_value=MagicMock(sp_pwdp='!locked')):
            self.assertFalse(linux_auth.allowed('alice'))

    def test_account_and_actor_in_activity(self):
        import activity_view
        entry=activity_view.events({'events':[{'action':'identity_check','actor':'alice','result':'ok'}]})[0]
        self.assertEqual(entry['actor'],'alice')
    def test_navigation_uses_linux_session(self):
        base=(pathlib.Path(__file__).resolve().parents[1]/'app/templates/base.html').read_text(encoding='utf-8')
        self.assertNotIn('session.admin',base)
        self.assertIn('session.linux_token',base)

    def test_every_activity_action_renders(self):
        import activity_view
        for action in activity_view.ACTIONS:
            self.assertEqual(len(activity_view.events({'events':[{'action':action,'result':'ok'}]})),1)
