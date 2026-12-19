"""Single-owner administration. No shell execution or unauthenticated data endpoints."""
import contextlib
import datetime as dt
import hashlib
import hmac
import json
import logging
import mimetypes
import os
from pathlib import Path
import re
import secrets
import sqlite3
import time
from http.cookies import SimpleCookie
from urllib.parse import parse_qs, urlsplit
from .clock import ZoneInfo
from . import registry

from .archive import backup_database
from .settings import (ConfigError, atomic_json, config_revision, configuration_lock,
                       load_config, load_credentials, load_key, update_config, validate, credentials_lock)
from .state import Store
from . import edition
from .catalog import PROVIDERS
from .settings import validate_url, save_config, has_credentials, student_link

LOG = logging.getLogger('zhongyu.admin')
COOKIE = 'zy_admin'
HOURS = 8
ROUNDS = 600000


class HTTPError(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def password_hash(password, salt):
    return hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), ROUNDS).hex()


def valid_password(value):
    if not isinstance(value, str) or not 12 <= len(value) <= 256:
        raise HTTPError(400, '密码需为 12～256 个字符。')


class AdminApp:
    def __init__(self, data_dir, origin, *, personal_vps=None):
        import threading
        self.personal_vps = type(self) is AdminApp if personal_vps is None else personal_vps
        self.student_lock=threading.RLock()
        self.data_dir = Path(data_dir).resolve()
        self.data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.origin = origin.rstrip('/')
        parsed = urlsplit(self.origin)
        if (parsed.scheme not in ('https', 'http') or not parsed.hostname or parsed.path
                or parsed.username or parsed.password or parsed.query or parsed.fragment):
            raise ValueError('ADMIN_PUBLIC_ORIGIN must be an exact http(s) origin')
        if parsed.scheme != 'https' and parsed.hostname not in ('127.0.0.1', 'localhost', '::1'):
            raise ValueError('Remote administration requires HTTPS')
        self.host = parsed.netloc.lower()
        self.secure = parsed.scheme == 'https'
        self.auth_path = self.data_dir / 'admin.sqlite3'
        from .account_archive import personal
        self.archives=personal(self.data_dir)
        self.static = Path(__file__).resolve().parents[1] / 'admin_static'
        with self.auth() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,csrf TEXT NOT NULL,expires REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS student_web(token TEXT PRIMARY KEY,csrf TEXT NOT NULL,scope TEXT NOT NULL,context BLOB NOT NULL,expires REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS attempts(at REAL NOT NULL,peer TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS attempts_at ON attempts(at);
                CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY,at REAL NOT NULL,action TEXT NOT NULL);
            ''')
        os.chmod(self.auth_path, 0o600)

    @contextlib.contextmanager
    def auth(self):
        db = sqlite3.connect(self.auth_path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    @contextlib.contextmanager
    def store(self, write=False):
        store = Store(self.data_dir / 'worker.sqlite3', readonly=not write)
        try:
            yield store
        finally:
            store.close()

    @staticmethod
    def setting(db, key):
        row = db.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
        return row[0] if row else None

    def setup_link(self, reset=False):
        with self.auth() as db:
            if self.setting(db, 'password') and not reset:
                raise ValueError('管理员密码已设置。重置请显式使用 --reset-access')
            token = secrets.token_urlsafe(32)
            for key, value in {'setup': digest(token), 'setup_expires': str(time.time() + 86400)}.items():
                db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)', (key, value))
            if reset:
                db.execute('DELETE FROM sessions')
            self.audit(db, 'setup_link_created')
        return self.origin + ('/#activate=' if self.personal_vps else '/admin#activate=') + token

    @staticmethod
    def audit(db, action):
        db.execute('INSERT INTO audit(at,action) VALUES (?,?)', (time.time(), action))
        db.execute('DELETE FROM audit WHERE id NOT IN (SELECT id FROM audit ORDER BY id DESC LIMIT 500)')

    def cookie(self, token='', age=HOURS * 3600):
        return f'{COOKIE}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={age}' + ('; Secure' if self.secure else '')

    def new_session(self, db):
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
        db.execute('DELETE FROM sessions WHERE expires<?', (time.time(),))
        db.execute('INSERT INTO sessions VALUES (?,?,?)', (digest(token), csrf, time.time() + HOURS * 3600))
        return {'authenticated': True, 'csrf': csrf}, [('Set-Cookie', self.cookie(token))]

    def authenticate(self, env):
        try:
            cookie = SimpleCookie(env.get('HTTP_COOKIE', ''))
            token = cookie[COOKIE].value if COOKIE in cookie else ''
        except Exception:
            token = ''
        with self.auth() as db:
            row = db.execute('SELECT * FROM sessions WHERE token=? AND expires>?', (digest(token), time.time())).fetchone()
        if not row:
            raise HTTPError(401, '请先登录管理后台。')
        return dict(row)

    def body(self, env):
        if env.get('CONTENT_TYPE', '').split(';')[0] != 'application/json':
            raise HTTPError(415, '请使用 JSON 请求。')
        try:
            length = int(env.get('CONTENT_LENGTH') or '0')
            if length <= 0 or length > 65536:
                raise HTTPError(413, '请求内容过大或为空。')
            value = json.loads(env['wsgi.input'].read(length))
            if not isinstance(value, dict):
                raise ValueError()
            return value
        except (ValueError, UnicodeError):
            raise HTTPError(400, '请求格式无效。') from None

    def login(self, env, body, activate=False):
        peer = digest(env.get('REMOTE_ADDR', 'unknown'))
        with self.auth() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('DELETE FROM attempts WHERE at<?', (time.time() - 600,))
            count = db.execute('SELECT count(*),sum(peer=?) FROM attempts', (peer,)).fetchone()
            if count[0] >= 50 or (count[1] or 0) >= 10:
                raise HTTPError(429, '尝试过于频繁，请在 10 分钟后重试。')
            if activate:
                valid_password(body.get('password'))
                expected = self.setting(db, 'setup') or ''
                ok = bool(expected) and hmac.compare_digest(expected, digest(str(body.get('token', ''))))
                ok = ok and float(self.setting(db, 'setup_expires') or 0) > time.time()
            else:
                expected, salt = self.setting(db, 'password'), self.setting(db, 'salt')
                supplied = body.get('password', '')
                ok = bool(expected and salt and isinstance(supplied, str) and len(supplied) <= 256)
                ok = ok and hmac.compare_digest(expected, password_hash(supplied, salt))
            if not ok:
                db.execute('INSERT INTO attempts VALUES (?,?)', (time.time(), peer))
                db.commit()  # Failure counter must survive the HTTP exception.
                raise HTTPError(401, '请登录或重新生成激活链接。' if activate else '密码不正确。')
            if activate:
                salt = secrets.token_hex(16)
                for key, value in {'salt': salt, 'password': password_hash(body['password'], salt)}.items():
                    db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)', (key, value))
                db.execute("DELETE FROM settings WHERE key IN ('setup','setup_expires')")
                db.execute('DELETE FROM sessions')
            db.execute('DELETE FROM attempts WHERE peer=?', (peer,))
            self.audit(db, 'activated' if activate else 'login')
            return self.new_session(db)

    @staticmethod
    def integer(value, default=1):
        try:
            n = int(value if value is not None else default)
            if not 1 <= n <= 2147483647:
                raise ValueError()
            return n
        except (ValueError, TypeError):
            raise HTTPError(400, '编号或页码无效。') from None

    def config_view(self):
        config = load_config(self.data_dir)
        try:
            credentials = load_credentials(self.data_dir)
            identity = {'apiBase': credentials['apiBase'], 'userName': credentials['userName'], 'password_set': True}
        except ConfigError:
            identity = {'apiBase': '', 'userName': '', 'password_set': False}
        try:
            load_key(self.data_dir)
            identity['deepseek_key_set'] = True
        except ConfigError:
            identity['deepseek_key_set'] = False
        with self.store() as store:
            identity['bound'] = bool(store.meta('account'))
        sync = registry.read(self.data_dir, "personal-sync.json") if self.personal_vps else None
        return {'personal_sync':sync,'folder_name_request':registry.read(self.data_dir,"folder-name.json").get("name",""),'registration': registry.info(self.data_dir), 'offline': edition.offline(self.data_dir),
                'providers': PROVIDERS, 'tester': edition.developer(self.data_dir) and edition.grant(self.data_dir).get('code','').startswith('ZYT1-'),
                'developer': edition.developer(self.data_dir), 'config': config, 'revision': config_revision(config), 'credentials': identity}

    def status(self):
        config = load_config(self.data_dir)
        from . import account_usage
        balance=account_usage.cached(self.data_dir)
        with self.store() as store:
            return {'shared_usage':bool(balance),'account_policy': registry.policy(self.data_dir),
                    'registration_pending': not (edition.offline(self.data_dir) or registry.verified(self.data_dir)),
                    'needs_setup': not has_credentials(self.data_dir), 'enabled': config['worker_enabled'], 'phase': store.meta('worker_phase', 'unknown'),
                    'last_poll': store.meta('last_poll'), 'last_started': store.meta('cycle_started'),
                    'last_finished': store.meta('cycle_finished'), 'last_error': store.meta('last_error', ''),
                    'jobs': store.counts(), 'active_session': dict(store.current_folder_session()),
                    'history_count': store.db.execute('SELECT count(*) FROM exchanges').fetchone()[0],
                    'session_count': store.db.execute('SELECT count(*) FROM sessions').fetchone()[0],
                    'daily_requests': [dict(r) for r in store.db.execute('SELECT * FROM budget ORDER BY day DESC LIMIT 14')],
                    'model': config['model'], 'poll_seconds': config['poll_interval_seconds'],
                    'request_limit': config['max_ai_requests_per_day'], 'timezone': config['timezone'],
                    'daily_use_limit': balance.get('limit',config['daily_use_limit']),
                    'daily_uses': balance['used'] if balance else store.db.execute(
                        'SELECT count(*) FROM daily_uses WHERE day=?',
                        (dt.datetime.now(ZoneInfo(config['timezone'])).date().isoformat(),)).fetchone()[0],
                    'database_bytes': (self.data_dir / 'worker.sqlite3').stat().st_size,
                    'backups': len(list((self.data_dir / 'backups').glob('*.sqlite3')))}

    def history_list(self, query):
        keyword = query.get('q', '').strip()
        if len(keyword) > 200:
            raise HTTPError(400, '关键词最多 200 个字符。')
        page = self.integer(query.get('page'))
        with self.store() as store:
            clauses, params = [], []
            if query.get('session'):
                clauses.append('e.session_id=?')
                params.append(self.integer(query['session']))
            if keyword:
                if len(keyword) >= 3 and store.meta('search_index') == 'trigram':
                    clauses.append('e.id IN (SELECT rowid FROM exchange_fts WHERE exchange_fts MATCH ?)')
                    params.append('"' + keyword.replace('"', '""') + '"')
                else:
                    clauses.append("(instr(lower(e.question),lower(?))>0 OR instr(lower(coalesce(e.answer,'')),lower(?))>0)")
                    params.extend([keyword, keyword])
            where = ' AND '.join(clauses) or '1=1'
            total = store.db.execute('SELECT count(*) FROM exchanges e WHERE ' + where, params).fetchone()[0]
            rows = store.db.execute('''SELECT e.id,e.session_id,e.day,e.created,e.outcome,e.model,
                substr(e.question,1,240) AS question,substr(e.answer,1,400) AS answer,s.title
                FROM exchanges e JOIN sessions s ON s.id=e.session_id WHERE ''' + where +
                ' ORDER BY e.id DESC LIMIT 20 OFFSET ?', (*params, (page - 1) * 20)).fetchall()
            return {'items': [dict(r) for r in rows], 'total': total, 'page': page, 'page_size': 20}

    def files(self):
        def info(path, kind):
            stat = path.stat()
            return {'name': path.name, 'bytes': stat.st_size, 'modified': stat.st_mtime, 'kind': kind}
        backups = [info(p, 'backup') for p in (self.data_dir / 'backups').glob('*.sqlite3') if p.is_file() and not p.is_symlink()]
        exports = [info(p,'bundle') for p in (self.data_dir/'exports').glob('sessions-*.zip') if p.is_file() and not p.is_symlink()]
        for folder in (self.data_dir / 'exports').glob('session-*'):
            if folder.is_dir() and not folder.is_symlink():
                exports.append({'name': folder.name, 'modified': folder.stat().st_mtime,
                                'bytes': sum(p.stat().st_size for p in folder.glob('conversation.*') if p.is_file())})
        return {'backups': sorted(backups, key=lambda v: v['modified'], reverse=True)[:100],
                'exports': sorted(exports, key=lambda v: v['modified'], reverse=True)[:100]}

    def download(self, path):
        parts = path.split('/')
        if len(parts)==5 and parts[3]=="archives":
            name=self.archives.valid(parts[4])
            file=self.archives.root/name
            if file.is_symlink() or not file.is_file():raise HTTPError(404,"备份不存在")
            return file,[("Content-Disposition",'attachment; filename="'+name+'"')]
        if len(parts) == 5 and parts[3] == 'backups' and re.fullmatch(r'[A-Za-z0-9-]+\.sqlite3', parts[4]):
            file = self.data_dir / 'backups' / parts[4]
        elif len(parts)==5 and parts[3]=='exports' and re.fullmatch(r'sessions-[a-f0-9]{24}\.zip',parts[4]):
            file=self.data_dir/'exports'/parts[4]
        elif (len(parts) == 6 and parts[3] == 'exports' and re.fullmatch(r'session-\d+-[A-Za-z0-9]+', parts[4])
              and parts[5] in ('conversation.md', 'conversation.json')):
            file = self.data_dir / 'exports' / parts[4] / parts[5]
        else:
            raise HTTPError(404, '文件不存在。')
        if not file.is_file() or file.is_symlink() or (self.data_dir / parts[3]) not in file.resolve().parents:
            raise HTTPError(404, '文件不存在。')
        name = file.name if len(parts)==5 else parts[4] + file.suffix
        return file, [('Content-Disposition', f'attachment; filename="{name}"')]

    def mutate(self, path, body, session):
        if path=="/api/archive-upload":
            return self.archives.upload(body,session),[]
        if path=="/api/archives":
            if not body.get("action"):return self.archives.list(),[]
            return self.archives.start(body["action"],body.get("name")),[]
        if path == '/api/auth/logout':
            with self.auth() as db:
                db.execute('DELETE FROM sessions WHERE token=?', (session['token'],))
            return {'ok': True}, [('Set-Cookie', self.cookie(age=0))]
        if path == '/api/auth/password':
            valid_password(body.get('password'))
            with self.auth() as db:
                salt = self.setting(db, 'salt')
                current = str(body.get('current_password', ''))
                if len(current) > 256 or not hmac.compare_digest(self.setting(db, 'password') or '', password_hash(current, salt)):
                    raise HTTPError(400, '当前密码不正确。')
                salt = secrets.token_hex(16)
                for k, v in {'salt': salt, 'password': password_hash(body['password'], salt)}.items():
                    db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)', (k, v))
                db.execute('DELETE FROM sessions')
                self.audit(db, 'password_changed')
                return self.new_session(db)
        if path == '/api/config':
            changes = body.get('changes')
            if not isinstance(changes, dict) or not isinstance(body.get('revision'), str):
                raise HTTPError(400, '配置保存参数无效。')
            old = load_config(self.data_dir)
            # Existing provider secrets must not silently follow an edited API host.
            if any(changes.get(k, old[k]) != old[k] for k in ('deepseek_base_url','provider')):
                raise HTTPError(400, '更换模型服务地址请使用“账号与密钥”表单，并同时提供新密钥。')
            update_config(self.data_dir, changes, body['revision'])
            result = self.config_view()
        elif path == '/api/folder-name':
            name=body.get('name')
            if not isinstance(name,str) or not 1<=len(name.strip())<=64 or re.search(r'[\\/:*?"<>|\x00-\x1f]',name):
                raise ValueError("名称须为 1～64 个字符，不能含路径或控制字符")
            cfg=load_config(self.data_dir)
            name=name.strip()
            if not cfg["control_dir"]:
                update_config(self.data_dir,{"control_subdir":name},body["revision"])
                result={"message":"已保存首次连接使用的文件夹名称"}
            else:
                with configuration_lock(self.data_dir):
                    cfg=load_config(self.data_dir)
                    if body.get('revision')!=config_revision(cfg):raise ValueError("配置已变化，请刷新")
                    atomic_json(self.data_dir/"folder-name.json",dict(folder=cfg["control_dir"],parent=cfg["work_dir"],name=name))
                atomic_json(self.data_dir/"wake.request",{"at":time.time()})
                result={"message":"已提交。助手恢复运行并检查云笔记后完成改名。"}
        elif path == '/api/models':
            from .provider import DeepSeek, ProviderError
            kind = body.get("provider")
            base = str(body.get("base","")).rstrip("/")
            region = kind == "minimax" and base in ("https://api.minimax.io/v1", "https://api.minimaxi.com/v1")
            if not isinstance(kind,str) or kind not in PROVIDERS or not base or (base!=PROVIDERS[kind][1] and not region):
                raise HTTPError(400,"自动获取仅支持预设地址。专属或自定义地址请手填模型 ID。")
            with configuration_lock(self.data_dir):
                config=load_config(self.data_dir)
                key=str(body.get("key","")).strip()
                if not key and kind==config["provider"] and base==config["deepseek_base_url"].rstrip("/"):
                    key=load_key(self.data_dir)
                if not key or not key.isascii() or len(key)>1024 or any(c.isspace() for c in key):
                    raise HTTPError(400,"请先填写该厂商的 API 密钥。")
            config.update(provider=kind,deepseek_base_url=base,request_timeout_seconds=12)
            try:
                result={"models":DeepSeek(key,config,lambda:False).models()}
            except ProviderError as e:
                from .provider import failure_hint
                raise HTTPError(400,"无法读取模型列表（"+e.code+"）。"+failure_hint(e.code,kind)+" 也可手填模型 ID。") from None
        elif path == '/api/upgrade':
            from .upgrade import run
            result = run(self.data_dir, body.get('target'))
        elif path == '/api/edition':
            result = edition.request(self.data_dir, body.get('signature'))
        elif path == '/api/credentials':
            result = self.save_credentials(body)
        elif path == '/api/control':
            action = body.get('action')
            if action not in ('pause', 'resume', 'poll'):
                raise HTTPError(400, '无效操作。')
            if action != 'poll':
                update_config(self.data_dir, {'worker_enabled': action == 'resume'})
            atomic_json(self.data_dir / 'wake.request', {'at': time.time()})
            result = {'ok': True}
        elif path == '/api/sessions':
            action = body.get('action')
            with self.store(write=True) as store:
                if action in ("new","switch"):
                    raise HTTPError(400, "请在平板新建或打开会话文件夹。")
                else:
                    number = self.integer(body.get('id'), default=0)
                    store.session(number)
                    if action == "delete":
                        if body.get("confirm") is not True:
                            raise HTTPError(400,"请先确认删除会话。")
                        try:
                            with credentials_lock(self.data_dir,exclusive=True,blocking=False):
                                store.delete_session(number)
                        except BlockingIOError:
                            raise HTTPError(409,"助手正在处理笔记，请稍后再删除。") from None
                        result = {"ok": True}
                    elif action == 'rename':
                        title = str(body.get('title', '')).strip()
                        if not 1 <= len(title) <= 80:
                            raise HTTPError(400, '会话名称需为 1～80 个字符。')
                        with store.db:
                            store.db.execute('UPDATE sessions SET title=? WHERE id=?', (title, number))
                        result = {'message': '会话名称已更新。'}
                    elif action == 'clear':
                        with store.db:
                            store.db.execute('UPDATE sessions SET context_epoch=context_epoch+1 WHERE id=?', (number,))
                        result = {'message': '此会话的模型记忆已清空，历史记录仍保留。'}
                    else:
                        raise HTTPError(400, '无效操作。')
        elif path == '/api/imports':
            from .transfer import upload
            with self.store(write=True) as store:
                result = upload(store,self.data_dir,body,session['token'])
            return result,[]
        elif path == '/api/exports' and 'session_ids' in body:
            from .transfer import export_bundle
            with self.store() as store:
                result = {'name':export_bundle(store,body['session_ids'],self.data_dir)}
        elif path == '/api/exports':
            number = self.integer(body.get('session_id'), default=0)
            with self.store() as store:
                folder = store.export_session(number, self.data_dir)
            result = {'name': folder.name}
        elif path == '/api/backups':
            name = dt.datetime.now(dt.timezone.utc).strftime('manual-web-%Y%m%dT%H%M%S%fZ.sqlite3')
            with self.store() as store:
                backup_database(store.db, self.data_dir / 'backups' / name)
            result = {'name': name}
        else:
            raise HTTPError(404, '接口不存在。')
        with self.auth() as db:
            self.audit(db, path[5:] + ':' + str(body.get('action', 'save'))[:30])
        return result, []

    def save_credentials(self, body):
        if not self.personal_vps and student_link(self.data_dir):
            raise HTTPError(409,"此账号使用学生中心配置，请在「中育账号登录 → 设置模型」中保存。")
        try:
            with credentials_lock(self.data_dir, exclusive=True, blocking=False):
                if self.personal_vps and student_link(self.data_dir):
                    from .personal_sync import restore_local_connection
                    restore_local_connection(self.data_dir)
                sync=self.personal_vps and body.get("sync_personal") is True
                blank=not str(body.get("deepseek_key","")).strip()
                current=load_config(self.data_dir)
                preserve=blank and all(body.get(k,current[k])==current[k] for k in ("provider","model","deepseek_base_url"))
                downloaded=None
                if sync and blank and not has_credentials(self.data_dir):
                    from .personal_sync import download
                    if body.get("revision")!=config_revision(current):
                        raise HTTPError(409,"配置已变化，请刷新后再保存。")
                    creds={k:body.get(k,"") for k in ("apiBase","userName","password")}
                    if not all(isinstance(v,str) and v.strip() for v in creds.values()):
                        raise HTTPError(400,"请填写中育 API、账号和密码")
                    validate_url(creds["apiBase"],"中育 API")
                    downloaded,model,key=download(self.data_dir,creds)
                    body=dict(body,provider=model["provider"],model=model["model"],deepseek_base_url=model["base"],deepseek_key=key)
                result = self._save_credentials(body)
                if downloaded:
                    with configuration_lock(self.data_dir):
                        atomic_json(self.data_dir/"personal-device.json",downloaded)
                        state=dict(state="synced",synced=int(time.time()),revision=downloaded["revision"])
                        atomic_json(self.data_dir/"personal-sync.json",state)
                        result["personal_sync"]=state
                elif sync:
                    from .personal_sync import enqueue
                    result['personal_sync'] = enqueue(self.data_dir,prefer_cloud=preserve)
                elif self.personal_vps:
                    with configuration_lock(self.data_dir):
                        result['personal_sync'] = {'state':'local'}
                        atomic_json(self.data_dir / 'personal-sync.json', result['personal_sync'])
                return result
        except BlockingIOError:
            raise HTTPError(409, '正在处理任务，请暂停处理，待当前任务完成后再更新密钥。') from None

    def _save_credentials(self, body):
        with configuration_lock(self.data_dir):
            config = load_config(self.data_dir)
            if body.get('revision') != config_revision(config):
                raise HTTPError(409, '配置已变化，请刷新后再保存。')
            fresh = not (self.data_dir / 'zy_credentials.json').exists()
            with self.store() as store:
                bound = store.meta("account")
            if fresh and bound:
                raise HTTPError(400, "账号文件缺失，请从备份恢复")
            creds = {} if fresh else load_credentials(self.data_dir)
            if not bound and (fresh or body.get('userName', creds.get('userName')) != creds.get('userName')
                              or body.get('apiBase', creds.get('apiBase')) != creds.get('apiBase')):
                if not body.get('password') or not body.get('userName','').strip():
                    raise HTTPError(400, "请填写中育账号和密码")
                validate_url(body.get('apiBase'), '中育 API')
                creds = {k:body[k] for k in ('userName','apiBase')}
            if fresh:
                if not body.get('deepseek_key','').strip():
                    raise HTTPError(400, "请填写模型密钥")
                config['worker_enabled'] = True
            if body.get('userName', creds['userName']) != creds['userName'] or body.get('apiBase', creds['apiBase']) != creds['apiBase']:
                raise HTTPError(400, '历史已绑定当前中育账号和服务器，只能更新同账号密码。')
            password = body.get('password', '')
            key = body.get('deepseek_key', '').strip()
            from .catalog import MINIMAX_HINT, unsupported_chat_model
            if unsupported_chat_model(body.get("provider", config["provider"]), body.get("model", config["model"])):
                raise HTTPError(400, MINIMAX_HINT)
            base = body.get('deepseek_base_url', config['deepseek_base_url']).rstrip('/')
            if not isinstance(password, str) or len(password) > 1024:
                raise HTTPError(400, '中育密码格式无效。')
            if key and (not 20 <= len(key) <= 1024 or any(c.isspace() for c in key)):
                raise HTTPError(400, '模型密钥格式无效。')
            if (base != config['deepseek_base_url'] or body.get('provider',config['provider'])!=config['provider']) and not key:
                raise HTTPError(400, '更换模型服务地址必须同时填写新密钥。')
            if os.environ.get("DEEPSEEK_API_KEY") and (key or base != config['deepseek_base_url']):
                raise HTTPError(400, "请先移除服务环境中的 DEEPSEEK_API_KEY")
            config['provider'] = body.get('provider', config['provider'])
            config['model'] = body.get('model', config['model']).strip()
            config['page_vision'] = body.get('page_vision', config['page_vision'])
            config['deepseek_base_url'] = base
            validate(config)
            if password and any(not s.strip() or "你的" in s or "你们" in s
                                for s in (creds["apiBase"],creds["userName"],password)):
                raise HTTPError(400,"请填写有效的中育地址、账号和密码。")
            if password:
                creds['password'] = password
                atomic_json(self.data_dir / 'zy_credentials.json', creds)
                (self.data_dir / 'token_cache.json').unlink(missing_ok=True)
            if key:
                atomic_json(self.data_dir / "model_key_binding.json", {
                    "base":base,"digest":hashlib.sha256(key.encode()).hexdigest()})
                temporary = self.data_dir / 'deepseek_key.new'
                fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, 'w') as stream:
                    stream.write(key + '\n')
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, self.data_dir / 'deepseek_key.txt')
            save_config(self.data_dir, config)
            if "nickname" in body:
                registry.setup(self.data_dir,str(body["nickname"]))
        return self.config_view()

    def __call__(self, env, start_response):
        path=env.get("PATH_INFO","")
        if (path=="/student" or path.startswith(("/student/","/api/student/")) or
                (self.personal_vps and (path.startswith("/me/") or path=="/admin")) or
                (not self.personal_vps and self.secure and path in ("/admin","/api/auth/login","/api/auth/activate"))):
            start_response("410 Gone",[("Content-Type","text/plain; charset=utf-8"),("Cache-Control","no-store")])
            return ["此入口已关闭。请打开助手首页。".encode("utf8")]
        if not self.personal_vps and (path=="/" or path.startswith("/me/")) and not hasattr(self,"hub"):
            from .student_web import serve
            return serve(self,env,start_response)
        if not self.personal_vps and self.secure and type(self) is AdminApp and path.startswith("/api/"):
            start_response("401 Unauthorized",[("Content-Type","application/json"),("Cache-Control","no-store")])
            return [b'{"error":"Sign in at /"}']
        if (not self.personal_vps and type(self) is AdminApp and not getattr(self,"workspace_child",False) and
                path.startswith("/api/") and not path.startswith(("/api/auth/","/api/student/")) and
                path!="/api/upgrade" and env.get("HTTP_HOST","").lower()==self.host):
            from .student_device import selection
            folder=selection(self.data_dir)
            workspace="original" if folder==self.data_dir else folder.name
            if ((self.data_dir/"student-active.json").exists() and env["REQUEST_METHOD"]=="POST" and
                    env.get("HTTP_X_ZY_WORKSPACE")!=workspace):
                start_response("409 Conflict",[("Content-Type","application/json"),("Cache-Control","no-store")])
                return [json.dumps({"error":"当前中育账号已切换，请刷新管理台再操作。"}).encode()]
            respond=start_response
            def scoped(status,headers):
                return respond(status,headers+[("X-ZY-Workspace",workspace)] if status.startswith("200") else headers)
            start_response=scoped
            if folder!=self.data_dir:
                with self.student_lock:
                    target=getattr(self,"workspace_app",None)
                    if target is None or target.data_dir!=folder:
                        target=AdminApp(folder,self.origin,personal_vps=False)
                        target.workspace_child=True
                        target.auth_path=self.auth_path
                        self.workspace_app=target
                return target(env,start_response)
        headers = [('Cache-Control', 'no-store'), ('X-Content-Type-Options', 'nosniff'),
                   ('Referrer-Policy', 'no-referrer'), ('X-Frame-Options', 'DENY'),
                   ('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")]
        if self.secure:
            headers.append(('Strict-Transport-Security', 'max-age=31536000'))
        status, file = 200, None
        try:
            if env.get('HTTP_HOST', '').lower() != self.host:
                raise HTTPError(421, '访问地址不正确。')
            path, method = env.get('PATH_INFO', '/'), env['REQUEST_METHOD']
            if method not in ('GET', 'POST'):
                raise HTTPError(405, '请求方法不支持。')
            query = {k: v[0] for k, v in parse_qs(env.get('QUERY_STRING', ''), max_num_fields=20).items()}
            if method == 'POST':
                if env.get('HTTP_ORIGIN') != self.origin:
                    raise HTTPError(403, '来源校验失败，请从后台页面发起操作。')
                body = self.body(env)
                if path in ('/api/auth/login', '/api/auth/activate'):
                    result, extra = self.login(env, body, path.endswith('activate'))
                else:
                    session = self.authenticate(env)
                    if not hmac.compare_digest(session['csrf'], env.get('HTTP_X_CSRF_TOKEN', '')):
                        raise HTTPError(403, '页面验证已失效，请刷新后重试。')
                    result, extra = self.mutate(path, body, session)
                headers.extend(extra)
            elif path in ('/', '/admin','/app.js','/app.css','/workspace.css','/workspace.js'):
                file = self.static / ('index.html' if path in ('/','/admin') else path[1:])
                result = None
            else:
                session = self.authenticate(env)
                if path == '/api/auth/me':
                    result = {'authenticated': True, 'csrf': session['csrf']}
                elif path == '/api/status':
                    result = self.status()
                elif path == '/api/config':
                    result = self.config_view()
                elif path == '/api/sessions':
                    page = self.integer(query.get('page'))
                    with self.store() as store:
                        result = {'items': [dict(r) for r in store.sessions(page)], 'page': page,
                                  'active_id': store.current_folder_session()['id'],
                                  'total': store.db.execute('SELECT count(*) FROM sessions').fetchone()[0]}
                elif path == '/api/history':
                    result = self.history_list(query)
                elif re.fullmatch('/api/history/[0-9]+', path):
                    with self.store() as store:
                        result = dict(store.get_exchange(self.integer(path.split('/')[-1])))
                        result['images'] = json.loads(result['images'])
                        result['metadata'] = json.loads(result['metadata'])
                elif re.fullmatch('/api/preview/[0-9]+', path):
                    from .render import Renderer
                    with self.store() as store:
                        exchange = store.get_exchange(self.integer(path.split('/')[-1]))
                        answer = exchange['answer'] or ''
                        from .transfer import cached as cached_image
                        cached=cached_image(store.db,exchange)
                    renderer = Renderer(load_config(self.data_dir))
                    renderer.hosts = []  # History never contacts third-party image servers.
                    renderer.cached_image = cached
                    result = renderer.paginate(answer)
                elif path == '/api/files':
                    result = self.files()
                elif path.startswith('/api/files/'):
                    file, extra = self.download(path)
                    headers.extend(extra)
                    result = None
                elif path == '/api/audit':
                    with self.auth() as db:
                        result = [dict(r) for r in db.execute('SELECT * FROM audit ORDER BY id DESC LIMIT 30')]
                else:
                    raise HTTPError(404, '页面或接口不存在。')
        except HTTPError as exc:
            status, result = exc.status, {'error': exc.message}
        except (ConfigError, ValueError) as exc:
            status, result = 400, {'error': str(exc)}
        except Exception as exc:
            LOG.error('request_failed code=%s', type(exc).__name__)
            status, result = 500, {'error': '操作未完成，请稍后重试；服务日志中有错误类型。'}
        if file is not None and status == 200:
            content_type = mimetypes.guess_type(file.name)[0] or 'application/octet-stream'
            headers.extend([('Content-Type', content_type + ('; charset=utf-8' if content_type.startswith('text/') else '')),
                            ('Content-Length', str(file.stat().st_size))])
            start_response('200 OK', headers)
            def stream():
                with file.open('rb') as source:
                    while chunk := source.read(65536):
                        yield chunk
            return stream()
        data = json.dumps(result, ensure_ascii=False).encode()
        headers.extend([('Content-Type', 'application/json; charset=utf-8'), ('Content-Length', str(len(data)))])
        from http import HTTPStatus
        start_response(f'{status} {HTTPStatus(status).phrase}', headers)
        return [data]
