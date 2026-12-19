import base64
import contextlib
import json
import secrets
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))
from windows_hub import Hub
from vps.admin import AdminApp,HTTPError
from vps import personal_sync, student_client as cloud, student_device as device
from vps.settings import atomic_json,load_config,load_key,student_link
from vps.state import Store


def saved(name,kind="deepseek",revision=1):
    password="fixture-password-"+name
    salt=("11" if name=="A" else "22")*16
    base=cloud.PROVIDERS[kind][1]
    iv=secrets.token_bytes(12)
    key="fixture-private-model-key-"+name+kind
    data,tag=cloud.cipher(password,salt,kind,base,iv).encrypt_and_digest(key.encode())
    return dict(verified=True,username=name,school=cloud.SXZ,active=kind,salt=salt,revision=revision,
                keys=[dict(provider=kind,base=base,model=name+"-model",iv=base64.b64encode(iv).decode(),
                           ciphertext=base64.b64encode(data+tag).decode())])


class DeviceIntegration(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        def login(school,name,password,instance,label,allow_http):
            if password!="fixture-password-"+name:
                raise ValueError("学校未接受测试密码")
            return dict(profile=saved(name),token="device-session-"+name)
        stub=patch.object(cloud,"login",side_effect=login)
        self.login=stub.start()
        self.addCleanup(stub.stop)

    def connect(self,app,name,password=None):
        return device.connect(app,{},dict(school=cloud.SXZ,username=name,password=password or "fixture-password-"+name,
                                          device="教室一体机 6",allow_http=True))

    def test_switch_keeps_separate_configuration_and_history(self):
        app=AdminApp(self.root,"http://127.0.0.1",personal_vps=False)
        self.connect(app,"A")
        first=device.selection(self.root)
        with contextlib.closing(Store(first/"worker.sqlite3")) as store:
            store.set_meta("fixture-history","only-A")
        with self.assertRaises(ValueError):
            self.connect(app,"B","incorrect")
        self.assertEqual(device.selection(self.root),first)
        self.connect(app,"B")
        second=device.selection(self.root)
        self.assertNotEqual(first,second)
        with contextlib.closing(Store(second/"worker.sqlite3")) as store:
            self.assertFalse(store.meta("fixture-history"))
        self.assertEqual(load_key(second),"fixture-private-model-key-Bdeepseek")
        self.connect(app,"A")
        self.assertEqual(device.selection(self.root),first)
        self.assertNotIn("fixture-private-model-key",(first/"student-link.json").read_text("utf8"))
        with patch.object(cloud,"post",side_effect=[{"ok":True},{"profile":saved("A","kimi",2)}]) as remote:
            device.heartbeat(first)
            self.assertEqual(remote.call_args_list[1].args[1]["revision"],1)
        self.assertEqual((load_config(first)["provider"],load_key(first)),("kimi","fixture-private-model-key-Akimi"))
        self.assertTrue(student_link(first)["activated"])
        self.assertEqual(load_config(second)["provider"],"deepseek")

    def test_fresh_personal_download_and_blank_key_does_not_publish_old_value(self):
        from vps.settings import config_revision
        app=AdminApp(self.root,"http://127.0.0.1")
        Store(self.root/"worker.sqlite3").close()
        creds=dict(apiBase=cloud.SXZ,userName="A",password="fixture-password-A",sync_personal=True,
                   revision=config_revision(load_config(self.root)),deepseek_key="")
        result=app.save_credentials(creds)
        self.assertEqual(result["personal_sync"]["state"],"synced")
        self.assertEqual(load_key(self.root),"fixture-private-model-key-Adeepseek")
        self.assertNotIn("fixture-private",str(result))
        creds["revision"]=config_revision(load_config(self.root))
        app.save_credentials(creds)
        self.login.side_effect=None
        self.login.return_value=dict(profile=saved("A","kimi",3),token="fresh")
        with patch.object(cloud,"save_model") as write:
            personal_sync.publish_pending(self.root)
            write.assert_not_called()
        self.assertEqual(load_key(self.root),"fixture-private-model-key-Akimi")
        self.assertNotIn("fixture-private",(self.root/"personal-device.json").read_text("utf8"))

    def test_shared_quota_fails_closed_and_migrates_legacy_uses(self):
        from vps import account_usage
        from vps.worker import Worker
        from threading import Event
        hub=Hub(self.root)
        self.connect(hub,"A")
        folder=self.root/"users"/next(iter(hub.names()))
        link=student_link(folder)
        atomic_json(folder/"student-link.json",dict(link,activated=True))
        seen=[]
        def sync(url,body,token,timeout):
            self.assertEqual(url,cloud.PORTAL+"usage")
            self.assertEqual(token,link["token"])
            self.assertNotIn("fixture",json.dumps(body))
            seen.append(body)
            return dict(used=5,limit=5,day=account_usage.day(),decision="allow" if body.get("job")==account_usage.fingerprint("job") else "full")
        with contextlib.closing(Store(folder/"worker.sqlite3")) as store:
            store.reserve_use(account_usage.day(),"legacy",10)
            worker=Worker(folder,store,Event())
            with patch.object(cloud,"post",side_effect=sync):
                self.assertTrue(worker.admit("job"))
                self.assertTrue(worker.admit("job",delivery=True))
                self.assertFalse(worker.admit("other"))
                self.assertEqual(seen[0]["previous"],[account_usage.fingerprint("legacy")])
                self.assertEqual(len(seen),3)
                self.assertEqual(account_usage.cached(folder)["used"],5)
            with patch.object(cloud,"post",side_effect=cloud.TemporaryError("offline")):
                with self.assertRaises(cloud.TemporaryError):worker.admit("offline")
            self.assertEqual(store.db.execute("SELECT count(*) FROM daily_uses").fetchone()[0],2)

    def test_personal_sync_verifies_encrypted_key_and_preserves_root(self):
        creds = dict(apiBase=cloud.SXZ, userName="A", password="fixture-password-A")
        key = "fixture-private-model-key-published"
        atomic_json(self.root/"zy_credentials.json", creds)
        (self.root/"deepseek_key.txt").write_text(key, encoding="utf8")
        with contextlib.closing(Store(self.root/"worker.sqlite3")) as store:
            store.bind_account(creds)
        def settings(url, body, token):
            self.assertEqual(url, cloud.PORTAL+"settings")
            self.assertNotIn(key, json.dumps(body))
            self.assertNotIn(creds["password"], json.dumps(body))
            model = {name:body[name] for name in ("model","provider","base")}
            model.update(body["sealed"])
            return dict(salt=body["owner"], revision=2, active=body["provider"], keys=[model])
        personal_sync.enqueue(self.root)
        with patch.object(cloud, "post", side_effect=settings) as remote:
            personal_sync.publish_pending(self.root)
            personal_sync.publish_pending(self.root)
            self.assertEqual(remote.call_count, 1)
        marker = (self.root/"personal-sync.json").read_text("utf8")
        self.assertEqual(json.loads(marker)["state"], "synced")
        self.assertNotIn(key, marker)
        self.assertNotIn(creds["password"], marker)
        self.assertFalse((self.root/"student-link.json").exists())
        self.assertEqual(load_key(self.root), key)
        conf = json.loads((self.root/"ai_config.json").read_text("utf8")) if (self.root/"ai_config.json").exists() else {}
        atomic_json(self.root/"ai_config.json", dict(conf, poll_interval_seconds=55))
        updated = saved("A", "kimi", 3)
        with patch.object(cloud, "post", side_effect=[{"ok":True},{"profile":updated}]):
            personal_sync.refresh(self.root)
        self.assertEqual((load_config(self.root)["provider"], load_key(self.root)), ("kimi","fixture-private-model-key-Akimi"))
        self.assertEqual(json.loads((self.root/"ai_config.json").read_text("utf8"))["poll_interval_seconds"], 55)
        personal_sync.enqueue(self.root)
        with patch.object(cloud, "login", side_effect=cloud.TemporaryError("temporary")):
            personal_sync.publish_pending(self.root)
        state = json.loads((self.root/"personal-sync.json").read_text("utf8"))
        self.assertEqual((state["state"], state["attempts"]), ("pending", 1))
        self.assertEqual(load_key(self.root), "fixture-private-model-key-Akimi")

    def test_hub_matches_existing_accounts_and_personal_vps_rejects_enrollment(self):
        hub=Hub(self.root)
        self.connect(hub,"A");self.connect(hub,"B");self.connect(hub,"A")
        self.assertEqual(len(hub.names()),2)
        self.assertEqual({student_link(self.root/"users"/k)["credentials"]["userName"] for k in hub.names()},{"A","B"})
        public=AdminApp(self.root/"vps","https://vps.example")
        self.login.reset_mock()
        with self.assertRaisesRegex(ValueError,"个人端"):
            self.connect(public,"B")
        self.login.assert_not_called()
        self.assertFalse((public.data_dir/"student-active.json").exists())
        self.assertFalse((public.data_dir/"student-vps-users.json").exists())
