"""HTTPS: the certificate, the web service that listens with it, and what the old address shows."""
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import re
import runpy
import shutil
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import Mock, patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT)]
import certificate
import install

ADDRESS, NAME = '192.0.2.10', 'gpu.example.org'
AT_WORK = certificate.HOME  # The tests have a folder of their own.


def own_address():
    """An address of this computer that is not the loopback. Nothing is sent."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as wire:
        try:
            wire.connect(('192.0.2.1', 9))
            return wire.getsockname()[0]
        except OSError:
            return None


class WithFolder(unittest.TestCase):
    """The certificate program with a folder of its own. Only root may give files away, so nothing is given away here."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = pathlib.Path(folder.name)
        self.home = self.folder / 'https'
        for changed in [patch.multiple(certificate, HOME=self.home, PUBLIC=self.folder / 'gpu-server-ca.crt'),
                        patch.object(certificate.os, 'chown'),
                        patch.object(certificate.grp, 'getgrnam', return_value=types.SimpleNamespace(gr_gid=os.getgid()))]:
            changed.start()
            self.addCleanup(changed.stop)

    def serial(self, file='server.pem'):
        return certificate.openssl('x509', '-noout', '-serial', '-in', self.home / file)


class CertificateTests(WithFolder):
    def test_the_authority_can_vouch_for_this_dashboard_only(self):
        """Every PC trusts it, so it must be worthless for any other place."""
        def signed(*names):
            certificate.sign('server', names, 30, '/O=GPU Server Portal', '-cert', self.home / 'ca.crt', '-keyfile', self.home / 'ca.key')

        for own, foreign in [([ADDRESS], [['192.0.2.11'], [NAME], ['bank.example'], ['2001:db8::1'], [ADDRESS, 'bank.example']]),
                             ([NAME], [[ADDRESS], ['bank.example'], ['example.org']]),
                             ([ADDRESS, NAME], [['192.0.2.11'], ['bank.example']])]:
            certificate.make(own)
            signed(*own)
            for names in foreign:
                with self.subTest(own=own, names=names), self.assertRaisesRegex(RuntimeError, 'permitted subtree violation'):
                    signed(*names)
        self.assertIn('CA:FALSE', certificate.openssl('x509', '-noout', '-text', '-in', self.home / 'server.pem'))

    def test_programs_of_windows_take_it_too(self):
        """When a server has an address only, they take the common name (CN) for its name and hold it against the limits."""
        certificate.make([ADDRESS])
        shown = certificate.openssl('x509', '-noout', '-subject', '-ext', 'subjectAltName', '-in', self.home / 'server.pem')
        self.assertIn('IP Address:' + ADDRESS, shown)
        self.assertNotRegex(shown, 'CN ?=')

    def test_the_certificates_name_the_dashboard_and_nobody(self):
        """Everybody who opens the address gets to see them."""
        certificate.make([ADDRESS])
        for file, subject in [('ca.crt', 'CN=GPU Server Portal ' + ADDRESS), ('server.pem', 'O=GPU Server Portal')]:
            shown = certificate.openssl('x509', '-noout', '-subject', '-issuer', '-email', '-in', self.home / file).replace(' = ', '=')
            self.assertEqual(shown.split('\n'), ['subject=' + subject, 'issuer=CN=GPU Server Portal ' + ADDRESS, ''])

    def test_keys_stay_on_the_server(self):
        certificate.make([ADDRESS])
        modes = {file.name: stat.S_IMODE(file.stat().st_mode) for file in [self.home, *self.home.iterdir()]}
        self.assertEqual((modes['https'], modes['ca.key'], modes['server.pem']), (0o750, 0o600, 0o640))
        self.assertEqual(certificate.PUBLIC.read_text(), (self.home / 'ca.crt').read_text())
        self.assertNotIn('PRIVATE', certificate.PUBLIC.read_text())

    def test_the_folder_opens_for_the_web_service_whatever_the_umask(self):
        """The installer runs with umask 077."""
        before = os.umask(0o077)
        self.addCleanup(os.umask, before)
        certificate.make([ADDRESS])
        self.assertEqual(stat.S_IMODE(self.home.stat().st_mode), 0o750)
        self.assertEqual(stat.S_IMODE(certificate.PUBLIC.stat().st_mode), 0o644)

    def test_a_certificate_is_renewed_before_it_ends_and_no_pc_notices(self):
        certificate.make([ADDRESS])
        first, authority = self.serial(), self.serial('ca.crt')
        self.assertFalse(certificate.renew())
        self.assertEqual(self.serial(), first)
        with patch.object(certificate, 'CERTIFICATE', certificate.EARLY - 1):
            certificate.issue()
        soon = self.serial()
        self.assertTrue(certificate.renew())
        self.assertNotEqual(self.serial(), soon)
        self.assertTrue(certificate.counts(self.home / 'server.pem', 365))
        self.assertEqual(self.serial('ca.crt'), authority)
        self.assertFalse(certificate.renew())

    def test_a_pc_whose_clock_is_behind_takes_a_new_certificate_too(self):
        """It is in use from the moment it was made, also after a renewal that nobody knows of."""
        certificate.make([ADDRESS])
        now = int(time.time())
        for behind in (0, 30, 9 * 3600):
            certificate.openssl('verify', '-x509_strict', '-attime', now - behind, '-CAfile', certificate.PUBLIC, self.home / 'server.pem')
        # Apple's systems count from the first day.
        with self.assertRaisesRegex(RuntimeError, 'expired'):
            certificate.openssl('verify', '-attime', now + 397 * 86400, '-CAfile', certificate.PUBLIC, self.home / 'server.pem')

    def test_a_clock_that_ran_ahead_does_no_lasting_harm(self):
        """What was made meanwhile does not count yet once the clock is right again."""
        plain = certificate.openssl

        def with_the_clock_ahead(how, *what):
            with patch.object(certificate, 'BEHIND', -3), patch.object(certificate, 'openssl', lambda *words: '' if words[0] == 'verify' else plain(*words)):
                how(*what)

        def a_pc_takes_it():
            return not subprocess.run(['openssl', 'verify', '-x509_strict', '-CAfile', certificate.PUBLIC, self.home / 'server.pem'], capture_output=True).returncode

        with_the_clock_ahead(certificate.make, [ADDRESS])
        self.assertFalse(a_pc_takes_it())
        self.assertTrue(certificate.make([ADDRESS]))
        self.assertTrue(a_pc_takes_it())
        # A renewal of the broker. The next one puts it right, and nobody has to be told.
        authority = self.serial('ca.crt')
        with_the_clock_ahead(certificate.issue)
        self.assertFalse(a_pc_takes_it())
        self.assertTrue(certificate.renew())
        self.assertTrue(a_pc_takes_it())
        self.assertFalse(certificate.renew())
        self.assertEqual(self.serial('ca.crt'), authority)

    def test_a_certificate_of_somebody_else_is_left_alone(self):
        certificate.make([ADDRESS])
        with patch.object(certificate, 'CERTIFICATE', 2):
            certificate.issue()
        (self.home / 'ca.key').unlink()
        theirs = self.serial()
        self.assertFalse(certificate.renew())
        with patch.object(certificate, 'service', return_value=([ADDRESS], [(ADDRESS, 18600)])), patch.object(certificate.os, 'geteuid', return_value=0):
            with self.assertRaisesRegex(SystemExit, 'somebody else.*Nothing was changed'):
                certificate.main()
        self.assertEqual(self.serial(), theirs)

    def test_the_pcs_are_told_again_only_when_they_have_to_be(self):
        self.assertTrue(certificate.make([ADDRESS, NAME]))
        authority = self.serial('ca.crt')
        for names in ([ADDRESS, NAME], [NAME, ADDRESS], [ADDRESS]):
            self.assertFalse(certificate.make(names))
        self.assertEqual(self.serial('ca.crt'), authority)
        self.assertTrue(certificate.make([ADDRESS, 'other.example.org']))
        with patch.object(certificate, 'AUTHORITY', certificate.CERTIFICATE - 1):
            self.assertTrue(certificate.make([NAME]))
        # An authority that ends before the new certificate would, is no use any more.
        self.assertTrue(certificate.make([NAME]))

    def test_whoever_is_broken_off_runs_the_command_again(self):
        """Wherever it ended: the file for the PCs fits the certificate again, and it says that they have to be told."""
        real = certificate.put

        def put(path, *what):
            if path.name == last:
                raise KeyboardInterrupt
            real(path, *what)

        for why, names in [('the address changed', [NAME]), ('the authority ends', [ADDRESS])]:
            for last in ['ca.crt', 'ca.key', 'names', 'server.pem', 'gpu-server-ca.crt']:
                with self.subTest(why=why, before=last):
                    shutil.rmtree(self.home, ignore_errors=True)
                    with patch.object(certificate, 'AUTHORITY', certificate.CERTIFICATE - 1):
                        certificate.make([ADDRESS])
                    with patch.object(certificate, 'put', put), self.assertRaises(KeyboardInterrupt):
                        certificate.make(names)
                    self.assertTrue(certificate.make(names))
                    certificate.openssl('verify', '-x509_strict', '-CAfile', certificate.PUBLIC, self.home / 'server.pem')
                    self.assertFalse(certificate.make(names))


