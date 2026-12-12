#!/usr/bin/env python3
"""Guided installation and reversible upgrades of the existing systemd deployment."""
import argparse
from datetime import datetime
import fcntl
import getpass
import json
import os
from pathlib import Path
import pwd
import re
import shlex
import shutil
import socket
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time
from urllib.parse import urlsplit
import urllib.error
import urllib.request
import uuid


SERVICES = ('zhongyu-ai', 'zhongyu-admin')


def run(args, **kwargs):
    return subprocess.run([str(a) for a in args], check=True, **kwargs)


def write(path, content, mode=0o600):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.' + path.name, dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            os.fchmod(stream.fileno(), mode)
            stream.write(content)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def quote(value):
    # systemd parses quotes and percent specifiers itself, without a shell.
    return '"' + str(value).replace('\\', '\\\\').replace('"', '\\"').replace('%', '%%') + '"'


class Installer:
    def __init__(self, args):
        self.args = args
        self.source = Path(args.source).resolve()
        self.mode = args.mode
        if self.mode == 'auto':
            self.mode = 'system' if os.geteuid() == 0 else 'user'
        if (self.mode == 'system') != (os.geteuid() == 0):
            raise ValueError('system 模式需要 root；user 模式请用实际部署账号运行。')
        if self.mode == 'system' and os.environ.get('SUDO_USER'):
            home = Path(pwd.getpwnam(os.environ['SUDO_USER']).pw_dir)
            if (home / '.local/opt/zhongyu-ai/current').exists():
                raise ValueError('检测到原账号的用户级部署，请退出 sudo，以原账号运行升级。')
        self.base = Path('/opt/zhongyu-ai') if self.mode == 'system' else Path.home() / '.local/opt/zhongyu-ai'
        self.data = Path('/var/lib/zhongyu-ai') if self.mode == 'system' else Path.home() / '.local/share/zhongyu-ai'
        self.units = Path('/etc/systemd/system') if self.mode == 'system' else Path.home() / '.config/systemd/user'
        self.current = self.base / 'current'
        self.existing = (self.data / 'ai_config.json').exists()
        self.had_data = self.data.exists()
        self.tag = time.strftime('%Y%m%dT%H%M%S') + '-' + uuid.uuid4().hex[:8]
        self.release = self.base / 'releases' / self.tag
        self.backup = self.base / 'backups' / self.tag
        self.python = self.release / 'runtime/bin/python'
        self.ctl = ['systemctl'] + (['--user'] if self.mode == 'user' else [])
        self.old_units, self.old_active, self.old_enabled = {}, {}, {}
        self.old_target = None
        self.snapshot_ready = False
        self.data_owner = None
        self.origin, self.host, self.port, self.proxy = None, '127.0.0.1', 18765, ''

    def control(self, *args, **kwargs):
        return run(self.ctl + list(args), **kwargs)

    def state(self, verb, service):
        return subprocess.run(self.ctl + [verb, service], capture_output=True).returncode == 0

    def prompt(self, label, default=''):
        if self.args.non_interactive:
            raise ValueError('--non-interactive 只适用于配置完整的已有部署。')
        return input(label + (f' [{default}]' if default else '') + '：').strip() or default

    def app_run(self, arguments, **kwargs):
        env = dict(os.environ, ZY_DATA_DIR=str(self.data), PYTHONPATH=str(self.release / 'app'),
                   PYTHONDONTWRITEBYTECODE='1', TZ='Asia/Shanghai')
        command = [str(self.python)] + [str(a) for a in arguments]
        if self.mode == 'system':
            command = ['runuser', '-u', 'zhongyu-ai', '--', 'env'] + [
                k + '=' + env[k] for k in ('ZY_DATA_DIR', 'PYTHONPATH', 'PYTHONDONTWRITEBYTECODE', 'TZ')] + command
        return run(command, env=env, **kwargs)

    def preflight(self):
        if sys.platform != 'linux' or not shutil.which('systemctl'):
            raise ValueError('需要运行 systemd 的 Linux。')
        self.control('show-environment', capture_output=True)
        other = Path('/etc/systemd/system') if self.mode == 'user' else Path.home() / '.config/systemd/user'
        if any((other / (s + '.service')).exists() for s in SERVICES):
            raise ValueError('检测到另一模式的部署，请使用原模式升级，避免重复处理。')
        if self.current.exists() and not self.current.is_symlink():
            raise ValueError('current 已存在且不是版本链接，已停止安装。')
        if self.current.is_symlink():
            self.old_target = os.readlink(self.current)
        for service in SERVICES:
            path = self.units / (service + '.service')
            self.old_units[service] = path.read_bytes() if path.exists() else None
            self.old_active[service] = self.state('is-active', service)
            self.old_enabled[service] = self.state('is-enabled', service)
        if self.existing and any(self.old_units.values()) and not all(self.old_units.values()):
            raise ValueError('已有数据但服务文件缺失，请先恢复原服务配置后升级。')
        # An interrupted first installation can retain credentials before any units exist.
        self.existing = self.existing and all(self.old_units.values())
        if self.data.is_symlink() or self.data.resolve() != self.data:
            raise ValueError('数据目录必须是实际目录，请先确认数据路径。')
        if self.mode == 'user':
            linger = run(['loginctl', 'show-user', str(os.getuid()), '-p', 'Linger', '--value'],
                         capture_output=True, text=True).stdout.strip()
            if linger != 'yes':
                try:
                    run(['loginctl', 'enable-linger', getpass.getuser()])
                except subprocess.CalledProcessError:
                    if self.args.non_interactive or not shutil.which('sudo'):
                        raise ValueError('请管理员执行 loginctl enable-linger ' + getpass.getuser()) from None
                    run(['sudo', 'loginctl', 'enable-linger', getpass.getuser()])
        if self.existing:
            self.read_admin_options()

    def prepare(self):
        self.release.mkdir(parents=True, mode=0o755)
        for name in ('app/vps', 'app/admin_static', 'ZhongYuToolBox_Rev/public/example'):
            shutil.copytree(self.source / name, self.release / name,
                            ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        for module in ('ai_worker.py', 'admin_server.py', 'zy_client.py', 'zy_upload.py'):
            shutil.copy2(self.source / 'app' / module, self.release / 'app' / module)
        shutil.copy2(self.source / 'requirements-vps.txt', self.release)
        shutil.copy2(self.source / 'deploy/install.sh', self.release)
        (self.release / 'revision').write_text(self.args.revision)
        tools = self.base / 'tools'
        tools.mkdir(mode=0o755, exist_ok=True)
        uv = tools / 'bin/uv'
        if not uv.exists():
            installer = tools / 'uv-install.sh'
            run(['curl', '-fLsS', '--retry', '3', '--connect-timeout', '15', '--max-time', '300', '--proto', '=https',
                 'https://astral.sh/uv/install.sh', '-o', installer])
            run(['sh', installer], env=dict(os.environ, UV_UNMANAGED_INSTALL=str(tools / 'bin')), timeout=300)
        env = dict(os.environ, UV_PYTHON_INSTALL_DIR=str(tools / 'python'),
                   UV_PYTHON_BIN_DIR=str(tools / 'bin'), UV_CACHE_DIR=str(tools / 'cache'))
        run([uv, 'venv', '--python', '3.12', self.release / 'runtime'], env=env, timeout=600)
        run([uv, 'pip', 'install', '--python', self.python, '-r', self.release / 'requirements-vps.txt'], env=env, timeout=600)
        if self.mode == 'system':
            if subprocess.run(['getent', 'group', 'zhongyu-ai'], stdout=subprocess.DEVNULL).returncode:
                run(['groupadd', '--system', 'zhongyu-ai'])
            if subprocess.run(['id', 'zhongyu-ai'], stdout=subprocess.DEVNULL).returncode:
                run(['useradd', '--system', '--gid', 'zhongyu-ai', '--home-dir', self.data,
                     '--shell', '/usr/sbin/nologin', 'zhongyu-ai'])
            account = pwd.getpwnam('zhongyu-ai')
            self.data_owner = (account.pw_uid, account.pw_gid)

    def snapshot(self):
        self.backup.mkdir(parents=True, mode=0o700)
        self.control('stop', *SERVICES)
        if self.had_data:
            with tarfile.open(self.backup / 'data.tar.gz', 'w:gz') as archive:
                archive.add(self.data, arcname=self.data.name)
        for service, content in self.old_units.items():
            if content is not None:
                write(self.backup / (service + '.service'), content)
        write(self.backup / 'state.json', json.dumps({
            'current': self.old_target, 'active': self.old_active, 'enabled': self.old_enabled,
            'revision': self.args.revision}, ensure_ascii=False).encode())
        self.snapshot_ready = True

    def configure(self):
        self.data.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.data_owner:
            os.chown(self.data, *self.data_owner)
        credentials, key = self.data / 'zy_credentials.json', self.data / 'deepseek_key.txt'
        if not credentials.exists() and not key.exists():
            config_path = self.data / 'ai_config.json'
            if not config_path.exists():
                write(config_path, b'{"worker_enabled":false,"daily_use_limit":10}')
                if self.data_owner:
                    os.chown(config_path, *self.data_owner)
            print('请在管理台填写中育账号和模型密钥。')
        elif not credentials.exists() or not key.exists():
            raise ValueError('账号或密钥文件不完整，请补齐后重试。')
        config_path = self.data / 'ai_config.json'
        config = json.loads(config_path.read_text(encoding='utf-8-sig'))
        if not config.get('font_regular'):
            candidates = [Path('/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc'),
                          Path('/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc')]
            font = next((p for p in candidates if p.is_file()), None)
            if font is None:
                font = self.base / 'fonts/NotoSansCJKsc-Regular.otf'
                font.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
                if not font.exists():
                    run(['curl', '-fLsS', '--retry', '3', '--connect-timeout', '15', '--max-time', '300', '--proto', '=https',
                         'https://raw.githubusercontent.com/notofonts/noto-cjk/main/Sans/OTF/SimplifiedChinese/NotoSansCJKsc-Regular.otf',
                         '-o', font])
                    os.chmod(font, 0o644)
            config['font_regular'] = str(font)
            write(config_path, (json.dumps(config, ensure_ascii=False, indent=2) + '\n').encode())
            if self.data_owner:
                os.chown(config_path, *self.data_owner)
        self.app_run([self.release / 'app/ai_worker.py', '--check'])
        if not self.existing:
            access = self.prompt('管理台方式，1 本机/SSH 转发，2 已有 HTTPS 入口', '1')
            if access not in ('1', '2'):
                raise ValueError('访问方式需要填写 1 或 2。')
            self.port = int(self.prompt('管理台监听端口', '18765'))
            if not 1024 <= self.port <= 65535:
                raise ValueError('端口必须为 1024～65535。')
            self.origin = f'http://127.0.0.1:{self.port}'
            if access == '2':
                self.origin = self.prompt('填写已配置的完整 HTTPS 入口，例如 https://ai.example.com')
                if urlsplit(self.origin).scheme != 'https':
                    raise ValueError('远程入口需要 HTTPS。')
                self.host = self.prompt('监听地址，反向代理在本机时保持默认', '127.0.0.1')
                self.proxy = self.prompt('可信代理 IP，没有代理请回车')
            self.app_run(['-c', 'from vps.admin import AdminApp; import sys; AdminApp(sys.argv[1],sys.argv[2])',
                          self.data, self.origin])
            family = socket.AF_INET6 if ':' in self.host else socket.AF_INET
            with socket.socket(family) as sock:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind((self.host, self.port))

    def read_admin_options(self):
        text = self.old_units['zhongyu-admin'].decode()
        command = next(line.split('=', 1)[1] for line in text.splitlines() if line.startswith('ExecStart='))
        argv = shlex.split(command)
        environment = self.control('show', 'zhongyu-admin', '-p', 'Environment', '--value',
                                   capture_output=True, text=True).stdout
        env = dict(item.split('=', 1) for item in shlex.split(environment) if '=' in item)
        for line in text.splitlines():
            if line.startswith('EnvironmentFile='):
                file = Path(line.split('=', 1)[1].strip().lstrip('-').strip('"'))
                if file.is_file():
                    for entry in file.read_text().splitlines():
                        if entry.strip() and not entry.lstrip().startswith('#') and '=' in entry:
                            k, v = entry.split('=', 1)
                            env[k] = v.strip().strip('"').strip("'")
        def option(name, default):
            return argv[argv.index(name) + 1] if name in argv else default
        self.origin = option('--origin', env.get('ADMIN_PUBLIC_ORIGIN', 'http://127.0.0.1:8080'))
        self.host = option('--host', '127.0.0.1')
        self.port = int(option('--port', '8080'))

    def switch(self):
        temporary = self.base / ('.current-' + self.tag)
        temporary.symlink_to(self.release)
        os.replace(temporary, self.current)
        self.units.mkdir(parents=True, exist_ok=True)
        for service in SERVICES:
            script = 'ai_worker.py' if service == 'zhongyu-ai' else 'admin_server.py'
            command = [str(self.current / 'runtime/bin/python'), str(self.current / 'app' / script)]
            if self.old_units[service]:
                text = self.old_units[service].decode()
                commands = re.findall(r'^ExecStart=(.+)$', text, re.M)
                if len(commands) != 1:
                    raise ValueError('已有服务的 ExecStart 无法自动识别。')
                argv = shlex.split(commands[0])
                indices = [i for i, v in enumerate(argv) if v.endswith('/app/' + script)]
                if len(indices) != 1:
                    raise ValueError('已有服务使用自定义启动器，需要先确认启动方式。')
                command += argv[indices[0] + 1:]
                text = re.sub(r'^ExecStart=.*$', lambda _: 'ExecStart=' + ' '.join(map(quote, command)), text, flags=re.M)
                text = re.sub(r'^WorkingDirectory=.*$', lambda _: 'WorkingDirectory=' + str(self.current).replace('%', '%%'), text, flags=re.M)
            else:
                if service == 'zhongyu-admin':
                    command += ['--host', self.host, '--port', str(self.port), '--origin', self.origin]
                owner = 'User=zhongyu-ai\nGroup=zhongyu-ai\n' if self.mode == 'system' else ''
                proxy = 'Environment=' + quote('ADMIN_TRUSTED_PROXY=' + self.proxy) + '\n' if self.proxy else ''
                text = ('[Unit]\nDescription=' + service + '\nAfter=network.target\n\n[Service]\n' + owner
                        + 'WorkingDirectory=' + str(self.current).replace('%', '%%') + '\n'
                        + 'Environment=' + quote('ZY_DATA_DIR=' + str(self.data)) + '\n'
                        + 'Environment=TZ=Asia/Shanghai\nEnvironment=PYTHONUNBUFFERED=1\n'
                        + 'Environment=PYTHONDONTWRITEBYTECODE=1\n' + proxy
                        + 'ExecStart=' + ' '.join(map(quote, command)) + '\n'
                        + 'Restart=on-failure\nRestartSec=15\nTimeoutStopSec=180\nUMask=0077\nNoNewPrivileges=true\n'
                        + '\n[Install]\nWantedBy=' + ('multi-user.target' if self.mode == 'system' else 'default.target') + '\n')
            write(self.units / (service + '.service'), text.encode(), 0o644)
        self.control('daemon-reload')
        self.started = time.time()
        self.control('enable', '--now', *SERVICES)

    def health(self):
        host = '127.0.0.1' if self.host == '0.0.0.0' else '::1' if self.host == '::' else self.host
        if ':' in host:
            host = '[' + host + ']'
        local = f'http://{host}:{self.port}'
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        for _ in range(180):
            try:
                self.control('is-active', '--quiet', *SERVICES)
                headers = {'Host': urlsplit(self.origin).netloc}
                with opener.open(urllib.request.Request(local + '/', headers=headers), timeout=2) as response:
                    assert response.status == 200
                try:
                    opener.open(urllib.request.Request(local + '/api/status', headers=headers), timeout=2)
                except urllib.error.HTTPError as exc:
                    if exc.code != 401:
                        raise RuntimeError('管理台鉴权检查失败') from exc
                else:
                    raise RuntimeError('管理台数据接口未要求登录')
                path = self.data / 'worker.sqlite3'
                if path.exists():
                    with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True) as db:
                        meta = dict(db.execute('SELECT key,value FROM meta'))
                    finished = meta.get('cycle_finished')
                    if (finished and datetime.fromisoformat(finished).timestamp() >= self.started
                            and meta.get('worker_phase') in ('idle', 'paused') and not meta.get('last_error')):
                        return
            except (OSError, urllib.error.URLError, subprocess.CalledProcessError, sqlite3.Error):
                pass
            time.sleep(2)
        raise RuntimeError('助手首轮运行或管理台健康检查失败，请检查服务日志。')

    def restore(self):
        print('安装未完成，正在恢复原版本、数据和服务状态。', file=sys.stderr)
        self.control('stop', *SERVICES)
        for service, content in self.old_units.items():
            if content is None and (self.units / (service + '.service')).exists():
                self.control('disable', service)
        if self.snapshot_ready and self.had_data:
            if self.data.is_symlink() or self.data.resolve() != self.data:
                raise RuntimeError('数据路径已变化，已停止自动恢复，请检查备份。')
            shutil.rmtree(self.data)
            with tarfile.open(self.backup / 'data.tar.gz') as archive:
                options = {'filter': 'fully_trusted'} if hasattr(tarfile, 'fully_trusted_filter') else {}
                archive.extractall(self.data.parent, **options)
        if self.old_target is not None:
            temporary = self.base / ('.rollback-' + self.tag)
            temporary.symlink_to(self.old_target)
            os.replace(temporary, self.current)
        elif self.current.is_symlink():
            self.current.unlink()
        for service, content in self.old_units.items():
            path = self.units / (service + '.service')
            if content is None:
                path.unlink(missing_ok=True)
            else:
                write(path, content, 0o644)
        self.control('daemon-reload')
        for service in SERVICES:
            if self.old_units[service] is not None:
                self.control('enable' if self.old_enabled[service] else 'disable', service)
            if self.old_active[service]:
                self.control('start', service)

    def finish(self):
        code = ('from vps.admin import AdminApp\nimport sys\n'
                'app = AdminApp(sys.argv[1], sys.argv[2])\n'
                'with app.auth() as db:\n'
                '    configured = bool(app.setting(db, "password"))\n'
                'print(app.origin+"/admin" if configured else app.setup_link())\n')
        link = None if self.origin.startswith('https://') else self.app_run(['-c', code, self.data, self.origin], capture_output=True, text=True).stdout.strip()
        print('\n助手首页\n' + self.origin)
        if link:
            print('设备管理台入口\n' + link)
        print('代码版本 ' + self.args.revision)
        print('数据目录 ' + str(self.data) + '\n升级前备份 ' + str(self.backup))
        print('查看服务 ' + ' '.join(self.ctl) + ' status ' + ' '.join(SERVICES))
        if urlsplit(self.origin).hostname in ('127.0.0.1', 'localhost'):
            connection = os.environ.get('SSH_CONNECTION', '').split()
            server = connection[2] if len(connection) == 4 else '服务器IP'
            port = connection[3] if len(connection) == 4 else '22'
            user = os.environ.get('SUDO_USER') or getpass.getuser()
            print(f'在电脑运行 ssh -N -L {self.port}:127.0.0.1:{self.port} -p {port} {user}@{server}')

    def install(self):
        self.base.mkdir(parents=True, exist_ok=True, mode=0o755)
        with (self.base / 'install.lock').open('a+') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.preflight()
            self.prepare()
            try:
                self.snapshot()
                self.configure()
                self.switch()
                self.health()
                self.finish()
            except BaseException:
                self.restore()
                raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True)
    parser.add_argument('--mode', choices=('auto', 'user', 'system'), default='auto')
    parser.add_argument('--repo', default='nickfox395/ZhongYu-note-AI-helper-VPS')
    parser.add_argument('--ref', default='main')
    parser.add_argument('--revision', default='local-source')
    parser.add_argument('--non-interactive', action='store_true')
    args = parser.parse_args()
    os.umask(0o022)
    try:
        if args.non_interactive:
            Installer(args).install()
        else:
            with open('/dev/tty', 'r') as terminal:
                os.dup2(terminal.fileno(), sys.stdin.fileno())
                Installer(args).install()
    except (Exception, KeyboardInterrupt) as exc:
        print('安装未完成：' + str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
