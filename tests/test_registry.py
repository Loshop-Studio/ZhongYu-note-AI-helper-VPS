import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from test_vps import Base
from vps import registry,edition
from vps.settings import load_config,update_config,atomic_json
from vps.provider import trim_formula
from Crypto.Signature import eddsa


class RegistryTest(unittest.TestCase):
    def test_lease_scope_expiry_and_revoke(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            client=root/"device"
            client.mkdir()
            seed=bytes(range(32))
            key=eddsa.import_private_key(seed)
            (root/"registry.key").write_bytes(seed)
            registry.setup(client,"甲")
            secret=registry.read(client,"device.json")["secret"]
            payload=dict(name="甲",version="v2.5.0",uses=2,limit=10,phase="idle",active=False)
            now=int(time.time())
            with patch.object(registry,"PUBLIC",key.public_key().export_key(format="raw").hex()):
                def pull(offset):
                    with patch("time.time",return_value=now+offset):
                        lease=registry.receive(root,secret,payload)
                        atomic_json(client/"device-lease.json",lease)
                        return lease
                def change(value):
                    registry.manage(root,dict(id=registry.identity(secret),dev=value))
                pull(0)
                self.assertTrue(registry.verified(client))
                self.assertFalse(edition.developer(client))
                change(True)
                lease=pull(10)
                self.assertTrue(edition.developer(client))
                update_config(client,dict(daily_use_limit=25))
                with patch("time.time",return_value=now+90000):
                    self.assertFalse(edition.developer(client))
                other=root/"other"
                other.mkdir()
                registry.setup(other,"甲")
                self.assertFalse(registry.verified(other,lease))
                self.assertFalse(registry.verified(client,dict(lease,expires=now+500)))
                change(False)
                pull(20)
                self.assertEqual(load_config(client)["daily_use_limit"],10)
                change(True)
                pull(30)
                self.assertEqual(load_config(client)["daily_use_limit"],25)
                with self.assertRaises(ValueError):
                    registry.receive(root,secret,dict(payload,password="unexpected"))

    def test_truncated_math_only(self):
        self.assertEqual(trim_formula(r"公式 $a$ 然后 \[\frac{x}"),"公式 $a$ 然后")
        self.assertEqual(trim_formula(r"\(x\) 文本"),r"\(x\) 文本")