class ServiceTests(WithFolder):
    """What the program reads from the service, as systemctl shows it."""

    def told(self, hosts, *binds):
        shown = ('ExecStart={ path=/opt/h200-console/venv/bin/gunicorn ; argv[]=/opt/h200-console/venv/bin/gunicorn --workers 1 --threads 4 '
                 '--timeout 180 %s web:app ; ignore_errors=no ; pid=0 ; status=0/0 }\nEnvironment=H200_TRUSTED_HOSTS=%s OTHER=1\n' % (' '.join('--bind ' + bind for bind in binds), hosts))
        return patch.object(certificate.subprocess, 'run', return_value=types.SimpleNamespace(stdout=shown))

    def test_names_and_places_of_the_network(self):
        with self.told('127.0.0.1,localhost,%s,%s' % (ADDRESS, NAME), '127.0.0.1:18600', ADDRESS + ':18600'):
            self.assertEqual(certificate.service(), ([ADDRESS, NAME], [(ADDRESS, 18600)]))
        with self.told('127.0.0.1,localhost,127.0.0.1', '127.0.0.1:18600'):
            self.assertEqual(certificate.service(), ([], []))

    def test_what_needs_no_certificate_or_can_have_none_is_left_as_it_is(self):
        for hosts, bind, words in [('127.0.0.1,localhost', '127.0.0.1:18600', 'from this server only'), ('localhost,.example.org', ADDRESS + ':18600', 'whole names')]:
            with self.subTest(hosts=hosts), self.told(hosts, bind), patch.object(certificate.os, 'geteuid', return_value=0):
                with self.assertRaisesRegex(SystemExit, words + '.*Nothing was changed'):
                    certificate.main()
                self.assertFalse(self.home.exists())

    def command(self, names, answers):
        """What it asks of systemd and what it says. `answers`: whether the web service answers in HTTPS, name after name."""
        asked, real, out = [], subprocess.run, io.StringIO()

        def run(words, **more):
            if words[0] != 'systemctl':
                return real(words, **more)
            asked.append(words[1:])

        with patch.multiple(certificate, service=lambda: (names, [(ADDRESS, 18600)]), speaks_https=Mock(side_effect=answers)), \
                patch.object(certificate.os, 'geteuid', return_value=0), patch.object(certificate.subprocess, 'run', side_effect=run), contextlib.redirect_stdout(out):
            certificate.main()
        return asked, out.getvalue()

    def test_only_the_web_service_starts_again_also_after_it_kept_failing(self):
        asked, said = self.command([ADDRESS], [False, False, True])
        self.assertEqual(asked, [['reset-failed', certificate.SERVICE], ['restart', certificate.SERVICE]])
        self.assertIn('https://%s:18600\n' % ADDRESS, said)
        # The number as Windows shows it when it asks.
        number = certificate.openssl('x509', '-noout', '-fingerprint', '-sha1', '-in', certificate.PUBLIC).split('=')[1].strip().replace(':', '')
        self.assertIn(' '.join(re.findall('.{8}', number)), said)

    def test_a_name_that_was_added_is_answered_to(self):
        """The web service learns the names when it starts. It answers to the ones from before already."""
        self.assertIn(['restart', certificate.SERVICE], self.command([ADDRESS, NAME], [True, False, True, True])[0])
        self.assertEqual(self.command([ADDRESS, NAME], [True, True])[0], [])

    def test_the_broker_of_an_old_installation_may_write_the_next_one(self):
        """Its unit let it write nowhere below /etc, and an update leaves the units as they are."""
        def there(path):
            return self.folder / str(path).lstrip('/')

        for place in [install.ETC, install.UNITS, '/etc/pam.d']:
            there(place).mkdir(parents=True)
        there(install.ETC / 'web.json').write_text('{}')
        with patch.multiple(install, ETC=there(install.ETC), UNITS=there(install.UNITS), pathlib=types.SimpleNamespace(Path=there), cmd=Mock()):
            install.configure_linux_auth()
        [added] = there('/etc/systemd/system/h200-console-broker.service.d').iterdir()
        self.assertIn(str(AT_WORK.parent), re.search('(?m)^ReadWritePaths=(.*)$', added.read_text())[1].split())

    def test_the_installed_service_answers_the_server_itself_and_the_network(self):
        _, web = install.units(ADDRESS, 18600)
        self.assertIn(' --bind 127.0.0.1:18600 --bind %s:18600 web:app\n' % ADDRESS, web)
        self.assertIn('H200_TRUSTED_HOSTS=127.0.0.1,localhost,%s\n' % ADDRESS, web)
        self.assertEqual(install.units('127.0.0.1', 18600)[1].count('--bind'), 1)


