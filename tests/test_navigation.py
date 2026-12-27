import datetime
import importlib.util
import json
import os
import sys
import pathlib
import tempfile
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
        self.stub = patch.object(self.web, 'call', side_effect=self.call)
        self.stub.start()
        self.addCleanup(self.stub.stop)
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
        if action == 'files': raise ValueError('test only')
        if action == 'provision_plans': return dict(storage_max_gb=100, plans=[], jobs=[])
        if action == 'provision_sources': return dict(bases=[], registered=[])
        if action == 'records' or request.get('alerts'): return self.found
        if request.get('trend'): return dict(step=900, points=[])
        if request.get('live'): return dict(lines={}, unmounted=[])
        if action in {'register', 'container_rename', 'provision_submit'}: return {'message': 'test only'}
        raise AssertionError('Unexpected action: ' + action)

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
        self.assertIn('공용 컨테이너 작업은 연결된 모든 계정에 함께 영향을 줍니다.', html)
        self.assertIn('name="expected_fingerprint"', html)
        self.assertIn('name="ack_downtime"', html)
        self.assertIn('data-affected-accounts="alice, bob"', html)
        self.assertIn('href="/containers" class="active"', html)
        self.assertNotIn('href="/labs" class="active"', html)

    def test_free_gpu_count_leaves_out_gpus_in_use_elsewhere(self):
        gpu = lambda index, **more: dict(dict(index=index, util=0, used=4, total=143771, temp=30), **more)
        self.data.update(cpu_count=8, memory_total_gib=64, memory_used_gib=8, gpus=[
            gpu(0), gpu(1), gpu(2, external_containers=[dict(name='other-service')]), gpu(3, unresolved_work=True), gpu(4, util=5), gpu(5, used=900)])
        self.data['labs'][0].update(storage_gb=100, used_gb=10)
        html = self.client.get('/labs/alpha/files').get_data(as_text=True)
        self.assertIn('<dt>빈 GPU</dt><dd>1 / 6</dd>', html)

    def test_existing_environment_empty_state_and_mode_links(self):
        html = self.client.get('/labs/add/existing').get_data(as_text=True)
        self.assertIn('연결 가능한 기존 환경이 없습니다.', html)
        self.assertIn('href="/labs/add/new"', html)
        self.assertIn('href="/labs/add/existing" class="active"', html)
        self.assertNotIn('<form method="post"><input', html)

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

    def test_records_are_one_place_with_three_parts_that_only_read(self):
        for route in ['/records', '/records/work', '/records/alerts', '/records/work?kind=signin&days=90', '/records/alerts?lab=alpha']:
            html = self.client.get(route).get_data(as_text=True)
            self.assertIn('<a href="/records" class="active"', html, route)
            self.assertIn('<a href="%s" class="active" aria-current="page">' % route.split('?')[0], html, route)
            self.assertEqual([part for part in ['/records', '/records/work', '/records/alerts'] if '<a href="%s"' % part not in html], [], route)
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
        note, today = '날짜를 다시 확인해 주세요.', datetime.date.today()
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
        self.assertNotIn('class="state', rows[0])
        self.assertIn('<span class="state is-bad">권한 거부</span>', rows[1])
        self.assertIn('alice', rows[1])
        self.assertIn('알 수 없음', rows[2])
        self.assertIn('<code>unheard_of</code>', rows[2])
        # Work that goes on is followed on the page; what went wrong is open from the start.
        self.assertIn('open data-job="job-1"', rows[3])
        self.assertIn('<details class="fold" open>', rows[4])
        self.assertIn('why', rows[4])
        # The pages before and after keep what was chosen.
        for page in (1, 3):
            self.assertIn('href="/records/work?days=30&amp;lab=alpha&amp;who=al%26&amp;page=' + str(page) + '"', html)
        # The steps of adding a lab are written in English on the server.
        self.found = dict(total=1, page=1, pages=1, events=[line('provision_submit', 'interrupted', job=dict(id='job-3', message='Allocating persistent storage', path=None))])
        html = self.client.get('/records/work').get_data(as_text=True)
        self.assertIn('영구 저장공간 할당 중', html)
        self.assertNotIn('Allocating', html)

    def test_a_server_alert_leads_to_the_usage_of_its_day(self):
        self.found = dict(total=1, page=1, pages=1, events=[dict(ts=int(time.mktime((2026, 3, 2, 9, 1, 0, 0, 0, -1))), kind='mount_missing', lab='alpha', subjects=['alpha'])])
        html = self.client.get('/records/alerts').get_data(as_text=True)
        self.assertIn('<span class="state is-bad">디스크 연결이 끊김</span>', html)
        self.assertIn('href="/records?start=2026-03-02&amp;end=2026-03-02&amp;lab=alpha"', html)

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

    def test_sign_in_never_leads_off_the_site_or_to_something_that_is_not_a_page(self):
        for target in ['https://outside.example/labs', '//outside.example/', '/%5coutside.example', '/%2foutside.example', 'javascript:alert(1)',
                       '/login?next=/labs', '/language?lang=en', '/logout', '/api/status', '/static/style.css', '', 'labs']:
            with self.subTest(target=target):
                answer = self.sign_in(self.web.app.test_client(), '/login?' + urlencode({'next': target}))
                self.assertEqual(answer.status_code, 302)
                self.assertEqual(answer.headers['Location'], '/')

    def test_english_navigation(self):
        with self.client.session_transaction() as session: session['language']='en'
        html=self.client.get('/labs/add').get_data(as_text=True)
        self.assertIn('Add laboratory', html)
        self.assertIn('Connect existing environment', html)
        for name in ['Overview', 'Lab', 'Container', 'Records', 'Access sheet']: self.assertIn('<span>%s</span>' % name, html)
