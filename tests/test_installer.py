"""Run the real wizard/app/runtime in isolation, substituting only systemd and downloads."""
import argparse
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import socket
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if sys.platform == 'linux':
    spec = importlib.util.spec_from_file_location('installer', ROOT / 'deploy/setup.py')
    installer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(installer)


@unittest.skipUnless(sys.platform == 'linux', 'Linux installer')
class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.processes = {}
        self.enabled = set()
        self.fail_health = False
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            self.port = sock.getsockname()[1]
        self.addCleanup(self.stop_all)

    def stop_all(self):
        for process in self.processes.values():
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=15)

    def make_installer(self, non_interactive=False, mode='user'):
        harness = self
        class IsolatedInstaller(installer.Installer):
            def state(self, verb, service):
                if verb == 'is-enabled':
                    return service in harness.enabled
                return service in harness.processes and harness.processes[service].poll() is None

            def control(self, *args, **kwargs):
                verb = args[0]
                if verb == 'show':
                    return subprocess.CompletedProcess(args, 0, stdout='')
                names = [v for v in args[1:] if v in installer.SERVICES]
                for name in names:
                    if verb == 'is-active' and not self.state(verb, name):
                        raise subprocess.CalledProcessError(3, args)
                    if verb == 'stop':
                        process = harness.processes.get(name)
                        if process and process.poll() is None:
                            process.terminate()
                            process.wait(timeout=15)
                    if verb == 'enable':
                        harness.enabled.add(name)
                    if verb == 'disable':
                        harness.enabled.discard(name)
                    if verb == 'start' or (verb == 'enable' and '--now' in args):
                        if self.state('is-active', name):
                            continue
                        text = (self.units / (name + '.service')).read_text()
                        command = next(line.split('=', 1)[1] for line in text.splitlines() if line.startswith('ExecStart='))
                        environment = dict(os.environ)
                        for line in text.splitlines():
                            if line.startswith('Environment='):
                                for item in shlex.split(line.split('=', 1)[1]):
                                    k, v = item.split('=', 1)
                                    environment[k] = v
                        harness.processes[name] = subprocess.Popen(
                            shlex.split(command), env=environment, cwd=self.current,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return subprocess.CompletedProcess(args, 0, stdout='')

            def prepare(self):
                self.release.mkdir(parents=True)
                for name in ('app', 'ZhongYuToolBox_Rev/public/example'):
                    shutil.copytree(ROOT / name, self.release / name,
                                    ignore=shutil.ignore_patterns('__pycache__'))
                # Pause the real worker to exercise startup without a school account or network.
                settings = self.release / 'app/vps/settings.py'
                settings.write_text(settings.read_text().replace('"worker_enabled": True', '"worker_enabled": False'))
                (self.release / 'runtime').symlink_to(Path(sys.prefix))

            def app_run(self, arguments, **kwargs):
                if '--configure' in arguments:
                    arguments = ['-c', 'import getpass; import ai_worker; '
                                 'secrets=iter(["offline-password","offline-api-key-123456789012345"]); '
                                 'getpass.getpass=lambda prompt:next(secrets); '
                                 'raise SystemExit(ai_worker.main(["--configure"]))']
                    kwargs.update(input='https://school.example.invalid\noffline-user\n',
                                  text=True, capture_output=True)
                # Test the actual child programs without creating a system account on the host.
                original_mode = self.mode
                self.mode = 'user'
                try:
                    return super().app_run(arguments, **kwargs)
                finally:
                    self.mode = original_mode

            def prompt(self, label, default=''):
                if '监听端口' in label:
                    return str(harness.port)
                return default

            def health(self):
                super().health()
                if harness.fail_health:
                    if self.existing:
                        (self.data / 'zy_credentials.json').write_text('damaged')
                    with sqlite3.connect(self.data / 'worker.sqlite3') as db:
                        db.execute('DELETE FROM daily_uses')
                        db.execute('CREATE TABLE failed_migration(value TEXT)')
                    raise RuntimeError('simulated failure after migration')

        args = argparse.Namespace(mode=mode, source=str(ROOT), revision='offline-fixture',
                                  non_interactive=non_interactive)
        with patch.object(Path, 'home', return_value=self.home), patch.object(os, 'geteuid', return_value=0 if mode == 'system' else 1000):
            instance = IsolatedInstaller(args)
        if mode == 'system':
            instance.base = self.home / 'opt/zhongyu-ai'
            instance.data = self.home / 'var/lib/zhongyu-ai'
            instance.units = self.home / 'etc/systemd/system'
            instance.current = instance.base / 'current'
            instance.release = instance.base / 'releases' / instance.tag
            instance.backup = instance.base / 'backups' / instance.tag
            instance.python = instance.release / 'runtime/bin/python'
            instance.had_data = instance.data.exists()
            instance.existing = (instance.data / 'ai_config.json').exists()
        return instance

    def install(self, instance):
        original_run = installer.run
        def local_run(args, **kwargs):
            if args[0] == 'loginctl':
                return subprocess.CompletedProcess(args, 0, stdout='yes\n')
            return original_run(args, **kwargs)
        with patch.object(installer, 'run', side_effect=local_run), contextlib.redirect_stdout(io.StringIO()) as output:
            instance.install()
        return output.getvalue()

    def seed_history(self, instance):
        self.assertFalse((instance.data / "zy_credentials.json").exists())
        (instance.data / "zy_credentials.json").write_text(json.dumps(dict(
            apiBase="https://example.invalid",userName="offline",password="fake")))
        (instance.data / "deepseek_key.txt").write_text("offline-test-key-not-real")
        sys.path.insert(0, str(ROOT / 'app'))
        from vps.state import Store
        store = Store(instance.data / 'worker.sqlite3')
        store.discover('folder', [{'fileId': 'original', 'fileName': 'original question'}], False)
        job = store.pending('folder', 1)[0]
        job = store.begin_exchange(job, '2026-11-28', 'offline')
        store.ready(job, [['answer']], '2026-11-28', 'retained answer')
        store.sent(job['id'], 1)
        self.assertTrue(store.reserve_use('2026-11-28', job['id'], 6))
        store.close()

    def test_first_install_and_existing_user_upgrade(self):
        first = self.make_installer()
        output = self.install(first)
        self.assertIn('#activate=', output)
        self.assertEqual(self.enabled, set(installer.SERVICES))
        verified = subprocess.run(['systemd-analyze', 'verify', '--man=no'] + [
            str(first.units / (service + '.service')) for service in installer.SERVICES],
            capture_output=True, text=True)
        self.assertEqual(verified.returncode, 0, verified.stderr)
        self.seed_history(first)
        config_path = first.data / 'ai_config.json'
        config = json.loads(config_path.read_text())
        config.update(daily_use_limit=13, system_prompt='保留我的提示词')
        config_path.write_text(json.dumps(config))
        with sqlite3.connect(first.data / 'admin.sqlite3') as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES ('password','retained-hash')")
        credentials = (first.data / 'zy_credentials.json').read_bytes()
        old_admin_unit = (first.units / 'zhongyu-admin.service').read_text()
        upgrade = self.make_installer(non_interactive=True)
        output = self.install(upgrade)
        self.assertNotIn('#activate=', output)
        self.assertEqual(upgrade.current.resolve(), upgrade.release)
        self.assertNotEqual(first.release, upgrade.release)
        self.assertEqual(config_path.read_text(), json.dumps(config))
        self.assertEqual((upgrade.data / 'zy_credentials.json').read_bytes(), credentials)
        self.assertEqual((upgrade.units / 'zhongyu-admin.service').read_text(), old_admin_unit)
        with sqlite3.connect(upgrade.data / 'worker.sqlite3') as db:
            self.assertEqual(db.execute('SELECT answer FROM exchanges').fetchone()[0], 'retained answer')
            self.assertEqual(db.execute('SELECT count(*) FROM daily_uses').fetchone()[0], 1)
        self.assertTrue((upgrade.backup / 'data.tar.gz').is_file())

    def test_system_unit_generation_and_legacy_in_place_upgrade(self):
        first = self.make_installer(mode='system')
        self.install(first)
        self.stop_all()
        # The old system installer used /opt/zhongyu-ai/app with no current link.
        for service in installer.SERVICES:
            unit = first.units / (service + '.service')
            text = unit.read_text().replace(str(first.current / 'runtime'), str(first.release / 'runtime'))
            text = text.replace(str(first.current / 'app'), str(first.release / 'app'))
            text = text.replace(str(first.current), str(first.release))
            unit.write_text(text)
        first.current.unlink()
        upgrade = self.make_installer(mode='system', non_interactive=True)
        self.install(upgrade)
        for service in installer.SERVICES:
            text = (upgrade.units / (service + '.service')).read_text()
            self.assertIn('User=zhongyu-ai', text)
            self.assertIn('WantedBy=multi-user.target', text)
            self.assertIn(str(upgrade.current / 'runtime/bin/python'), text)

    def test_failed_upgrade_restores_data_version_and_service_state(self):
        first = self.make_installer()
        self.install(first)
        self.seed_history(first)
        credentials = (first.data / 'zy_credentials.json').read_bytes()
        units = {s: (first.units / (s + '.service')).read_bytes() for s in installer.SERVICES}
        self.fail_health = True
        upgrade = self.make_installer(non_interactive=True)
        with self.assertRaisesRegex(RuntimeError, 'simulated failure'):
            self.install(upgrade)
        self.assertEqual(upgrade.current.resolve(), first.release)
        self.assertEqual((upgrade.data / 'zy_credentials.json').read_bytes(), credentials)
        for service in installer.SERVICES:
            self.assertEqual((upgrade.units / (service + '.service')).read_bytes(), units[service])
            self.assertTrue(upgrade.state('is-active', service))
        with sqlite3.connect(upgrade.data / 'worker.sqlite3') as db:
            self.assertEqual(db.execute('SELECT count(*) FROM daily_uses').fetchone()[0], 1)
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='failed_migration'").fetchone())

    def test_failed_first_install_can_be_retried_before_setup(self):
        first = self.make_installer()
        self.fail_health = True
        with self.assertRaises(RuntimeError):
            self.install(first)
        self.assertFalse((first.data / 'zy_credentials.json').exists())
        self.assertFalse(first.current.exists())
        self.fail_health = False
        retry = self.make_installer()
        self.install(retry)
        self.assertTrue(retry.state('is-active', 'zhongyu-admin'))


@unittest.skipUnless(sys.platform == 'linux', 'Linux bootstrap')
class BootstrapTests(unittest.TestCase):
    def bootstrap(self, malicious=False):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'bin').mkdir()
            (root / 'tmp').mkdir()
            archive = root / 'fixture.tar.gz'
            with tarfile.open(archive, 'w:gz') as tar:
                source = b'import sys; print("DOWNLOADED_INSTALLER",sys.argv[-1])\n'
                info = tarfile.TarInfo('../escape' if malicious else 'source/deploy/setup.py')
                info.size = len(source)
                tar.addfile(info, io.BytesIO(source))
            curl = root / 'bin/curl'
            curl.write_text('#!' + sys.executable + '\n' + '''import os,sys,pathlib,shutil,json
url=next(x for x in sys.argv if x.startswith('https://'))
target=pathlib.Path(sys.argv[sys.argv.index('-o')+1])
with open(os.environ['URL_LOG'],'a') as log: log.write(url+'\\n')
if 'api.github.com' in url: target.write_text(json.dumps({'sha':'a'*40}))
else: shutil.copyfile(os.environ['ARCHIVE'],target)
''')
            curl.chmod(0o755)
            env = dict(os.environ, PATH=str(root / 'bin') + ':' + os.environ['PATH'],
                       TMPDIR=str(root / 'tmp'), URL_LOG=str(root / 'urls'), ARCHIVE=str(archive))
            result = subprocess.run(['bash', str(ROOT / 'deploy/install.sh'), '--repo', 'owner/repo',
                                     '--ref', 'tagged/test'], env=env, capture_output=True, text=True)
            urls = (root / 'urls').read_text().splitlines()
            self.assertEqual(urls, ['https://api.github.com/repos/owner/repo/commits/tagged%2Ftest',
                                   'https://codeload.github.com/owner/repo/tar.gz/' + 'a' * 40])
            self.assertEqual(list((root / 'tmp').iterdir()), [])
            self.assertFalse((root / 'escape').exists())
            return result

    def test_downloads_pinned_revision_and_runs_downloaded_installer(self):
        result = self.bootstrap()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('DOWNLOADED_INSTALLER ' + 'a' * 40, result.stdout)

    def test_rejects_archive_path_traversal_before_execution(self):
        result = self.bootstrap(malicious=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn('DOWNLOADED_INSTALLER', result.stdout)