class VisitorTests(WithFolder):
    """What gunicorn.conf.py does for a visitor before the dashboard sees it."""

    def setUp(self):
        super().setUp()
        certificate.make([ADDRESS])
        with patch.dict(os.environ, H200_CERTIFICATE=str(self.home / 'server.pem')):
            spec = importlib.util.spec_from_file_location('listening', ROOT / 'app/gunicorn.conf.py')
            self.listening = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.listening)

    def connection(self, scheme):
        """Both ends. The buffers between them are small, so that the visitor has to take what the service sends."""
        with socket.create_server(('127.0.0.1', 0)) as door:
            there, arrived = socket.socket(), []
            there.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 65536)
            there.connect(door.getsockname())
            here = door.accept()[0]
        here.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 65536)

        def arrive():
            visitor = ssl.create_default_context(cafile=str(certificate.PUBLIC)).wrap_socket(there, server_hostname=ADDRESS) if scheme == 'https' else there
            visitor.sendall(b'GET')
            arrived.append(visitor)

        arriving = threading.Thread(target=arrive)
        arriving.start()
        here = self.listening.Door.wrap_socket(here, server_side=True, do_handshake_on_connect=False)
        here.do_handshake()
        self.assertEqual(here.recv(3), b'GET')
        arriving.join()
        return here, arrived[0]

    def test_who_does_not_take_the_answer_is_left(self):
        for scheme in ('http', 'https'):
            here, there = self.connection(scheme)
            leaving = threading.Timer(6, there.close)  # Without a limit the service would wait for that.
            with self.subTest(scheme=scheme), here, there, patch.object(self.listening, 'TAKING', .3):
                leaving.start()
                began = time.monotonic()
                with self.assertRaises(ConnectionResetError):
                    here.sendall(bytes(3_000_000))
                self.assertLess(time.monotonic() - began, 3)
            leaving.cancel()

    def test_who_takes_it_slowly_gets_all_of_it(self):
        for scheme in ('http', 'https'):
            here, there = self.connection(scheme)
            taken = []

            def take():
                while part := there.recv(65536):
                    taken.append(len(part))
                    time.sleep(len(part) / 1_300_000)

            taking = threading.Thread(target=take)
            with self.subTest(scheme=scheme), there, patch.object(self.listening, 'TAKING', 1):
                taking.start()
                began = time.monotonic()
                with here:
                    here.sendall(bytes(3_000_000))
                self.assertGreater(time.monotonic() - began, 1, 'It was no slower than the limit, so this says nothing')
                taking.join()
                self.assertEqual(sum(taken), 3_000_000)

    def test_a_new_certificate_counts_once_it_can_be_used(self):
        """One from somebody else is put there by hand, and a visitor may come in the middle of that."""
        file, first = self.home / 'server.pem', self.listening.context()
        certificate.issue()
        text = file.read_text()
        file.write_text(text[:text.index('-----BEGIN PRIVATE')])
        half = file.stat().st_mtime_ns
        with self.assertLogs('gunicorn.error') as told:
            for _ in range(3):
                self.assertIs(self.listening.context(), first)
        self.assertEqual(len(told.records), 1)
        file.write_text(text)
        os.utime(file, ns=(half, half))  # The rest came so soon that the time of the file is the same.
        self.assertIsNot(self.listening.context(), first)


