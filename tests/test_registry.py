import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from test_vps import Base
from vps import registry,edition
from vps.settings import load_config,update_config,atomic_json


class ReportTests(unittest.TestCase):
    def test_prompt_default_and_existing_choice(self):
        with tempfile.TemporaryDirectory() as d, patch.object(edition,'developer',return_value=True):
            folder=Path(d)
            self.assertTrue(load_config(folder)["share_custom_prompt"])
            update_config(folder,{"system_prompt":"new"})
            self.assertEqual(registry.runtime_info(folder)["prompt"],"new")
            update_config(folder,{"share_custom_prompt":False})
            self.assertIsNone(registry.runtime_info(folder)["prompt"])
            update_config(folder,{"system_prompt":"changed"})
            self.assertFalse(load_config(folder)["share_custom_prompt"])

    def test_student_prompt_replication_and_local_choices(self):
        from vps import account_prompt as p
        with tempfile.TemporaryDirectory() as d, patch.object(edition,"developer",return_value=True):
            folder=Path(d)
            update_config(folder,dict(system_prompt="first",poll_interval_seconds=31))
            packet,stamp=p.prepare(folder,"owner")
            self.assertEqual(packet,dict(owner="owner",text="first",revision=0))
            p.apply(folder,stamp,dict(owner="different",text="wrong",revision=1))
            self.assertEqual(load_config(folder)["system_prompt"],"first")
            p.apply(folder,stamp,dict(owner="owner",text="cloud",revision=1))
            self.assertEqual(load_config(folder)["system_prompt"],"cloud")
            self.assertEqual(load_config(folder)["poll_interval_seconds"],31)
            self.assertNotIn("text",p.prepare(folder,"owner")[0])
            update_config(folder,dict(system_prompt="edited"))
            packet,stamp=p.prepare(folder,"owner")
            self.assertEqual(packet,dict(owner="owner",text="edited",revision=1))
            update_config(folder,dict(system_prompt="later"))
            p.apply(folder,stamp,dict(owner="owner",text="cloud",revision=2))
            self.assertEqual(load_config(folder)["system_prompt"],"later")
            update_config(folder,dict(share_custom_prompt=False))
            packet,stamp=p.prepare(folder,"owner")
            self.assertIsNone(packet["text"])
            p.apply(folder,stamp,dict(owner="owner",text="private",revision=2))
            self.assertEqual(load_config(folder)["system_prompt"],"later")
            self.assertNotIn("text",p.prepare(folder,"owner")[0])

    def test_device_requests_identify_the_client(self):
        import threading
        from vps import student_client,upgrade
        with patch.object(registry,"read",return_value={"secret":"test","account":"test"}), \
                patch.object(registry,"verified",return_value={"revision":1}), \
                patch.object(registry,"build_opener") as opener:
            opener.return_value.open.return_value.__enter__.return_value.read.return_value=b'{"changed":true}'
            registry.wait_policy(Path("."),threading.Event(),time.monotonic()+60)
            self.assertEqual(opener.return_value.open.call_args.args[0].get_header("User-agent"),"ZhongYuNoteAI/"+upgrade.VERSION)
        with patch.object(student_client,"build_opener") as opener:
            opener.return_value.open.return_value.__enter__.return_value.read.return_value=b'{}'
            student_client.post(student_client.PORTAL+"heartbeat",{})
            self.assertEqual(opener.return_value.open.call_args.args[0].get_header("User-agent"),"ZhongYuNoteAI/"+upgrade.VERSION)

    def test_client_type_distinguishes_worker_modes(self):
        with patch.object(registry.os, "name", "nt"):
            self.assertEqual(registry.client_type(), "windows")
            self.assertEqual(registry.client_type(True), "classroom")
        with patch.object(registry.os, "name", "posix"):
            self.assertEqual(registry.client_type(), "vps")

    def test_runtime_has_no_key_or_endpoint_and_respects_prompt_setting(self):
        with tempfile.TemporaryDirectory() as d, patch.object(edition,'developer',return_value=True):
            folder=Path(d)
            key='private-key-123456789099'
            (folder/'deepseek_key.txt').write_text(key)
            atomic_json(folder/'ai_config.json',dict(model="example",system_prompt="sensitive "+key))
            self.assertIsNone(registry.runtime_info(folder)["prompt"])
            update_config(folder,{"share_custom_prompt":True})
            r=registry.runtime_info(folder)
            self.assertTrue(r["key_set"])
            self.assertEqual(r["model"],"example")
            self.assertEqual(r["source"],"custom")
            self.assertNotIn(key,str(r))
            self.assertNotIn("https://",str(r))
            atomic_json(folder/"model-call.json",dict(provider="deepseek",model="example",result="http_401",at=1))
            self.assertEqual(registry.runtime_info(folder)["result"],"http_401")
            update_config(folder,{"model":"second","share_custom_prompt":False})
            self.assertNotIn("result",registry.runtime_info(folder))
            self.assertIsNone(registry.runtime_info(folder)["prompt"])
from vps.provider import trim_formula
from Crypto.Signature import eddsa


class RegistryTest(unittest.TestCase):
    def test_lease_scope_expiry_and_revoke(self):
        with tempfile.TemporaryDirectory() as temp:
            client=Path(temp)
            seed=bytes(range(32))
            key=eddsa.import_private_key(seed)
            registry.setup(client,"甲")
            secret=registry.read(client,"device.json")["secret"]
            now=int(time.time())
            with patch.object(registry,"PUBLIC",key.public_key().export_key(format="raw").hex()):
                def issue(enabled):
                    expires=now+86400
                    lease=dict(dev=enabled,expires=expires,sig=eddsa.new(key,"rfc8032").sign(
                        registry.message(registry.identity(secret),enabled,expires)).hex())
                    atomic_json(client/"device-lease.json",lease)
                    return lease
                issue(False)
                self.assertFalse(edition.developer(client))
                lease=issue(True)
                self.assertTrue(edition.developer(client))
                update_config(client,dict(daily_use_limit=25))
                with patch("time.time",return_value=now+90000):
                    self.assertFalse(edition.developer(client))
                other=client/"other"
                other.mkdir()
                registry.setup(other,"甲")
                self.assertFalse(registry.verified(other,lease))
                self.assertFalse(registry.verified(client,dict(lease,expires=now+500)))
                issue(False)
                self.assertEqual(load_config(client)["daily_use_limit"],10)
                issue(True)
                self.assertEqual(load_config(client)["daily_use_limit"],25)

    def test_truncated_math_only(self):
        self.assertEqual(trim_formula(r"公式 $a$ 然后 \[\frac{x}"),"公式 $a$ 然后")
        self.assertEqual(trim_formula(r"\(x\) 文本"),r"\(x\) 文本")
