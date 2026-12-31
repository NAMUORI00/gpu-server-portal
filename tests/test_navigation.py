import datetime
import importlib.util
import json
import os
import sys
import pathlib
import re
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))


class NavigationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as folder:
            config = pathlib.Path(folder) / 'web.json'
            config.write_text(json.dumps({'secret': 'test-navigation-only'}))
            with patch.dict(os.environ, {'H200_WEB_CONFIG': str(config)}):
                spec = importlib.util.spec_from_file_location('navigation_web', ROOT / 'app/web.py')
                cls.web = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(cls.web)
        cls.web.app.testing = True
        # The isolated module name has no package root; bind its real templates.
        cls.web.app.jinja_loader.searchpath = [str(ROOT / 'app/templates')]

    def setUp(self):
        users = [dict(name=n, container='shared-box', status='running', port=2208) for n in ['alice', 'bob']]
        self.data = dict(labs=[dict(id='alpha', title='Alpha', writable=True, users=users, root_access=False, gpu=0, gpu_indices=[0])], gpus=[])
        self.catalog = dict(labs=[dict(id='alpha', title='Alpha', account_layout='shared',
            fingerprint='fingerprint', users=[dict(name=n, container='shared-box', hostname='shared-box', id='abc123', started='time', image='image:test') for n in ['alice', 'bob']])],
            available=[], maintenance=[], jobs=[], storage_limit=100)
        self.calls = []
        self.found = dict(events=[], total=0, page=1, pages=1)
        self.new_labs = dict(storage_max_gb=100, plans=[], jobs=[])
        self.stub = patch.object(self.web, 'call', side_effect=self.call)
        self.stub.start()
        self.addCleanup(self.stub.stop)
        self.web.notices.clear()
        self.client = self.web.app.test_client()
        with self.client.session_transaction() as session:
            session.update(linux_token='test-token', username='review', csrf='test-csrf', language='ko')

    def call(self, request):
        self.calls.append(request)
        action = request['action']
        if action == 'linux_session': return {'username': 'review'}
        if action == 'linux_login': return {'username': 'review', 'token': 'test-token'}
        if action == 'status': return self.data
        if action == 'catalog': return self.catalog
        if action == 'container_accounts': return dict(accounts=[], sudo=False)
        if action == 'files': raise ValueError('test only')
        if action == 'docker_detail': raise ValueError('컨테이너를 찾을 수 없습니다.')
        if action == 'provision_plans': return self.new_labs
        if action == 'provision_sources': return dict(bases=[], registered=[])
        if action == 'records' or request.get('alerts'): return self.found
        if request.get('trend'): return dict(step=900, points=[])
        if request.get('live'): return dict(lines={}, unmounted=[])
        if action in {'register', 'container_rename', 'provision_submit'}: return {'message': 'test only'}
        raise AssertionError('Unexpected action: ' + action)

    def test_a_refusal_without_a_reason_still_says_something(self):
        self.stub.stop()
        self.addCleanup(self.stub.start)
        with patch.object(self.web.socket, 'socket') as wire:
            wire.return_value.__enter__.return_value.makefile.return_value.readline.return_value = b'{"ok": false, "error": ""}\n'
            for action, words in [('grow', '디스크를 확장하지 못했습니다'), ('password', '관리 작업 실패')]:
                with self.subTest(action=action), self.web.app.test_request_context('/'):
                    with self.assertRaisesRegex(ValueError, words): self.web.call({'action': action})

    def test_what_a_page_asks_again_and_again_is_marked_and_writes_no_cookie(self):
        self.stub.stop()
        self.addCleanup(self.stub.start)
        sent, answers = [], {'linux_session': {'username': 'review'}, 'status': self.data, 'catalog': self.catalog, 'telemetry': {}}
        with patch.object(self.web.socket, 'socket') as wire:
            broker = wire.return_value.__enter__.return_value
            broker.sendall.side_effect = lambda line: sent.append(json.loads(line))
            broker.makefile.return_value.readline.side_effect = lambda _: (json.dumps(dict(ok=True, data=answers[sent[-1]['action']])) + '\n').encode()
            # A late answer would bring back the cookie of the time when the page asked.
            self.assertNotIn('Set-Cookie', self.client.get('/api/status').headers)
            self.client.get('/labs')
            # The file of the records is asked for by a person, who waits longer.
            self.client.get('/api/telemetry/usage.csv')
        self.assertEqual({(s['action'], s['_poll']) for s in sent if s['action'] != 'linux_session'}, {('status', True), ('status', False), ('telemetry', False)})

    def test_an_answer_that_was_cut_off_counts_as_a_lost_connection(self):
        self.stub.stop()
        self.addCleanup(self.stub.start)
        with patch.object(self.web.socket, 'socket') as wire, self.web.app.test_request_context('/'):
            for line in [b'', b'{"ok": true, "data": {"lab']:
                wire.return_value.__enter__.return_value.makefile.return_value.readline.return_value = line
                with self.subTest(line=line), self.assertRaises(ConnectionError) as lost: self.web.call({'action': 'grow'})
                self.assertIn('작업이 시작되었는지', self.web.why(lost.exception))

    def test_wrong_addresses_stay_in_the_frame_of_the_site(self):
        page = self.client.get('/labs/nothing')
        html = page.get_data(as_text=True)
        self.assertEqual(page.status_code, 404)
        self.assertIn('화면을 찾을 수 없습니다', html)
        self.assertIn('aria-label="주 메뉴"', html)
        with self.client.session_transaction() as session: session['language'] = 'en'
        html = self.client.get('/nowhere').get_data(as_text=True)
        self.assertIn('Page not found', html)
        self.assertNotRegex(re.sub(r'<header.*?</header>', '', html, flags=re.S), '[가-힣]')
        self.assertEqual(self.client.post('/action', data={}).status_code, 403)
        # A container that is gone is told in the same way, not with the words of the server.
        page = self.client.get('/containers/docker/' + 'a' * 64)
        self.assertEqual(page.status_code, 404)
        self.assertIn('Page not found', page.get_data(as_text=True))
        # Scripts ask for data: they get no page.
        plain = self.client.get('/api/nowhere')
        self.assertEqual(plain.status_code, 404)
        self.assertNotIn('주 메뉴', plain.get_data(as_text=True))

    def test_work_on_a_container_keeps_its_name_when_its_job_is_old(self):
        """The list of jobs has an end; the records of the containers reach further back."""
        at = lambda hours: time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(time.time() - hours * 3600))
        record = lambda hours, user, state: dict(lab='alpha', user=user, time=at(hours), state=state)
        self.catalog.update(jobs=[dict(id='1-gpu', lab='alpha', kind='gpu', state='complete', message='', time=at(9))],
            maintenance=[record(9, 'all', 'complete'), record(30, 'all', 'complete'), record(50, 'alice', 'snapshot_saved'), record(.1, 'alice', 'snapshot_saved')])
        self.assertEqual([(row['name'], row['state']) for row in self.web.container_work(self.catalog, 'alpha')],
            [('다시 만들기', 'snapshot_saved'), ('GPU 배정 변경', 'complete'), ('GPU나 개발환경 변경', 'complete'), ('다시 만들기', 'interrupted')])

    def test_a_container_that_is_gone_stays_in_the_list_of_its_lab(self):
        self.data['labs'][0].update(account_layout='separate', users=[dict(name='alice', container='box-1', status='running', port=2208), dict(name='bob', container='box-2', status='not_created', port=2209)])
        self.catalog['labs'][0].update(account_layout='separate', users=[dict(self.catalog['labs'][0]['users'][0], container='box-1', hostname='box-1')])
        html = self.client.get('/containers/alpha').get_data(as_text=True)
        row = next(row for row in re.findall(r'<tr>.*?</tr>', html, re.S) if 'box-2' in row)
        self.assertIn('미생성', row)
        self.assertIn('bob', row)
        self.assertNotIn('<form', row)
        html = self.client.get('/containers?state=all').get_data(as_text=True)
        self.assertIn('미생성', next(row for row in re.findall(r'<tr.*?</tr>', html, re.S) if 'box-2' in row))

    def test_a_disk_grows_no_further_than_the_server_has_room(self):
        self.data['labs'][0].update(allocated_gb=1000, storage_gb=983.2, used_gb=300, storage_path='/srv/labs/alpha', storage_file='/srv/labs/alpha.ext4')
        self.catalog['storage_limit'] = 10000
        def page(): return self.client.get('/labs/alpha/storage').get_data(as_text=True)
        def most(): return re.search(r'name="size_gb"[^>]*max="(\d+)"', page())[1]
        self.assertEqual(most(), '10000')
        room = self.data['host_storage'] = dict(path='/srv/labs', total_gb=28000.0, free_gb=622.5)
        self.assertEqual(most(), '1612')
        self.assertIn('<dt>서버에 남은 용량</dt><dd>622 GB</dd>', page())
        self.assertIn('+500 GB', page())
        self.assertNotIn('+1 TB', page())
        # What was measured says nothing about a disk that lies elsewhere.
        room['path'] = '/other'
        self.assertEqual(most(), '10000')
        self.assertNotIn('서버에 남은 용량', page())
        room.update(path='/srv/labs', free_gb=9.0)
        self.assertIn('서버에 남은 용량이 없어 확장할 수 없습니다.', page())
        self.assertNotIn('name="size_gb"', page())

    def test_an_environment_change_names_the_labs_that_share_the_gpu(self):
        self.data['gpus'] = [dict(index=0, driver='570', util=0, used=0, total=1024, external_containers=[])]
        def page(): return self.client.get('/containers/alpha/images').get_data(as_text=True)
        self.assertIn('name="ack_shared" value=""', page())
        self.assertNotIn('data-shared-with', page())
        self.data['labs'].append(dict(self.data['labs'][0], id='beta', title='Beta', users=[]))
        self.assertIn('data-shared-with="GPU 0: Beta"', page())

    def test_every_lab_can_have_an_administrator_of_its_container(self):
        """Without one nobody could use sudo there, whatever is switched on for an account. The page says who gets the right."""
        def look():
            page = self.client.get('/containers/alpha/images').get_data(as_text=True)
            return re.findall(r'type="(\w+)" name="permission_profile" value="(\w+)"', page), re.findall(r'관리자가 되는 계정</span> <strong translate="no">([^<]*)<', page)
        self.catalog['labs'][0].update(administrators=['alice'])
        for backend in ['bind_files', 'native_etc']:
            for right in [False, True]:
                with self.subTest(backend=backend, right=right):
                    self.data['labs'][0].update(account_backend=backend, root_access=right)
                    self.assertEqual(look(), ([('radio', 'standard'), ('radio', 'container_admin')], ['alice']))

    def test_an_environment_change_does_not_drop_the_administrator_of_a_lab_unasked(self):
        """The right can belong to one of the accounts. The page starts with what is so now, and names who has it afterwards."""
        self.data['labs'][0]['account_backend'] = 'native_etc'
        self.catalog['labs'][0].update(administrators=['bob'])
        self.catalog['labs'][0]['users'][1]['root_access'] = True
        def look():
            page = self.client.get('/containers/alpha/images').get_data(as_text=True)
            return page, re.findall(r'name="permission_profile" value="(\w+)" checked', page)
        page, chosen = look()
        self.assertEqual(chosen, ['container_admin'])
        self.assertIn('data-admin-only="bob"', page)
        self.assertRegex(page, r'관리자가 되는 계정</span> <strong translate="no">bob<')
        # Where every account has a container of its own, the choice is for all of them.
        self.data['labs'][0]['account_backend'] = 'bind_files'
        self.catalog['labs'][0]['account_layout'] = 'separate'
        page, chosen = look()
        self.assertEqual(chosen, ['standard'])
        self.assertNotIn('data-admin-only', page)

    def test_splitting_a_lab_with_its_own_etc_tells_what_will_be_different(self):
        def form():
            page = self.client.get('/containers/alpha').get_data(as_text=True)
            return re.search(r'<form[^>]* data-submit-label="컨테이너 (?:나누기|합치기)"[^>]*>', page).group(0)
        self.assertNotIn('data-review-note', form())
        self.data['labs'][0]['account_backend'] = 'native_etc'
        note = re.search(r'data-review-note="([^"]+)"', form()).group(1)
        # The browser translates it, and it only knows whole sentences.
        self.assertIn(note, self.web.i18n.TRANSLATIONS['en'])
        self.catalog['labs'][0]['account_layout'] = 'separate'
        self.assertNotIn('data-review-note', form())

    def test_the_image_of_a_lab_has_the_same_name_on_every_screen(self):
        """An environment chosen here runs from an image that Docker only knows by its number."""
        number = 'sha256:' + 'a1' * 32
        for user in self.catalog['labs'][0]['users']: user['image'] = number
        self.data['engine_containers'] = [dict(id='b2' * 32, name='shared-box', state='running', image=number, lab='alpha', gpus=[0])]
        for name in ['nvidia/cuda:12.4.1', '']:
            self.data['labs'][0].update(image=name, storage_path='/srv/alpha', used_gb=1, storage_gb=100)
            for route in ['/containers', '/labs/alpha', '/containers/alpha', '/containers/alpha/images']:
                with self.subTest(name=name, route=route):
                    words = re.sub('<[^>]+>', '', self.client.get(route).get_data(as_text=True))
                    self.assertEqual([one in words for one in ('cuda:12.4.1', 'a1' * 6)], [bool(name), not name])

    def test_get_pages_are_read_only_and_shared_container_listed_once(self):
        for route in ['/labs/add', '/labs/add/new', '/labs/add/existing', '/containers', '/containers/alpha', '/containers/alpha/images']:
            response = self.client.get(route)
            self.assertEqual(response.status_code, 200, route)
        self.assertTrue(all(c['action'] in {'linux_session', 'status', 'catalog', 'provision_plans', 'provision_sources'} for c in self.calls))
        rows = self.web.container_rows(self.data, self.catalog)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['accounts'], ['alice', 'bob'])
        html = self.client.get('/containers/alpha').get_data(as_text=True)
        self.assertIn('alice, bob', html)
        self.assertIn('공용 컨테이너이므로 모든 계정에 함께 적용됩니다.', html)
        self.assertIn('name="expected_fingerprint"', html)
        self.assertIn('name="ack_downtime"', html)
        self.assertIn('data-affected-accounts="alice, bob"', html)
        self.assertIn('href="/containers" class="active"', html)
        self.assertNotIn('href="/labs" class="active"', html)

    def test_a_list_of_work_keeps_the_work_of_its_lab_and_kind(self):
        job = lambda n, lab, **more: dict(id='%d-x' % n, lab=lab, state='complete', message='', time='2026-01-01 00:00:00', **more)
        self.catalog['jobs'] = [job(n, 'beta', kind='account') for n in range(30)] + [job(40, 'alpha', kind='gpu'), job(41, 'alpha')]
        asked = lambda query: [j['id'] for j in self.client.get('/api/catalog' + query).get_json()['jobs']]
        self.assertEqual(asked(''), ['%d-x' % n for n in range(20)])
        self.assertEqual(asked('?lab=alpha&kind='), ['40-x', '41-x'])
        self.assertEqual((asked('?lab=alpha&kind=gpu'), asked('?lab=alpha&kind=backup')), (['40-x'], ['41-x']))

    def test_a_page_that_has_to_wait_for_an_action_says_so(self):
        def busy(request):
            if request['action'] in {'status', 'docker_detail'}: raise ValueError(reason)
            return self.call(request)
        self.web.app.testing = False
        self.addCleanup(setattr, self.web.app, 'testing', True)
        with patch.object(self.web, 'call', side_effect=busy) as web, self.assertLogs(self.web.app.logger, 'ERROR'):
            for reason, code, words in [(__import__('linux_auth').BUSY, 503, '진행 중인 관리 작업이 끝난 뒤에'), ('Expecting value', 500, '서버에서 오류가 났습니다')]:
                answer = self.client.get('/labs/alpha?from=map')
                self.assertEqual(answer.status_code, code)
                self.assertIn('href="/labs/alpha?from=map">다시 시도', answer.get_data(as_text=True))
                self.assertIn(words, answer.get_data(as_text=True))
                self.assertNotIn('Expecting value', answer.get_data(as_text=True))
            reason = __import__('linux_auth').BUSY
            answer = self.client.get('/')
            self.assertEqual(answer.status_code, 503)
            self.assertIn('진행 중인 관리 작업이 끝난 뒤에', answer.get_data(as_text=True))
            # A container is told to be gone only when it is.
            for reason, code in [(reason, 503), ('관리 작업 실패. 서버 로그를 확인하세요.', 500), ('컨테이너를 찾을 수 없습니다.', 404)]:
                self.assertEqual(self.client.get('/containers/docker/' + 'a' * 64).status_code, code)
            # The guide is refused in the same way, its file without asking a second time, and leads back to its page.
            reason = __import__('linux_auth').BUSY
            self.assertIn('href="/manual?lab=alpha">다시 시도', self.client.get('/manual?lab=alpha').get_data(as_text=True))
            asked = web.call_count
            answer = self.client.post('/manual/pdf', data={'csrf': 'test-csrf', 'lab': 'alpha', 'document_language': 'en', 'note': 'typed'})
            self.assertEqual((answer.status_code, web.call_count - asked), (503, 2))
            self.assertIn('href="/manual?lab=alpha&amp;document_language=en">다시 시도', answer.get_data(as_text=True))
        reason = 'Expecting value'
        with patch.object(self.web, 'call', side_effect=busy): self.assertIn('서버 연결 끊김', self.client.get('/').get_data(as_text=True))

    def test_a_file_of_the_records_that_is_refused_says_why_and_leads_back(self):
        # Pressed by a person, who sees a page and does not save an error as a file.
        def refused(request):
            if request['action'] != 'linux_session': raise ValueError(__import__('linux_auth').BUSY)
            return self.call(request)
        with patch.object(self.web, 'call', side_effect=refused):
            answer = self.client.get('/api/telemetry/usage.csv?hours=24')
            page = answer.get_data(as_text=True)
            self.assertEqual((answer.status_code, answer.mimetype), (400, 'text/html'))
            self.assertIn('끝난 뒤 다시 시도하세요.', page)
            self.assertIn('href="/records?hours=24">다시 시도', page)
            # The page knows days, the file seconds.
            start, end = (int(datetime.datetime(2026, 12, day).timestamp()) for day in (26, 29))
            page = self.client.get(f'/api/telemetry/usage.csv?start={start}&end={end}').get_data(as_text=True)
            self.assertIn('href="/records?start=2026-12-26&amp;end=2026-12-28">다시 시도', page)
            self.assertEqual(self.client.get('/api/telemetry/usage.csv?start=999999999999&end=x').status_code, 400)
        away = self.web.app.test_client().get('/api/telemetry/usage.csv?hours=24')
        self.assertEqual((away.status_code, away.headers['Location'].split('?')[0]), (302, '/login'))

    def test_a_refusal_waits_for_the_page_with_the_form(self):
        busy = __import__('linux_auth').BUSY
        def refused(request):
            if request['action'] != 'linux_session': raise ValueError(busy)
            return self.call(request)
        told = lambda answer: answer.get_data(as_text=True).count('<p class="notice is-bad"')
        self.web.app.testing = False
        self.addCleanup(setattr, self.web.app, 'testing', True)
        for address, data, page in [('/hot-action', dict(action='account_create', lab='alpha', new_user='carol'), '/labs/alpha/accounts'),
                                    ('/labs/add/existing', dict(id='new', container='ready'), '/labs/add/existing')]:
            with self.subTest(address=address):
                with patch.object(self.web, 'call', side_effect=refused), self.assertLogs(self.web.app.logger, 'ERROR'):
                    answer = self.client.post(address, data=dict(data, csrf='test-csrf'), follow_redirects=True)
                    self.assertEqual((answer.status_code, told(answer)), (503, 1))
                    self.assertIn('href="%s">다시 시도' % page, answer.get_data(as_text=True))
                    self.assertEqual(told(self.client.get(page)), 1)
                # What opens first can be the result of the action it had to wait for, in another tab.
                self.assertEqual([told(self.client.get(address)) for address in ('/containers', page, page)], [0, 1, 0])

    def test_the_answer_of_an_action_leaves_the_cookie_alone(self):
        """It can come minutes later: the sign-in or the language may be another one by then."""
        rename = dict(csrf='test-csrf', action='container_rename', lab='alpha', container_name='renamed')
        said = lambda page: page.get_data(as_text=True).count('<p class="notice is-ok"')
        answer = self.client.post('/hot-action', data=rename)
        self.assertNotIn('Set-Cookie', answer.headers)
        stranger = self.web.app.test_client()
        with stranger.session_transaction() as session: session.update(linux_token='another', username='other', csrf='c')
        self.assertEqual([said(who.get('/labs')) for who in (stranger, self.client, self.client)], [0, 1, 0])
        # A page that was asked for before the action ended leaves its result to the page that comes after the action.
        def meanwhile(request):
            if request['action'] == 'status' and not action.ident:
                action.start()
                action.join()
            return self.call(request)
        done = []
        action = threading.Thread(target=lambda: done.append(self.client.post('/hot-action', data=rename).status_code))
        with patch.object(self.web, 'call', side_effect=meanwhile):
            waiting = self.web.app.test_client()
            with waiting.session_transaction() as session: session.update(linux_token='test-token', username='review', csrf='test-csrf')
            self.assertEqual((said(waiting.get('/labs')), done, said(self.client.get('/labs'))), (0, [302], 1))
        # Nothing is kept longer than a sign-in lasts.
        self.client.post('/hot-action', data=rename)
        with patch.object(self.web.time, 'monotonic', return_value=time.monotonic() + 1801): stranger.post('/hot-action', data=dict(rename, csrf='c'))
        self.assertEqual(list(self.web.notices), ['another'])

    def test_free_gpu_count_leaves_out_gpus_in_use_elsewhere(self):
        gpu = lambda index, **more: dict(dict(index=index, util=0, used=4, total=143771, temp=30), **more)
        self.data.update(cpu_count=8, memory_total_gib=64, memory_used_gib=8, gpus=[
            gpu(0), gpu(1), gpu(2, external_containers=[dict(name='other-service')]), gpu(3, unresolved_work=True), gpu(4, util=5), gpu(5, used=900)])
        self.data['labs'][0].update(storage_gb=100, used_gb=10)
        html = self.client.get('/labs/alpha/gpu').get_data(as_text=True)
        self.assertIn('<p class="note"><span>빈 GPU</span> 1</p>', html)

    def test_accounts_have_a_row_and_a_window_with_their_forms_in_both_layouts(self):
        self.data.update(cpu_count=8, memory_total_gib=64, gpus=[dict(index=0, util=0, used=4, total=143771, temp=30)])
        self.data['labs'][0].update(storage_gb=100, used_gb=10, storage_path='/srv/labs/alpha')
        # The work that made a lab is written down without a time. It must not stop the page.
        self.catalog['jobs'] = [dict(lab='alpha', kind='provision', state='complete', message='made')]
        for layout in ['shared', 'separate']:
            self.catalog['labs'][0]['account_layout'] = layout
            overview = self.client.get('/labs/alpha')
            self.assertEqual(overview.status_code, 200, layout)
            self.assertIn('name="action" value="metadata"', overview.get_data(as_text=True))
            html = self.client.get('/labs/alpha/accounts').get_data(as_text=True)
            for user in ['alice', 'bob']:
                self.assertEqual(html.count(f'href="#account-{user}"'), 1)
                window = re.search(rf'<dialog class="drawer[^"]*" id="account-{user}".*?</dialog>', html, re.S).group(0)
                self.assertIn(f'ssh -p 2208 {user}@', window)
                fields = [dict(re.findall(r'type="hidden" name="(\w+)" value="([^"]*)"', form)) for form in re.findall(r'<form\b.*?</form>', window, re.S)]
                common = dict(csrf='test-csrf', lab='alpha', confirm='alpha', user=user)
                self.assertEqual(fields, [dict(common, action='account_metadata'), dict(common, action='account_password'),
                    dict(common, action='account_backup'), dict(common, action='account_delete', confirm_user=user, ack_delete='yes')])
            new = re.search(r'<dialog id="add-account"[^>]*>.*?</dialog>', html, re.S).group(0)
            self.assertIn('name="action" value="account_create"', new)
            self.assertIn('<input type="hidden" name="user" value="alice"' if layout == 'shared' else '<select id="add-base-user" name="user"', new)

    def test_existing_environment_empty_state_and_mode_links(self):
        html = self.client.get('/labs/add/existing').get_data(as_text=True)
        self.assertIn('연결할 수 있는 컨테이너가 없습니다.', html)
        self.assertIn('href="/labs/add/new"', html)
        self.assertIn('href="/labs/add/existing" class="active"', html)
        self.assertNotIn('<form method="post"><input', html)

    def test_only_a_container_with_a_folder_can_be_connected(self):
        self.catalog['available'] = [dict(name='bare', image='image:1', mounts=[]), dict(name='ready', image='image:2', mounts=['/srv/a', '/srv/b'])]
        html = self.client.get('/labs/add/existing').get_data(as_text=True)
        self.assertEqual(re.findall(r'name="container" value="([^"]+)"', html), ['ready'])
        self.assertEqual(re.findall(r'<option[^>]*>([^<]+)</option>', html), ['/srv/a', '/srv/b'])
        self.assertEqual(html.count('data-open="connect-'), 1)
        self.assertIn('bare', html)

    def test_refused_connection_keeps_what_was_typed(self):
        self.catalog['available'] = [dict(name=name, image='image:1', mounts=['/srv/a', '/srv/b']) for name in ['first', 'second']]
        def refused(request):
            if request['action'] == 'register': raise ValueError('test refusal')
            return self.call(request)
        typed = {'id': 'new-lab', 'title': 'New <lab>', 'username': 'alice', 'port': '2222', 'storage': '/srv/b'}
        with patch.object(self.web, 'call', side_effect=refused):
            html = self.client.post('/labs/add/existing', data=dict(typed, csrf='test-csrf', container='second')).get_data(as_text=True)
        other, window = html.split('<dialog id="connect-1"')[1].split('<dialog id="connect-2"')
        self.assertIn('data-again', window)
        self.assertIn('test refusal', window)
        for value in ['value="new-lab"', 'value="New &lt;lab&gt;"', 'value="alice"', 'value="2222"', 'selected>/srv/b<']:
            self.assertIn(value, window)
            self.assertNotIn(value, other)

    def test_waiting_plan_leaves_the_list_while_it_is_carried_out(self):
        plan = dict(id='fresh', title='Fresh', user='carol', index=3, storage_gb=100, port=2300, replace=None, storage_name='fresh', official_image='image:1', source_label='image:1')
        old = dict(id='provision-%d' % ((time.time() - 9 * 86400) * 1e9), kind='provision', lab='alpha', state='complete', message='old work')
        self.data['ts'] = int(time.time())
        self.new_labs.update(plans=[plan], jobs=[old], storage_root='/srv/labs')
        html = self.client.get('/labs/add/new').get_data(as_text=True)
        for field in ['name="plan" value="fresh"', 'name="confirm" value="fresh"', 'name="storage_name" value="fresh"', '/srv/labs/fresh']:
            self.assertIn(field, html)
        self.assertRegex(html, r'data-plan="fresh">')
        self.assertRegex(html, r'id="provision-progress" hidden')
        self.assertNotIn('old work', html)
        self.assertNotIn('data-busy', html)
        self.new_labs['jobs'] = [dict(old, id='provision-%d' % (time.time() * 1e9), lab='fresh', state='running', message='new work'), old]
        html = self.client.get('/labs/add/new').get_data(as_text=True)
        self.assertRegex(html, r'data-plan="fresh" hidden>')
        self.assertIn('new work', html)
        self.assertIn('data-busy', html)

    def test_gpu_of_a_container_outside_the_labs_cannot_be_chosen(self):
        gpu = lambda index, **more: dict(dict(index=index, util=0, used=4, total=143771, temp=30), **more)
        self.data['gpus'] = [gpu(0), gpu(1), gpu(2), gpu(3, external_containers=[dict(name='other-service')])]
        for address, chosen in [('/labs/add/new', '2'), ('/labs/add/new?gpu=1', '1'), ('/labs/add/new?gpu=0', '0'), ('/labs/add/new?gpu=3', '2')]:
            with self.subTest(address=address):
                fields = re.findall(r'<input type="radio" name="gpu_index"[^>]*>', self.client.get(address).get_data(as_text=True))
                self.assertEqual([re.search(r'value="(\d+)"', f)[1] for f in fields], ['2', '1', '0', '3'])
                self.assertEqual([re.search(r'value="(\d+)"', f)[1] for f in fields if ' checked' in f], [chosen])
                self.assertEqual([re.search(r'value="(\d+)"', f)[1] for f in fields if ' disabled' in f], ['3'])

    def test_first_lab_comes_from_a_container_that_is_there(self):
        self.data['labs'] = []
        html = self.client.get('/labs/add/new').get_data(as_text=True)
        self.assertNotIn('id="create-lab-form"', html)
        self.assertIn('class="button primary" href="/labs/add/existing"', html)

    def test_old_links_redirect_with_gpu_selection_preserved(self):
        for old, new in [('/provision?gpu=3','/labs/add/new?gpu=3'),('/register','/labs/add/existing'),('/labs/alpha/maintenance','/containers/alpha/maintenance'),('/labs/alpha/images','/containers/alpha/images')]:
            response = self.client.get(old)
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response.headers['Location'], new)

    def test_existing_post_handlers_keep_csrf_and_return_to_new_sections(self):
        response = self.client.post('/labs/add/existing', data={'csrf':'test-csrf', 'id':'new', 'container':'existing'})
        self.assertEqual(response.headers['Location'], '/labs')
        self.assertTrue(any(c['action']=='register' and c['container']=='existing' for c in self.calls))
        response = self.client.post('/hot-action', data={'csrf':'test-csrf','action':'container_rename','lab':'alpha','container_name':'renamed'})
        self.assertEqual(response.headers['Location'], '/containers/alpha/maintenance')
        before = len(self.calls)
        self.assertEqual(self.client.post('/labs/add/new', data={'plan':'alpha'}).status_code, 403)
        self.assertEqual(len(self.calls), before)

    def test_old_record_addresses_still_open_with_what_was_asked_for(self):
        for old, new in [('/monitor', '/records'), ('/monitor?hours=24&x=a%26b', '/records?hours=24&x=a%26b'), ('/activity', '/records/work'), ('/activity?days=30', '/records/work?days=30')]:
            answer = self.client.get(old)
            self.assertEqual((answer.status_code, answer.headers['Location']), (302, new))
        answer = self.client.get('/monitor', environ_overrides={'QUERY_STRING': 'x=\xff'})
        self.assertEqual(answer.status_code, 302)

    def test_records_are_one_place_with_four_parts_that_only_read(self):
        for route in ['/records', '/records/state', '/records/work', '/records/alerts', '/records/work?kind=signin&days=90', '/records/alerts?lab=alpha']:
            html = self.client.get(route).get_data(as_text=True)
            self.assertIn('<a href="/records" class="active"', html, route)
            self.assertIn('<a href="%s" class="active" aria-current="page">' % route.split('?')[0], html, route)
            self.assertEqual([part for part in ['/records', '/records/state', '/records/work', '/records/alerts'] if '<a href="%s"' % part not in html], [], route)
        self.assertLessEqual({c['action'] for c in self.calls}, {'linux_session', 'catalog', 'records', 'telemetry'})

    def asked(self, address):
        html = self.client.get(address).get_data(as_text=True)
        return html, {k: v for k, v in (self.calls[-1].get('alerts') or self.calls[-1]).items() if k != 'action'}

    def test_records_are_searched_as_chosen(self):
        html, asked = self.asked('/records/work?days=30&lab=alpha&kind=limits&result=failed&who=%20alice%20&page=2')
        start, end = (datetime.date.fromisoformat(asked.pop(k)) for k in ('start', 'end'))
        self.assertEqual((end - start).days, 29)
        self.assertEqual(asked, dict(lab='alpha', kind='limits', result='failed', who='alice', page=2))
        for chosen in ['value="30" selected', 'value="alpha" selected', 'value="limits" selected', 'value="failed" selected', 'value="alice"']:
            self.assertIn(chosen, html)
        # Whatever is not on offer counts as not chosen.
        html, asked = self.asked('/records/work?days=5&lab=gone&kind=rubbish&result=no&page=x&who=' + 'a' * 500)
        start, end = (datetime.date.fromisoformat(asked.pop(k)) for k in ('start', 'end'))
        self.assertEqual((end - start).days, 6)
        self.assertEqual(asked, dict(lab='', kind='', result='', who='a' * 128, page=1))
        html, asked = self.asked('/records/alerts?days=custom&start=2026-03-01&end=2026-03-02&lab=alpha')
        self.assertEqual([time.strftime('%Y-%m-%d %H:%M', time.localtime(asked[k])) for k in ('start', 'end')], ['2026-03-01 00:00', '2026-03-03 00:00'])
        self.assertEqual((asked['lab'], asked['page']), ('alpha', 1))

    def test_dates_that_make_no_sense_give_the_usual_period_and_say_so(self):
        note, today = '날짜를 다시 확인하세요.', datetime.date.today()
        html, asked = self.asked('/records/work?days=custom&start=2026-03-01&end=2999-01-01')
        self.assertEqual((asked['start'], asked['end']), ('2026-03-01', today.isoformat()))
        self.assertNotIn(note, html)
        for dates in ['start=2026-03-09&end=2026-03-01', 'start=&end=', 'start=2026-02-30&end=2026-03-01', 'start=0001-01-01&end=2026-03-01', 'end=2026-03-01', 'start=2999-01-01&end=2999-01-02']:
            with self.subTest(dates=dates):
                html, asked = self.asked('/records/work?days=custom&' + dates)
                self.assertEqual((asked['start'], asked['end']), ((today - datetime.timedelta(days=6)).isoformat(), today.isoformat()))
                self.assertIn(note, html)

    def test_lines_of_admin_actions(self):
        line = lambda action, state, **more: dict(dict(time='2026-03-02 09:01:02', action=action, lab='alpha', user=None, actor='review', state=state, job=None), **more)
        self.found = dict(total=120, page=2, pages=3, events=[
            line('resources', 'done'), line('account_delete', 'denied', user='alice'), line('unheard_of', 'done', actor=None),
            line('backup', 'running', job=dict(id='job-1', message='saving', path=None)), line('gpu_reconfigure', 'failed', job=dict(id='job-2', message='why', path=None))])
        html = self.client.get('/records/work?days=30&lab=alpha&who=al%26').get_data(as_text=True)
        rows = html.split('<tbody>')[1].split('</tbody>')[0].split('</tr>')
        self.assertIn('CPU와 메모리 한도 변경', rows[0])
        self.assertIn('<span class="state is-done">완료</span>', rows[0])
        self.assertIn('<span class="state is-bad">권한 거부</span>', rows[1])
        self.assertIn('alice', rows[1])
        self.assertIn('알 수 없음', rows[2])
        self.assertIn('<code>unheard_of</code>', rows[2])
        # Work that goes on is followed in its line. What the server said about any other job is one press away.
        self.assertIn('data-job="job-1"', rows[3])
        self.assertRegex(rows[3], '<span class="[^"]*" data-job-message>saving</span>')
        self.assertIn('<span class="state is-bad">실패</span>', rows[4])
        self.assertNotIn('data-job="', rows[4])
        self.assertIn('data-open="job-job-2"', rows[4])
        window = html.split('id="job-job-2"')[1].split('</dialog>')[0]
        self.assertIn('<dt>내용</dt><dd data-job-message>why</dd>', window)
        self.assertNotIn('id="job-job-1" open', html)
        # The pages before and after keep what was chosen.
        for page in (1, 3):
            self.assertIn('href="/records/work?days=30&amp;lab=alpha&amp;who=al%26&amp;page=' + str(page) + '"', html)
        # The steps of adding a lab are written in English on the server.
        self.found = dict(total=1, page=1, pages=1, events=[line('provision_submit', 'interrupted', job=dict(id='job-3', message='Allocating persistent storage', path=None))])
        html = self.client.get('/records/work').get_data(as_text=True)
        self.assertIn('디스크 만드는 중', html)
        self.assertNotIn('Allocating', html)

    def test_a_server_alert_leads_to_where_it_can_be_looked_into(self):
        at = int(time.mktime((2026, 3, 2, 9, 1, 0, 0, 0, -1)))
        event = lambda kind, lab, *names: dict(ts=at, kind=kind, lab=lab, subjects=list(names))
        self.found = dict(total=5, page=1, pages=1, events=[event('mount_missing', 'alpha', 'alpha'), event('stopped', 'alpha', 'alice'), event('network_heavy:93400000', 'alpha', 'alice'), event('storage_high', 'gone', 'Gone'), event('storage_high:85%', '', '')])
        html = self.client.get('/records/alerts').get_data(as_text=True)
        self.assertIn('<span class="state is-bad">위험</span>', html)
        self.assertIn('<td class="cell-title">디스크 연결 끊김</td>', html)
        self.assertRegex(html, r'네트워크 50 MB/s 이상<span class="part">\(3분 연속\)</span> <span class="note nowrap"><span data-word="#lab-total">연구실 합계</span> 93\.4 MB/s</span>')
        # The server's own disk belongs to no lab. What can be done about it is on the page for cleaning up.
        self.assertRegex(html, r'<td class="record-target">서버</td>\s*<td class="cell-title">디스크 85% 이상</td>')
        links = ['/labs/alpha/storage', '/containers/alpha', '/records?start=2026-03-02&amp;end=2026-03-02&amp;metric=network&amp;lab=alpha', '/records?start=2026-03-02&amp;end=2026-03-02&amp;lab=gone', '/containers/docker/cleanup']
        self.assertEqual(re.findall(r'record-by">\s*<a href="([^"]+)"', html), links)

    def test_trend_asks_only_for_what_it_knows(self):
        self.assertEqual(self.client.get('/api/telemetry/trend?lab=alpha&user=alice&hours=24&action=stop').status_code, 200)
        self.assertEqual(self.calls[-1], dict(action='telemetry', trend=dict(lab='alpha', user='alice', hours='24', start=None, end=None)))
        with patch.object(self.web, 'call', side_effect=lambda r: self.call(r) if r['action'] == 'linux_session' else (_ for _ in ()).throw(ValueError('wrong period'))):
            self.assertEqual(self.client.get('/api/telemetry/trend?lab=alpha&hours=7').status_code, 400)

    def test_live_lines_ask_for_hours_only(self):
        self.assertEqual(self.client.get('/api/telemetry/live?hours=6&lab=alpha').status_code, 200)
        self.assertEqual(self.calls[-1], dict(action='telemetry', live='6'))
        with patch.object(self.web, 'call', side_effect=lambda r: self.call(r) if r['action'] == 'linux_session' else (_ for _ in ()).throw(ValueError('wrong window'))):
            self.assertEqual(self.client.get('/api/telemetry/live?hours=7').status_code, 400)

    def test_days_are_named_the_way_people_say_them(self):
        from flask import session
        name, today = self.web.i18n.day_name, datetime.date.today()
        for lang, words, plain in [('ko', ['오늘', '어제', '2020년 12월 24일 (목)'], '2020년 12월 24일'), ('en', ['Today', 'Yesterday', 'Thu, Dec 24, 2020'], 'Dec 24, 2020')]:
            with self.web.app.test_request_context('/'):
                session['language'] = lang
                days = [today, today - datetime.timedelta(days=1), datetime.date(2020, 12, 24)]
                self.assertEqual([name(day.isoformat()) for day in days], words)
                self.assertEqual(name('2020-12-24', False), plain)
                self.assertNotIn(name(today.isoformat(), False), words)

    def test_each_reader_gets_the_own_language_whoever_opens_a_page_first(self):
        """Jinja works out what holds only fixed values once and keeps it."""
        from flask import session
        written = "{{'{n}분'|fill(n=15)}}, {{300|set_to('interval')}}, {{2|account_count}}, {{'2020-12-24'|day_name(False)}}, {{'2020-12-24 14:02:11'|moment(False)}}"
        with self.web.app.test_request_context('/'):
            session['language'] = 'ko'
            page = self.web.app.jinja_env.from_string(written)
        for language, words in (('ko', '15분, 5분, 계정 2, 2020년 12월 24일, 2020년 12월 24일 14:02'), ('en', '15 min, 5 min, 2 accounts, Dec 24, 2020, Dec 24, 2020, 14:02'), ('ko', '15분, 5분, 계정 2, 2020년 12월 24일, 2020년 12월 24일 14:02')):
            with self.web.app.test_request_context('/'):
                session['language'] = language
                self.assertEqual(page.render(), words)

    def test_unknown_lab_and_section_not_found(self):
        for route in ['/containers/unknown','/containers/alpha/delete']:
            self.assertEqual(self.client.get(route).status_code, 404)

    def sign_in(self, visitor, address):
        with visitor.session_transaction() as session: session['csrf'] = 'test-csrf'
        return visitor.post(address, data={'csrf': 'test-csrf', 'username': 'review', 'password': 'test only'})

    def test_signing_in_leads_back_to_the_page_asked_for(self):
        visitor = self.web.app.test_client()
        answer = visitor.get('/labs/alpha/files?path=a%26b&x=1')
        self.assertEqual(answer.status_code, 302)
        address = urlsplit(answer.headers['Location'])
        self.assertEqual(address.path, '/login')
        self.assertEqual(parse_qs(address.query), {'next': ['/labs/alpha/files?path=a%26b&x=1']})
        self.assertEqual(self.sign_in(visitor, answer.headers['Location']).headers['Location'], '/labs/alpha/files?path=a%26b&x=1')

    def test_ended_sign_in_leads_back_too_and_data_requests_stay_401(self):
        def ended(request):
            if request['action'] == 'linux_session': raise ValueError('session ended')
            return self.call(request)
        with patch.object(self.web, 'call', side_effect=ended):
            self.assertEqual(self.client.get('/containers/alpha').headers['Location'], '/login?next=/containers/alpha')
            with self.client.session_transaction() as session: session['linux_token'] = 'test-token'
            self.assertEqual(self.client.get('/api/status').status_code, 401)
        visitor = self.web.app.test_client()
        self.assertEqual(visitor.get('/api/status').status_code, 401)
        self.assertEqual(visitor.get('/').headers['Location'], '/login')
        self.assertFalse(any(c['action'] == 'status' for c in self.calls))

    def test_a_form_sent_after_the_sign_in_ended_is_told_and_the_language_stays(self):
        def ended(request):
            if request['action'] == 'linux_session': raise ValueError('session ended')
            return self.call(request)
        told = 'Your sign-in had ended, so the request was not carried out.'
        for address, expected in (('/labs/alpha/limits', True), ('/logout', False)):
            with self.subTest(address=address), patch.object(self.web, 'call', side_effect=ended):
                visitor = self.web.app.test_client()
                with visitor.session_transaction() as session: session.update(linux_token='test-token', username='review', csrf='test-csrf', language='en')
                answer = visitor.post(address, data={'csrf': 'test-csrf'})
                self.assertEqual((answer.status_code, answer.headers['Location']), (302, '/login'))
                page = visitor.get('/login').get_data(as_text=True)
                self.assertIn('lang="en"', page)
                self.assertEqual(told in page, expected)
        self.assertEqual([c['action'] for c in self.calls if c['action'].startswith(('set', 'limit'))], [])

    def test_sign_in_never_leads_off_the_site_or_to_something_that_is_not_a_page(self):
        for target in ['https://outside.example/labs', '//outside.example/', '/%5coutside.example', '/%2foutside.example', 'javascript:alert(1)',
                       '/login?next=/labs', '/language?lang=en', '/logout', '/api/status', '/static/style.css', '', 'labs']:
            with self.subTest(target=target):
                answer = self.sign_in(self.web.app.test_client(), '/login?' + urlencode({'next': target}))
                self.assertEqual(answer.status_code, 302)
                self.assertEqual(answer.headers['Location'], '/')

    def test_failed_sign_in_keeps_the_account_but_not_the_password(self):
        visitor = self.web.app.test_client()
        with patch.object(self.web, 'call', side_effect=ValueError('test only')), patch.dict(self.web.attempts, clear=True):
            html = self.sign_in(visitor, '/login?next=/labs').get_data(as_text=True)
        frame = html[html.index('sign-in'):]
        self.assertIn('계정과 비밀번호를 확인하세요.', frame)
        self.assertIn('name="username" value="review"', frame)
        self.assertNotIn('test only', html)
        self.assertIn('로그인하면 보려던 화면으로 이동합니다.', visitor.get('/login?next=/labs').get_data(as_text=True))
        self.assertNotIn('로그인하면 보려던 화면으로 이동합니다.', visitor.get('/login').get_data(as_text=True))

    def test_the_sign_in_page_does_not_tell_what_kind_of_account_it_takes(self):
        # Everybody who opens the address can read it.
        for language in ('ko', 'en'):
            visitor = self.web.app.test_client()
            with visitor.session_transaction() as session: session['language'] = language
            with patch.object(self.web, 'call', side_effect=ValueError('계정 또는 sudo 권한을 확인하세요.')), patch.dict(self.web.attempts, clear=True):
                pages = visitor.get('/login'), self.sign_in(visitor, '/login')
            for page in pages:
                with self.subTest(language=language, method=page.request.method):
                    self.assertIn(f'lang="{language}"', page.get_data(as_text=True))
                    self.assertNotRegex(page.get_data(as_text=True).lower(), 'linux|sudo|관리자|administrator')

    def test_only_a_password_that_was_looked_at_counts_as_an_attempt(self):
        with patch.dict(self.web.attempts, clear=True):
            for reason, code in [(OSError('gone'), 200), (ValueError('test only'), 429)]:
                with patch.object(self.web, 'call', side_effect=reason):
                    answers = [self.sign_in(self.web.app.test_client(), '/login').status_code for n in range(9)]
                self.assertEqual(answers, [200] * 8 + [code])

    def test_english_navigation(self):
        with self.client.session_transaction() as session: session['language']='en'
        html=self.client.get('/labs/add').get_data(as_text=True)
        self.assertIn('Add lab', html)
        self.assertIn('Connect existing container', html)
        menu = html[html.index('class="nav"'):html.index('</aside>')]
        self.assertEqual(re.findall(r'<span[^>]*>([^<]+)</span>', menu), ['Dashboard', 'Labs', 'Containers', 'History', 'Access guide'])
