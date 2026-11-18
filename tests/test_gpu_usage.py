import pathlib
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'app'))
import gpu_usage

CID = 'a' * 64
OTHER = 'b' * 64
HEADER = '# gpu pid type sm mem enc dec jpg ofa fb ccpm command\n'


class AttributionTests(unittest.TestCase):
    def setUp(self):
        self.config = {'labs': {'lab': {'index': 0, 'indices': [0, 1], 'users': [
            {'name': 'alice', 'uid': 12001, 'container': 'shared'},
            {'name': 'bob', 'uid': 12002, 'container': 'shared'}]}}}
        self.objects = [{'Id': CID, 'Name': '/shared', 'State': {'Running': True}}]
        self.compute = 'GPU-a, 101, 64, /usr/bin/python\nGPU-a, 102, 32, /usr/bin/python\n'
        self.pmon = HEADER + '0 101 C 20 0 - - - - 64 0 python\n0 102 C 10 0 - - - - 32 0 python\n1 - - - - - - - - - - -\n'
        self.ids = {101: (CID, 12001, '100'), 102: (CID, 12002, '200')}
        self.inventory = '0, GPU-a, Disabled\n1, GPU-b, Disabled\n'
        self.calls = []

    def command(self, *args, **kwargs):
        self.calls.append(args)
        self.assertEqual(args[0], 'nvidia-smi')
        if args[1].startswith('--query-gpu='): return self.inventory
        if args[1].startswith('--query-compute-apps='): return self.compute
        if args[1] == 'pmon': return self.pmon
        self.fail('Unexpected command')

    def collect(self, identify=None):
        return gpu_usage.collect(self.config, self.objects, self.command, identify or self.ids.get)

    def account(self, result, name='alice', index=0):
        return next(d for a in result['accounts'] if a['user'] == name for d in a['devices'] if d['index'] == index)

    def test_shared_container_uses_uid_not_container_owner(self):
        result = self.collect()
        self.assertEqual(self.account(result)['memory_mib'], 64)
        self.assertEqual(self.account(result, 'bob')['memory_mib'], 32)
        self.assertEqual(self.account(result)['sm_max_percent'], 20)
        self.assertEqual(result['unassigned'], [])
        self.assertTrue(all(c[0] == 'nvidia-smi' for c in self.calls))

    def test_parallel_process_activity_is_not_summed(self):
        self.ids[102] = (CID, 12001, '200')
        result = self.collect()
        self.assertEqual(self.account(result)['memory_mib'], 96)
        self.assertEqual(self.account(result)['sm_max_percent'], 20)
        self.assertEqual(self.account(result)['process_count'], 2)

    def test_same_uid_different_container_stays_separate(self):
        self.config['labs']['other'] = {'index': 0, 'users': [{'name':'carol','uid':12001,'container':'other'}]}
        self.objects.append({'Id':OTHER,'Name':'/other','State':{'Running':True}})
        self.ids[102] = (OTHER, 12001, '200')
        result = self.collect()
        self.assertEqual(self.account(result)['memory_mib'],64)
        self.assertEqual(self.account(result,'carol')['memory_mib'],32)

    def test_zero_only_when_successfully_observed_idle(self):
        self.compute = ''
        self.pmon = HEADER + '0 - - - - - - - - - - -\n1 - - - - - - - - - - -\n'
        result=self.collect()
        self.assertEqual(self.account(result)['status'],'ok')
        self.assertEqual(self.account(result)['sm_max_percent'],0)
        self.assertEqual(self.account(result)['memory_mib'],0)
        self.pmon = 'unsupported'
        result=self.collect()
        self.assertEqual(self.account(result)['status'],'unavailable')
        self.assertIsNone(self.account(result)['memory_mib'])

    def test_unavailable_sm_is_not_zero_or_unattributed(self):
        self.pmon = self.pmon.replace('0 101 C 20','0 101 C -')
        result=self.collect()
        self.assertEqual(self.account(result)['status'],'partial')
        self.assertIsNone(self.account(result)['sm_max_percent'])
        self.assertEqual(self.account(result)['memory_mib'],64)
        self.assertEqual(result['unassigned'],[])

    def test_pid_reuse_is_not_assigned(self):
        calls={}
        def identify(pid):
            calls[pid]=calls.get(pid,0)+1
            return (CID,12001,str(calls[pid])) if pid==101 else self.ids.get(pid)
        result=self.collect(identify)
        self.assertEqual(result['unassigned'][0]['reason'],'identity_unverified')
        self.assertEqual(self.account(result)['status'],'unattributed')
        self.assertIsNone(self.account(result)['memory_mib'])

    def test_mps_gpu_is_kept_out_of_account_totals(self):
        self.compute += 'GPU-a, 103, 58, /usr/bin/nvidia-cuda-mps-server\n'
        self.ids[103]=(CID,12001,'300')
        result=self.collect()
        self.assertEqual(len(result['unassigned']),3)
        self.assertTrue(all(r['reason']=='mps' for r in result['unassigned']))
        self.assertEqual(self.account(result)['status'],'unattributed')
        self.assertIsNone(self.account(result)['sm_max_percent'])

    def test_unknown_root_or_duplicate_owner_never_guessed(self):
        for uid in [0,55555]:
            with self.subTest(uid=uid):
                self.ids[101]=(CID,uid,'100')
                result=self.collect()
                self.assertEqual(result['unassigned'][0]['reason'],'account_unverified')
        self.ids[101]=(CID,12001,'100')
        self.config['labs']['lab']['users'][1]['uid']=12001
        result=self.collect()
        self.assertTrue(result['unassigned'])

    def test_mig_memory_can_be_shown_without_claiming_sm_support(self):
        self.inventory=self.inventory.replace('0, GPU-a, Disabled','0, GPU-a, Enabled')
        result=self.collect()
        self.assertEqual(self.account(result)['memory_mib'],64)
        self.assertIsNone(self.account(result)['sm_max_percent'])

    def test_command_failure_does_not_break_other_telemetry(self):
        def fail(*args,**kwargs): raise subprocess.TimeoutExpired('nvidia-smi',10)
        result=gpu_usage.collect(self.config,self.objects,fail,self.ids.get)
        self.assertEqual(result['status'],'unavailable')
        self.assertIsNone(self.account(result)['process_count'])

    def test_missing_pmon_gpu_does_not_report_idle_activity(self):
        self.pmon = HEADER + '0 101 C 20 0 - - - - 64 0 python\n0 102 C 10 0 - - - - 32 0 python\n'
        self.assertEqual(self.account(self.collect(),index=1)['status'],'unavailable')

    def test_process_on_second_gpu_stays_on_correct_device(self):
        self.compute=self.compute.replace('GPU-a, 102','GPU-b, 102')
        self.pmon=self.pmon.replace('0 102','1 102')
        result=self.collect()
        self.assertEqual(self.account(result,'bob',1)['memory_mib'],32)
        self.assertEqual(self.account(result,'bob',0)['memory_mib'],0)