@unittest.skipUnless(own_address(), 'This computer has no address but the loopback')
class ListeningTests(WithFolder):
    """The real web service with a certificate, asked from this computer (loopback) and as if over the network."""

    def setUp(self):
        super().setUp()
        self.address = own_address()
        certificate.make([self.address])
        with contextlib.ExitStack() as both:
            self.port = 0
            for host in ['127.0.0.1', self.address]:
                wire = both.enter_context(socket.socket())
                wire.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                wire.bind((host, self.port))
                self.port = wire.getsockname()[1]
        config = self.home.parent / 'web.json'
        config.write_text(json.dumps({'secret': 'test-https-only'}))
        self.settings = dict(os.environ, H200_WEB_CONFIG=str(config), H200_BROKER_SOCKET=str(config.with_name('none.sock')), PYTHONDONTWRITEBYTECODE='1',
                             H200_CERTIFICATE=str(self.home / 'server.pem'), H200_TRUSTED_HOSTS='127.0.0.1,localhost,' + self.address)
        self.words = [sys.executable, '-m', 'gunicorn', '--workers', '1', '--threads', '4', '--no-control-socket',
                      '--bind', '127.0.0.1:%d' % self.port, '--bind', '%s:%d' % (self.address, self.port), 'web:app']

    def begin(self):
        log = tempfile.TemporaryFile()
        service = subprocess.Popen(self.words, cwd=ROOT / 'app', env=self.settings, stdout=log, stderr=log)

        def end():
            service.terminate()
            service.wait(20)
            log.close()

        self.addCleanup(end)
        until = time.monotonic() + 20
        while time.monotonic() < until:
            with contextlib.suppress(OSError):
                if self.ask('http', '127.0.0.1', '/healthz')[0] == 200:
                    return
            time.sleep(.1)
        log.seek(0)
        self.fail(log.read().decode())

    def connect(self, host):
        return socket.create_connection((host, self.port), timeout=15)

    def trusting(self):
        return ssl.create_default_context(cafile=str(certificate.PUBLIC))

    def ask(self, scheme, host, path, *lines):
        """Status, headers and text, as a browser with the authority would get them."""
        with self.connect(host) as wire:
            visitor = self.trusting().wrap_socket(wire, server_hostname=host) if scheme == 'https' else wire
            with visitor:
                visitor.sendall('\r\n'.join(['GET %s HTTP/1.1' % path, 'Host: %s:%d' % (host, self.port), 'Connection: close', *lines, '', '']).encode())
                head, _, text = b''.join(iter(lambda: visitor.recv(65536), b'')).decode().partition('\r\n\r\n')
        return int(head.split()[1]), head, text

    def test_who_gets_what(self):
        self.begin()
        status, head, _ = self.ask('https', self.address, '/login')
        self.assertEqual(status, 200)
        self.assertRegex(head, r'Set-Cookie: __Host-session=\S+; Secure; HttpOnly; Path=/; SameSite=Strict')
        # The server itself: an SSH tunnel, the check after an update.
        self.assertEqual(self.ask('http', '127.0.0.1', '/healthz')[0], 200)
        status, head, _ = self.ask('http', '127.0.0.1', '/login')
        self.assertEqual(status, 200)
        self.assertRegex(head, r'Set-Cookie: session=\S+; HttpOnly; Path=/; SameSite=Strict')
        # A proxy on the server that speaks HTTPS with the network.
        self.assertIn('Set-Cookie: __Host-session=', self.ask('http', '127.0.0.1', '/login', 'X-Forwarded-Proto: https')[1])
        # The old address, also for one who only says that it was encrypted.
        for claim in [[], ['X-Forwarded-Proto: https']]:
            status, head, text = self.ask('http', self.address, '/login', *claim)
            self.assertEqual(status, 403)
            self.assertNotIn('Set-Cookie', head)
            self.assertIn('href="https://%s:%d/login"' % (self.address, self.port), text)
            self.assertNotIn('name="password"', text)
        # A PC that was not told of the authority.
        with self.connect(self.address) as wire, self.assertRaises(ssl.SSLCertVerificationError):
            ssl.create_default_context().wrap_socket(wire, server_hostname=self.address)

    def test_the_program_sees_whether_a_pc_gets_the_dashboard(self):
        place = self.address, self.port
        self.assertFalse(certificate.speaks_https(self.address, place))
        self.begin()
        self.assertTrue(certificate.speaks_https(self.address, place))
        # Another authority than the one the web service has its certificate from.
        text, _ = certificate.sign('authority', [self.address], 30, '/CN=Another authority')
        (self.home / 'ca.crt').write_text(text)
        self.assertFalse(certificate.speaks_https(self.address, place))

    def test_a_renewed_certificate_counts_without_a_restart(self):
        self.begin()

        def shown():
            with self.connect(self.address) as wire, self.trusting().wrap_socket(wire, server_hostname=self.address) as visitor:
                return visitor.getpeercert()['serialNumber']

        first = shown()
        self.assertEqual(shown(), first)
        certificate.issue()
        self.assertNotEqual(shown(), first)

    def test_visitors_that_fall_silent_do_not_stop_the_dashboard(self):
        """As many as there are threads. Without a limit nobody else would be answered until they leave."""
        self.begin()

        def half_a_greeting(wire):
            wire.sendall(b'\x16\x03\x01\x02\x00\x01')
            return wire

        def half_a_form(wire):
            visitor = self.trusting().wrap_socket(wire, server_hostname=self.address)
            visitor.sendall(b'POST /login HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/x-www-form-urlencoded\r\nContent-Length: 50\r\n\r\nuser')
            return visitor

        def a_form_letter_by_letter(wire):
            visitor = half_a_form(wire)

            def go_on():
                with contextlib.suppress(OSError):
                    while True:
                        time.sleep(1)
                        visitor.sendall(b'r')

            threading.Thread(target=go_on, daemon=True).start()
            return visitor

        for said in (half_a_greeting, half_a_form, a_form_letter_by_letter):
            with self.subTest(said=said.__name__), contextlib.ExitStack() as silent:
                for _ in range(4):
                    silent.enter_context(said(self.connect(self.address)))
                time.sleep(.5)
                began = time.monotonic()
                self.assertEqual(self.ask('https', self.address, '/healthz')[0], 200)
                took = time.monotonic() - began
                self.assertGreater(took, 1, 'The four did not take all the threads, so this says nothing')
                self.assertLess(took, 8)

    def test_a_certificate_that_cannot_be_read_ends_the_start(self):
        """Plain HTTP instead would bring the passwords back onto the network, and nobody would notice."""
        (self.home / 'server.pem').write_text('no certificate')
        done = subprocess.run([*self.words, '--check-config'], cwd=ROOT / 'app', env=self.settings, capture_output=True, text=True, timeout=60)
        self.assertNotEqual(done.returncode, 0)

    def test_without_a_certificate_everything_is_as_before(self):
        with patch.dict(os.environ, H200_CERTIFICATE=str(self.home / 'none.pem')):
            found = runpy.run_path(str(ROOT / 'app/gunicorn.conf.py'))
        self.assertFalse({'certfile', 'raw_env', 'ssl_context', 'pre_request'} & set(found))


