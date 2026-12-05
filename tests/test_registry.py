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