class IdentityTests(unittest.TestCase):
    def test_cgroup_uid_namespace_and_pid_start(self):
        with tempfile.TemporaryDirectory() as folder:
            proc=pathlib.Path(folder);p=proc/'101';p.mkdir()
            p.joinpath('stat').write_text('101 (python worker) S '+' '.join(['0']*18+['999','0']))
            p.joinpath('status').write_text('Uid:\t112001\t112001\t112001\t112001\n')
            p.joinpath('uid_map').write_text('0 100000 65536\n')
            p.joinpath('cgroup').write_text('0::/system.slice/docker-'+CID+'.scope\n')
            self.assertEqual(gpu_usage.identity(101,proc),(CID,12001,'999'))
            p.joinpath('cgroup').write_text('4:devices:/docker/'+CID+'\n')
            self.assertEqual(gpu_usage.identity(101,proc),(CID,12001,'999'))
            p.joinpath('cgroup').write_text('0::/system.slice/host.service\n')
            self.assertIsNone(gpu_usage.identity(101,proc))

    def test_missing_process_and_invalid_numbers(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNone(gpu_usage.identity(999,pathlib.Path(folder)))
        for value in ['-', '[N/A]', 'NaN', '-1', 'inf']:
            self.assertIsNone(gpu_usage.number(value))