class OldAddressTests(unittest.TestCase):
    """What web.py does with plain HTTP from the network once there is a certificate."""

    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as folder:
            config = pathlib.Path(folder, 'web.json')
            config.write_text(json.dumps({'secret': 'test-https-only'}))
            with patch.dict(os.environ, H200_WEB_CONFIG=str(config), H200_HTTPS='1'):
                spec = importlib.util.spec_from_file_location('https_web', ROOT / 'app/web.py')
                cls.web = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(cls.web)
        cls.web.app.testing = True
        # The isolated module name has no package root; bind its real files.
        cls.web.app.jinja_loader.searchpath = [str(ROOT / 'app/templates')]
        cls.web.app.static_folder = str(ROOT / 'app/static')

    def setUp(self):
        broker = patch.object(self.web, 'call', side_effect=lambda request: dict(username='review', token='test-token'))
        self.broker = broker.start()
        self.addCleanup(broker.stop)
        self.client = self.web.app.test_client()

    def ask(self, path, scheme='http', address='198.51.100.7', **more):
        return self.client.open(path, base_url=scheme + '://localhost', environ_base=dict(REMOTE_ADDR=address), **more)

    def test_it_says_where_the_dashboard_is_now(self):
        for path, new in [('/', '/'), ('/login', '/login'), ('/monitor?hours=24&gpu=0', '/monitor?hours=24&amp;gpu=0'), ('//outside.example/', '/')]:
            with self.subTest(path=path):
                answer = self.ask(path)
                self.assertEqual(answer.status_code, 403)
                self.assertIn('href="https://localhost%s"' % new, answer.text)
        self.broker.assert_not_called()

    def test_a_password_that_arrives_there_goes_no_further(self):
        with self.client.session_transaction() as session:
            session['csrf'] = 'test-csrf'
        answer = self.ask('/login', method='POST', data=dict(csrf='test-csrf', username='review', password='invented-for-this-test'))
        self.assertEqual(answer.status_code, 403)
        self.assertIn('href="https://localhost/"', answer.text)
        self.assertNotIn('invented-for-this-test', answer.text)
        self.broker.assert_not_called()

    def test_a_sign_in_from_before_ends_and_the_language_stays(self):
        with self.client.session_transaction() as session:
            session.update(linux_token='test-token', username='invented-person', csrf='test-csrf', language='en')
        # A page that is still open asks by itself, and says that the sign-in has ended.
        self.assertEqual(self.ask('/api/status').status_code, 401)
        with self.client.session_transaction() as session:
            self.assertEqual(dict(session), {'language': 'en'})
        # Not in this browser only: somebody may have heard the cookie on the way.
        self.broker.assert_called_once_with({'action': 'linux_logout'})

    def test_a_page_from_before_shows_nothing_of_its_sign_in(self):
        with self.client.session_transaction() as session:
            session.update(linux_token='test-token', username='invented-person', csrf='test-csrf', language='en')
        self.broker.side_effect = ConnectionRefusedError  # The broker is away, and still nobody stays signed in.
        answer = self.ask('/labs')
        self.assertIn('The address has changed', answer.text)
        self.assertNotIn('invented-person', answer.text)
        with self.client.session_transaction() as session:
            self.assertEqual(dict(session), {'language': 'en'})

    def test_a_cookie_that_was_heard_in_plain_http_opens_nothing_in_https(self):
        with self.client.session_transaction() as session:
            session.update(linux_token='test-token', username='invented-person', csrf='test-csrf')
        heard = self.client.get_cookie('session').value
        thief = self.web.app.test_client()
        for name in ('session', '__Host-session'):
            thief.set_cookie(name, heard, secure=True)
        answer = thief.get('/api/status', base_url='https://localhost', environ_base=dict(REMOTE_ADDR='198.51.100.7'))
        self.assertEqual(answer.status_code, 401)
        self.broker.assert_not_called()

    def test_it_does_not_tell_what_kind_of_account_the_dashboard_takes(self):
        for language in ('ko', 'en'):
            with self.subTest(language=language):
                self.ask('/language?lang=' + language)
                page = self.ask('/login').text
                self.assertIn(f'lang="{language}"', page)
                self.assertNotRegex(page.lower(), 'linux|sudo|관리자|권한|administrator|privilege')

    def test_what_a_page_needs_to_look_right_still_comes(self):
        with self.ask('/static/style.css') as style:
            self.assertEqual(style.status_code, 200)
        self.assertEqual(self.ask('/healthz').status_code, 200)
        self.assertEqual(self.ask('/language?lang=en').status_code, 302)

    def test_https_and_the_server_itself_get_the_dashboard(self):
        for scheme, address in [('https', '198.51.100.7'), ('http', '127.0.0.1')]:
            with self.subTest(scheme=scheme):
                answer = self.ask('/login', scheme, address)
                self.assertEqual(answer.status_code, 200)
                self.assertIn('name="password"', answer.text)
        with patch.dict(self.web.app.config, HTTPS=False):
            self.assertEqual(self.ask('/login').status_code, 200)

    def test_a_cookie_of_https_does_not_stop_the_sign_in_after_the_way_back(self):
        """A browser keeps it, does not send it in plain HTTP and lets nobody replace it there."""
        self.assertIn('__Host-session=', self.ask('/login', 'https').headers['Set-Cookie'])
        with patch.dict(self.web.app.config, HTTPS=False):
            page = self.ask('/login')
            self.assertTrue(page.headers['Set-Cookie'].startswith('session='))
            self.assertNotIn('Secure', page.headers['Set-Cookie'])
            token = re.search(r'name="csrf" value="([^"]+)"', page.text)[1]
            self.assertEqual(self.ask('/login', method='POST', data=dict(csrf=token, username='review', password='invented-for-this-test')).status_code, 302)


if __name__ == '__main__':
    unittest.main()
