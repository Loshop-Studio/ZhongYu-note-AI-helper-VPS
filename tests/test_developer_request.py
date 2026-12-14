"""All grants, credentials and directories in these tests are disposable."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from Crypto.Signature import eddsa

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from vps import developer_request as client, edition, registry
from vps.settings import atomic_json, load_config


class DeveloperRequest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.user = self.root / "personal"
        self.hub = self.root / "hub"
        self.key = eddsa.import_private_key(bytes(range(32)))
        for guard in (patch.dict(os.environ, ZY_DATA_DIR=str(self.user), ZY_HUB_DIR=str(self.hub)),
                      patch.object(edition, "PUBLIC", self.key.public_key().export_key(format="raw").hex()),
                      patch("socket.socket.connect", side_effect=AssertionError("No network"))):
            guard.start()
            self.addCleanup(guard.stop)
        self.target = client.discover()[0][0]

    def sign(self, code):
        return eddsa.new(self.key, "rfc8032").sign(edition.message(code)).hex()

    def test_roundtrip_with_management_console(self):
        self.assertFalse(client.status(self.target).code)
        self.assertFalse(self.user.exists())
        first = client.apply(self.target)
        self.assertEqual(first, client.apply(self.target))
        self.assertEqual(first.code, edition.request(self.user)["code"])
        signature = self.sign(first.code).upper()
        grant = client.apply(self.target, first.code, signature[:64] + "\r\n" + signature[64:])
        self.assertTrue(grant.enabled and grant.signed)
        self.assertTrue(edition.request(self.user)["developer"])
        self.assertEqual(edition.grant(self.user)["signature"], signature.lower())
        self.assertEqual({p.name for p in self.user.iterdir()}, {"configuration.lock", "edition.json"})

    def test_reads_console_request_and_rejects_wrong_stale_and_corrupt(self):
        self.user.mkdir()
        code = edition.request(self.user)["code"]
        path = self.user / "edition.json"
        original = path.read_bytes()
        self.assertEqual(client.status(self.target).code, code)
        for bad in ("", "not-a-grant", "f" * 128, self.sign("ZY1-" + "1" * 32)):
            with self.assertRaises(ValueError):
                client.apply(self.target, code, bad)
            self.assertEqual(path.read_bytes(), original)
        atomic_json(path, {"code": "ZY1-" + "2" * 32})
        with self.assertRaises(ValueError):
            client.apply(self.target, code, self.sign(code))
        for raw in (b"{", b"{}", b"null", b'{"code":"bad"}', b"\x00"):
            path.write_bytes(raw)
            with self.assertRaises(ValueError):
                client.apply(self.target)
            self.assertEqual(path.read_bytes(), raw)

    def test_does_not_overwrite_existing_grant_or_change_config(self):
        self.user.mkdir()
        code = "ZYT1-" + "a" * 32
        atomic_json(self.user / "edition.json", dict(code=code, signature=self.sign(code)))
        atomic_json(self.user / "ai_config.json", dict(daily_use_limit=23))
        before = (self.user / "edition.json").read_bytes()
        self.assertTrue(client.status(self.target).enabled)
        with self.assertRaises(ValueError):
            client.apply(self.target, code, "f" * 128)
        self.assertEqual(before, (self.user / "edition.json").read_bytes())
        self.assertEqual(load_config(self.user)["daily_use_limit"], 23)

    def test_server_policy_has_priority(self):
        code = client.apply(self.target).code
        with patch.object(registry, "verified", return_value=dict(account="user", dev=False,
                                                                  banned=False, expires=time.time()+10)):
            result = client.apply(self.target, code, self.sign(code))
            self.assertTrue(result.signed)
            self.assertFalse(result.enabled)
            self.assertIn("管理员", result.hint)

    def test_hub_isolates_accounts_and_skips_archived(self):
        accounts = {}
        for letter in "abc":
            key = letter * 32
            (self.hub / "users" / key).mkdir(parents=True)
            accounts[key] = dict(name=letter, archived=letter == "c")
        accounts["../outside"] = dict(name="ignored")
        atomic_json(self.hub / "accounts.json", accounts)
        personal, a, b = client.discover()[0]
        self.assertEqual(client.manual_targets(a.folder), [a])
        a_code, b_code = client.apply(a).code, client.apply(b).code
        self.assertNotEqual(a_code, b_code)
        with self.assertRaises(ValueError):
            client.apply(b, b_code, self.sign(a_code))
        self.assertTrue(client.apply(a, a_code, self.sign(a_code)).enabled)
        self.assertFalse(client.status(b).signed)
        self.assertFalse(personal.folder.exists())
        accounts["b" * 32]["archived"] = True
        atomic_json(self.hub / "accounts.json", accounts)
        with self.assertRaises(ValueError):
            client.apply(b, b_code, self.sign(b_code))

    def test_selected_personal_workspace(self):
        key = "d" * 64
        folder = self.user / "student-users" / key
        folder.mkdir(parents=True)
        atomic_json(folder / "student-link.json", {})
        atomic_json(self.user / "student-active.json", {"workspace": key})
        self.assertEqual(client.personal_dir(), folder)
        with self.assertRaises(ValueError):
            client.apply(self.target)
        atomic_json(self.user / "zy_credentials.json", {})
        self.assertEqual(client.personal_dir(), self.user)
        with self.assertRaises(ValueError):
            client.manual_targets(self.root)
