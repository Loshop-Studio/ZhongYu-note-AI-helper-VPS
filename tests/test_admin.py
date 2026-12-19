"""WSGI security and live-store management tests; no external services."""
import io
import json
import sqlite3
import time
from urllib.parse import urlsplit
from unittest.mock import patch

from test_vps import Base, note
from vps.admin import AdminApp
from vps.settings import atomic_json, load_config, update_config, credentials_lock


class AdminTests(Base):
    def setUp(self):
        super().setUp()
        self.rounds = patch('vps.admin.ROUNDS', 1000)
        self.rounds.start()
        self.addCleanup(self.rounds.stop)
        self.app = AdminApp(self.data, 'http://127.0.0.1:8080')
        self.cookie, self.csrf = '', ''
        self.password = 'offline-admin-password'

    def call(self, path, body=None, origin=None, csrf=None, host='127.0.0.1:8080'):
        parts = urlsplit(path)
        raw = json.dumps(body).encode() if body is not None else b''
        env = {'REQUEST_METHOD': 'POST' if body is not None else 'GET', 'PATH_INFO': parts.path,
               'QUERY_STRING': parts.query, 'HTTP_HOST': host, 'REMOTE_ADDR': '127.0.0.1',
               'HTTP_COOKIE': self.cookie, 'HTTP_ORIGIN': origin or 'http://127.0.0.1:8080',
               'HTTP_X_CSRF_TOKEN': self.csrf if csrf is None else csrf,
               'CONTENT_LENGTH': str(len(raw)), 'CONTENT_TYPE': 'application/json', 'wsgi.input': io.BytesIO(raw)}
        capture = {}
        def start(status, headers):
            capture.update(status=int(status.split()[0]), headers=dict(headers))
        raw = b''.join(self.app(env, start))
        if 'Set-Cookie' in capture['headers']:
            self.cookie = capture['headers']['Set-Cookie'].split(';')[0]
        capture['data'] = json.loads(raw) if capture['headers'].get('Content-Type', '').startswith('application/json') else raw
        return capture

    def login(self):
        link = self.app.setup_link()
        token = link.split('#activate=')[1]
        result = self.call('/api/auth/activate', {'token': token, 'password': self.password})
        self.assertEqual(result['status'], 200)
        self.csrf = result['data']['csrf']
        return token

    def test_hub_release_signature_and_architecture(self):
        from vps import hub_update as updater
        import hashlib
        from Crypto.PublicKey import ECC
        from Crypto.Signature import eddsa
        key=ECC.generate(curve="Ed25519")
        blob=b"hub test installer"
        tag="v9.10.11"
        name=updater.INSTALLER
        message=f"zhongyu-hub:{name}:{tag}:{hashlib.sha256(blob).hexdigest()}".encode()
        signature=eddsa.new(key,"rfc8032").sign(message).hex().encode()
        assets=[dict(name=n,state="uploaded") for n in (name,name+".sig")]
        release=json.dumps(dict(tag_name=tag,assets=assets)).encode()
        with patch.object(updater,"PUBLIC",key.public_key().export_key(format="raw").hex()),patch.object(updater,"fetch") as fetch:
            fetch.side_effect=[OSError(),release,signature,blob]
            result=updater.prepare(self.data,dict(target=tag))
            self.assertIn("Loshop-Studio",fetch.call_args_list[1].args[0])
            self.assertEqual(updater.download(self.data,result["download"].split("/")[-1])[0].read_bytes(),blob)
            fetch.side_effect=[signature,b"changed"]*2
            with self.assertRaises(updater.ConfigError):updater.verified_setup(tag)
            with patch.object(updater,"INSTALLER","ZhongYuAI-Setup-x64.exe"):
                fetch.side_effect=[signature,blob]*2
                with self.assertRaises(updater.ConfigError):updater.verified_setup(tag)
            fetch.side_effect=[json.dumps(dict(tag_name=updater.VERSION)).encode()]
            self.assertEqual(updater.prepare(self.data,{})["latest"],updater.VERSION)
            with self.assertRaises(updater.ConfigError):updater.verified_setup(updater.VERSION)
            with self.assertRaises(updater.ConfigError):updater.download(self.data,"../ai_config.json")

    def test_hub_update_authentication_and_download(self):
        from windows_hub import Hub
        from vps import hub_update
        self.app=Hub(self.data,"http://127.0.0.1:8080")
        with patch.object(hub_update,"latest",return_value="v3.0.0") as check:
            self.assertEqual(self.call("/api/upgrade",{})["status"],401)
            self.login()
            self.assertEqual(self.call("/api/upgrade",{},csrf="wrong")["status"],403)
            self.assertEqual(self.call("/me/api/upgrade",{})["status"],401)
            check.assert_not_called()
            self.assertEqual(self.call("/api/upgrade",{})["data"]["latest"],"v3.0.0")
            self.assertEqual(self.call("/api/upgrade",{"target":"v2.0.0"})["status"],400)
            self.app.archives.state["busy"]=True
            self.assertEqual(self.call("/api/upgrade",{"target":"v3.0.0"})["status"],409)
            self.app.archives.state["busy"]=False
            import hashlib
            blob=b"installer fixture"
            with patch.object(hub_update,"verified_setup",return_value=(blob,hashlib.sha256(blob).hexdigest())):
                result=self.call("/api/upgrade",{"target":"v3.0.0"})
            url=result["data"]["download"]
            file=self.call(url)
            self.assertEqual(file["data"],blob)
            self.assertIn("ZhongYuHub-Setup",file["headers"]["Content-Disposition"])
            (self.data/"updates"/url.split("/")[-1]).write_bytes(b"changed")
            self.assertEqual(self.call(url)["status"],400)
            self.cookie=""
            self.assertEqual(self.call(url)["status"],401)

    def test_personal_vps_uses_original_login_and_owner_history(self):
        atomic_json(self.data / "student-active.json", {"folder":"other"})
        home = self.call("/")
        self.assertEqual(home["status"], 200)
        self.assertIn(b'id="login-form"', home["data"])
        for path in ("/student", "/student/", "/admin", "/me/sessions", "/api/student/connect"):
            self.assertEqual(self.call(path)["status"], 410, path)
        self.assertEqual(self.call("/api/sessions")["status"], 401)
        self.login()
        self.cookie = ""
        login = self.call("/api/auth/login", {"password":self.password})
        self.assertEqual(login["status"], 200)
        self.assertEqual(self.call("/api/sessions")["data"]["total"],
                         self.store.db.execute("SELECT count(*) FROM sessions").fetchone()[0])
        self.assertEqual(self.call("/api/config")["data"]["personal_sync"], {})

    def test_delete_disables_folder_and_removes_history_without_refund(self):
        self.login()
        folders={"root":[dict(fileId=i,type=0,fileName=i) for i in ("a","b")],
                 "a":[note(1,"保留会话")],"b":[note(2,"待删会话")]}
        self.channel.children=folders.__getitem__
        self.worker().cycle()
        number=self.store.current_folder_session()['id']
        uses=self.call('/api/status')['data']['daily_uses']
        body=dict(action='delete',id=number)
        self.assertEqual(self.call('/api/sessions',body)['status'],400)
        body['confirm']=True
        self.assertEqual(self.call('/api/sessions',body,csrf="bad")['status'],403)
        with credentials_lock(self.data):
            self.assertEqual(self.call('/api/sessions',body)['status'],409)
        self.assertEqual(self.call('/api/sessions',body)['status'],200)
        self.assertEqual(self.store.current_folder_session()['id'],int(self.store.meta("session:a")))
        self.assertEqual(len(self.store.search_history("待删会话")),0)
        self.assertEqual(len(self.store.search_history("保留会话")),1)
        folders["b"].append(note(3))
        self.restart()
        self.worker().cycle()
        self.assertIsNone(self.store.meta("session:b"))
        self.assertEqual(self.call('/api/status')['data']['daily_uses'],uses)
        self.assertEqual(len(self.channel.uploads),2)
        self.assertEqual(list(self.store.db.execute("PRAGMA foreign_key_check")),[])
        if self.store.meta("search_index")=="trigram":
            with self.store.db:
                self.store.db.execute("INSERT INTO exchange_fts(exchange_fts,rank) VALUES ('integrity-check',1)")

    def test_auto_image_saved_previewed_and_deleted(self):
        from PIL import Image
        self.login()
        rev=self.call('/api/config')['data']['revision']
        self.assertEqual(self.call('/api/config',dict(revision=rev,changes={'auto_images':True}))['status'],200)
        self.channel.notes=[note(1,'地球的颜色')]
        self.provider.answer.return_value="海水吸收红光。\n\n[[配图:Earth]]"
        row=dict(title="File:Earth.jpg",pageid=42,imageinfo=[dict(mime="image/jpeg",
            thumburl="https://thumb.wikimedia.org/wikipedia/commons/earth.jpg",
            extmetadata=dict(Artist=dict(value="NASA"),LicenseShortName=dict(value="Public domain")))])
        with patch('vps.illustration.search',return_value=[row]) as search, patch(
                'vps.rich.fetch',return_value=Image.new("RGBA",(40,30))) as fetch:
            self.worker().cycle()
            search.assert_called_once_with("Earth")
            entry=self.store.db.execute("SELECT * FROM exchanges").fetchone()
            self.assertIn("curid=42",entry["answer"])
            preview=self.call("/api/preview/"+str(entry["id"]))["data"]
            self.assertTrue(any(r.get("photo") for p in preview for r in p))
            fetch.assert_called_once()
        self.assertEqual(self.call("/api/sessions",dict(action="delete",id=entry["session_id"],confirm=True))["status"],200)
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM illustrations").fetchone()[0],0)

    def test_delete_last_session_then_start_new_folder(self):
        self.login()
        self.assertEqual(self.call('/api/sessions',dict(action="delete",id=1,confirm=True))["status"],200)
        self.assertEqual(self.call('/api/sessions')["data"]["items"],[])
        self.channel.notes=[note(1)]
        self.worker().cycle()
        self.assertEqual(len(self.channel.uploads),1)
        self.assertGreater(self.store.current_folder_session()["id"],1)

    def test_catalog_and_discovery_never_forward_old_key_to_new_provider(self):
        self.login()
        view=self.call('/api/config')['data']
        providers=view["providers"]
        self.assertIn("claude",providers)
        with patch("vps.provider.DeepSeek.models",return_value=["model-1"]) as call:
            for body in [dict(provider="claude",base=providers["claude"][1]),
                         dict(provider="deepseek",base="https://other.invalid")]:
                self.assertEqual(self.call("/api/models",body)["status"],400)
            call.assert_not_called()
            result=self.call("/api/models",dict(provider="claude",base=providers["claude"][1],key="offline-test-key"))
            self.assertEqual(result["data"]["models"],["model-1"])
        self.assertEqual(self.call('/api/config')['data']['revision'],view['revision'])

    def test_new_account_setup_in_locked_dashboard(self):
        self.login()
        (self.data / 'zy_credentials.json').unlink()
        (self.data / 'deepseek_key.txt').unlink()
        with patch("vps.edition.developer", return_value=False):
            view = self.call('/api/config')['data']
            self.assertEqual(view['config']['daily_use_limit'],10)
            self.assertNotEqual(self.call('/api/config',dict(revision=view['revision'],
                                 changes=dict(daily_use_limit=11)))['status'],200)
            result = self.call('/api/credentials', dict(revision=view['revision'],
                userName="user",apiBase="https://school.invalid",password="dummy",
                deepseek_key="dummy-key-with-enough-characters",provider="qwen",
                deepseek_base_url="https://qwen.invalid/v1",model="vl",page_vision=True))
            self.assertEqual(result["status"],200)
            self.assertTrue(result["data"]["credentials"]["deepseek_key_set"])
            self.assertTrue(result["data"]["config"]["worker_enabled"])
            self.assertNotIn("dummy",str(result))

    def test_every_data_endpoint_requires_authentication(self):
        for path in ['/api/status', '/api/history', '/api/history/1', '/api/config', '/api/sessions',
                     '/api/files', '/api/files/backups/x.sqlite3', '/api/audit']:
            self.assertEqual(self.call(path)['status'], 401, path)
        result = self.call('/')
        self.assertEqual(result['status'], 200)
        self.assertIn(b'<!doctype html>', result['data'])
        self.assertEqual(result['headers']['X-Frame-Options'], 'DENY')

    def test_setup_is_one_time_and_password_not_stored_in_plaintext(self):
        token = self.login()
        self.assertEqual(self.call('/api/auth/activate', {'token': token, 'password': self.password})['status'], 401)
        with self.app.auth() as db:
            self.assertNotEqual(self.app.setting(db, 'password'), self.password)
            self.assertIsNone(self.app.setting(db, 'setup'))
        self.assertEqual(self.call('/api/auth/me')['status'], 200)

    def test_origin_csrf_and_host_are_checked_before_mutation(self):
        self.login()
        for kwargs in ({'origin': 'https://evil.invalid'}, {'csrf': 'invalid'}):
            self.assertEqual(self.call('/api/control', {'action': 'pause'}, **kwargs)['status'], 403)
        self.assertTrue(load_config(self.data)['worker_enabled'])
        self.assertEqual(self.call('/api/status', host='evil.invalid')['status'], 421)

    def test_session_logout_expiry_and_password_rotation(self):
        self.login()
        old_cookie = self.cookie
        result = self.call('/api/auth/password', {'current_password': self.password, 'password': 'changed-password-123'})
        self.assertEqual(result['status'], 200)
        new_cookie = self.cookie
        self.cookie = old_cookie
        self.assertEqual(self.call('/api/auth/me')['status'], 401)
        self.cookie = new_cookie
        self.csrf = result['data']['csrf']
        self.assertEqual(self.call('/api/auth/logout', {})['status'], 200)
        self.assertEqual(self.call('/api/auth/me')['status'], 401)
        self.assertEqual(self.call('/api/auth/login', {'password': self.password})['status'], 401)
        self.assertEqual(self.call('/api/auth/login', {'password': 'changed-password-123'})['status'], 200)
        with self.app.auth() as db:
            db.execute('UPDATE sessions SET expires=0')
        self.assertEqual(self.call('/api/auth/me')['status'], 401)

    def test_login_rate_limit_is_persistent(self):
        self.login()
        for _ in range(10):
            self.assertEqual(self.call('/api/auth/login', {'password': 'wrong'})['status'], 401)
        self.app = AdminApp(self.data, 'http://127.0.0.1:8080')
        self.assertEqual(self.call('/api/auth/login', {'password': 'wrong'})['status'], 429)

    def test_remote_origin_requires_https_and_secure_cookie(self):
        with self.assertRaises(ValueError):
            AdminApp(self.data, 'http://remote.invalid')
        app = AdminApp(self.data, 'https://admin.example.invalid')
        self.assertIn('; Secure', app.cookie('test'))
        self.assertIn('HttpOnly', app.cookie('test'))
        self.assertIn('SameSite=Strict', app.cookie('test'))

    def test_passwords_and_keys_never_return_in_config(self):
        self.login()
        result = self.call('/api/config')
        serialized = json.dumps(result['data'])
        self.assertNotIn('not-a-real-password', serialized)
        self.assertNotIn('offline-test-key-not-a-real-secret', serialized)
        self.assertTrue(result['data']['credentials']['password_set'])

    def test_saved_system_prompt_is_sent_on_the_next_question_in_a_batch(self):
        from vps.provider import DeepSeek
        self.login()
        worker = self.worker()
        worker.provider_factory = lambda key, config, reserve: DeepSeek(key, config, reserve)
        self.channel.notes = [note(1), note(2)]
        sent = []
        def save(prompt):
            revision = self.call('/api/config')['data']['revision']
            result = self.call('/api/config', {'revision': revision, 'changes': {'system_prompt': prompt}})
            self.assertEqual(result['status'], 200)
        save('请逐步讲解，并以“检查完成”结尾。')
        def request(provider, path, body):
            sent.append(body['messages'][0])
            if len(sent) == 1:
                save('只用两句话回答，并以“本轮已应用”结尾。')
            return {'choices': [{'message': {'content': '测试回答'}, 'finish_reason': 'stop'}]}
        with patch.object(DeepSeek, 'request', autospec=True, side_effect=request):
            self.assertTrue(worker.cycle())
        self.assertEqual(sent, [
            {'role': 'system', 'content': '请逐步讲解，并以“检查完成”结尾。'},
            {'role': 'system', 'content': '只用两句话回答，并以“本轮已应用”结尾。'}])
        status = self.call('/api/status')['data']
        self.assertEqual((status['daily_uses'], status['daily_use_limit']), (2, 6))

    def test_custom_daily_limit_updates_worker_and_preserves_usage(self):
        self.login()
        worker = self.worker()
        def set_limit(value):
            revision = self.call('/api/config')['data']['revision']
            return self.call('/api/config', {'revision': revision, 'changes': {'daily_use_limit': value}})
        self.assertEqual(set_limit(2)['status'], 200)
        self.channel.notes = [note(1), note(2), note(3, "/状态")]
        worker.cycle()
        self.assertEqual(len(self.channel.uploads), 2)
        self.assertEqual(self.store.counts(), {'done': 2, 'ignored': 1})
        self.assertEqual(set_limit(4)['status'], 200)
        self.channel.notes.append(note(4))
        worker.cycle()
        self.assertEqual(len(self.channel.uploads), 3)
        self.assertEqual(self.call('/api/status')['data']['daily_use_limit'], 4)
        self.assertEqual(set_limit(1)['status'], 200)
        self.channel.notes.append(note(5, "/余额"))
        worker.cycle()
        self.assertEqual(len(self.channel.uploads), 3)
        self.assertEqual(self.store.counts(), {'done': 3, 'ignored': 2})
        status = self.call('/api/status')['data']
        self.assertEqual((status['daily_uses'], status['daily_use_limit']), (3, 1))
        self.provider.balance.assert_not_called()

    def test_daily_limit_validation_and_old_config_default(self):
        self.login()
        config = dict(self.config)
        config.pop('daily_use_limit')
        atomic_json(self.data / 'ai_config.json', config)
        self.assertEqual(self.call('/api/config')['data']['config']['daily_use_limit'], 6)
        for value in (0, -1, 10001, True, 1.5, '10'):
            revision = self.call('/api/config')['data']['revision']
            response = self.call('/api/config', {'revision': revision, 'changes': {'daily_use_limit': value}})
            self.assertEqual(response['status'], 400, value)
        self.assertEqual(load_config(self.data)['daily_use_limit'], 6)

    def test_config_conflict_validation_and_worker_merge(self):
        self.login()
        revision = self.call('/api/config')['data']['revision']
        self.assertEqual(self.call('/api/config', {'revision': revision, 'changes': {'max_tokens': 2222}})['status'], 200)
        self.assertEqual(self.call('/api/config', {'revision': revision, 'changes': {'max_tokens': 3333}})['status'], 400)
        self.worker().update('poll_interval_seconds', 120)
        self.assertEqual(load_config(self.data)['max_tokens'], 2222)
        revision = self.call('/api/config')['data']['revision']
        self.assertEqual(self.call('/api/config', {'revision': revision, 'changes': {'max_tokens': -1}})['status'], 400)

    def test_pause_and_resume_worker_without_losing_pending_jobs(self):
        self.login()
        self.channel.notes = [note(1)]
        self.assertEqual(self.call('/api/control', {'action': 'pause'})['status'], 200)
        self.worker().cycle()
        self.provider.answer.assert_not_called()
        self.assertEqual(self.call('/api/control', {'action': 'resume'})['status'], 200)
        self.worker().cycle()
        self.assertEqual(self.provider.answer.call_count, 1)

    def test_sessions_history_filter_rename_switch_and_clear(self):
        self.login()
        self.channel.notes = [note(1, '数学题目')]
        self.worker().cycle()
        self.assertEqual(self.call('/api/sessions', {'action': 'new', 'title': '英语'})['status'], 400)
        folders = {"root":[dict(fileId=i,type=0,fileName=i) for i in ("inbox","english")],
                   "english":[note(2,"英语题目","2")],"inbox":self.channel.notes}
        self.channel.children=folders.__getitem__
        self.worker().cycle()
        self.assertEqual(self.call('/api/history?session=2')['data']['total'], 1)
        self.assertEqual(self.call('/api/history?q=数学')['data']['total'], 1)
        self.assertEqual(self.call('/api/history/1')['data']['question'], '数学题目')
        self.call('/api/sessions', {'action': 'rename', 'id': 2, 'title': '英语练习'})
        self.assertEqual(self.call('/api/sessions', {'action': 'switch', 'id': 1})['status'],400)
        self.assertEqual(self.call('/api/sessions')['data']['active_id'],3)
        self.call('/api/sessions', {'action': 'clear', 'id': 3})
        self.assertEqual(self.store.history('', 8, 12000), [])
        self.assertEqual(self.call('/api/history')['data']['total'], 2)

    def test_export_and_backup_download_and_path_confinement(self):
        self.login()
        self.channel.notes = [note(1)]
        self.worker().cycle()
        result = self.call('/api/exports', {'session_id': self.store.current_folder_session()['id']})
        path = '/api/files/exports/' + result['data']['name'] + '/conversation.json'
        result = self.call(path)
        self.assertEqual(result['status'], 200)
        self.assertIn('attachment', result['headers']['Content-Disposition'])
        self.assertEqual(result['data']['exchanges'][0]['question'], '问题1')
        result = self.call('/api/backups', {})
        name = result['data']['name']
        downloaded = self.call('/api/files/backups/' + name)
        self.assertEqual(downloaded['status'], 200)
        self.assertTrue(downloaded['data'].startswith(b'SQLite format'))
        for path in ['/api/files/backups/../../deepseek_key.txt', '/api/files/exports/x/zy_credentials.json', '/api/files/backups/../worker.sqlite3']:
            self.assertEqual(self.call(path)['status'], 404)
        self.assertEqual(len(self.call('/api/files')['data']['backups']), 1)

    def test_api_endpoint_change_requires_new_key_and_cannot_hijack_account(self):
        self.login()
        v = self.call('/api/config')['data']
        self.assertEqual(self.call('/api/config', {'revision': v['revision'], 'changes': {'deepseek_base_url':'https://other.invalid'}})['status'], 400)
        self.assertEqual(self.call('/api/credentials', {'revision': v['revision'], 'deepseek_base_url':'https://other.invalid'})['status'], 400)
        self.assertEqual(self.call('/api/credentials', {'revision': v['revision'], 'userName':'another-account'})['status'], 400)
        self.assertEqual(self.call('/api/credentials', {'revision': v['revision'], 'deepseek_key':'new-valid-offline-test-key', 'deepseek_base_url':'https://other.invalid'})['status'], 200)
        self.assertEqual(load_config(self.data)['deepseek_base_url'], 'https://other.invalid')
        self.assertEqual((self.data / 'deepseek_key.txt').read_text().strip(), 'new-valid-offline-test-key')

    def test_secret_update_waits_for_in_flight_cycle(self):
        self.login()
        revision = self.call('/api/config')['data']['revision']
        with credentials_lock(self.data):
            response = self.call('/api/credentials', {'revision':revision,'password':'new-password'})
        self.assertEqual(response['status'], 409)
        self.assertEqual(self.call('/api/credentials', {'revision':revision,'password':'new-password'})['status'], 200)

    def test_setup_expiry_and_admin_audit_never_contains_secrets(self):
        token = self.app.setup_link().split('#activate=')[1]
        with self.app.auth() as db:
            db.execute("UPDATE settings SET value='0' WHERE key='setup_expires'")
        self.assertEqual(self.call('/api/auth/activate', {'token':token,'password':self.password})['status'], 401)
        self.login()
        self.call('/api/control', {'action':'poll'})
        audit = self.call('/api/audit')['data']
        self.assertNotIn(self.password,json.dumps(audit))
        self.assertNotIn(token,json.dumps(audit))
