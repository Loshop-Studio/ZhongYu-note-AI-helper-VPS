import json
import os
import threading
import time
from unittest.mock import Mock,patch
from Crypto.Signature import eddsa
from test_vps import Base, FakeRenderer, atomic_json
from vps import legacy_folders, notices, registry
from vps.channel import is_question
from vps.settings import load_credentials


class NoticeTests(Base):
    def setUp(self):
        super().setUp()
        self.creds=load_credentials(self.data)
        key=eddsa.import_private_key(os.urandom(32))
        public=patch.object(registry,"PUBLIC",key.public_key().export_key(format="raw").hex())
        public.start()
        self.addCleanup(public.stop)
        account=registry.account_fields(self.creds)["account"]
        secret="d"*64
        device=registry.identity(secret)
        atomic_json(self.data/"device.json",dict(account=account,secret=secret))
        now=int(time.time())
        n=dict(id="e"*32,kind="admin",title="测试",body="![no](https://example.invalid)",created=now,until=now+300)
        lease=dict(account=account,dev=True,revision=1,expires=now+600,quota=None,prompt=None,banned=False)
        signer=eddsa.new(key,"rfc8032")
        msg=["zy-notice-v1",device,account,n["id"],n["kind"],n["title"],n["body"],now,n["until"]]
        n["sig"]=signer.sign(json.dumps(msg,ensure_ascii=False,separators=(",",":")).encode()).hex()
        lease["sig"]=signer.sign(registry.policy_payload(device,lease)).hex()
        lease["notice"]=n
        self.lease=lease
        atomic_json(self.data/"device-lease.json",lease)
        self.row=dict(type=0,fileId="news",fileName="系统通知",parentId="root")

    def test_tamper_or_another_account(self):
        self.assertIsNone(notices.incoming(self.data,dict(self.creds,userName="another")))
        self.lease["notice"]["body"]="tampered"
        atomic_json(self.data/"device-lease.json",self.lease)
        with self.assertRaises(ValueError):notices.incoming(self.data,self.creds)

    def test_ack_after_retry_and_no_quota(self):
        renderer=FakeRenderer({})
        renderer.paginate_plain=renderer.paginate
        def send():
            notices.deliver(self.data,self.creds,self.store,self.channel,renderer,"root",[self.row])
        self.channel.commit_then_timeout=True
        with self.assertRaises(TimeoutError):send()
        self.assertFalse((self.data/"notice-receipt.json").exists())
        send()
        send()
        self.assertEqual(len(self.channel.uploads),1)
        self.assertFalse(is_question(self.channel.notes[0]))
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM daily_uses").fetchone()[0],0)
        self.assertIsNone(notices.incoming(self.data,self.creds))

    def test_reserved_in_both_modes(self):
        self.channel.children=Mock(return_value=[self.row,dict(self.row,fileName="旧版对话",fileId="old")])
        with patch.object(notices,"incoming",return_value=None):
            for mode in (False,True):
                atomic_json(self.data/"ai_config.json",dict(self.config,notebook_mode=mode))
                self.assertTrue(self.worker().cycle())
        self.assertEqual([c.args[0] for c in self.channel.children.call_args_list],["root","root"])
        self.provider.answer.assert_not_called()


class LegacyGroupingTests(Base):
    def setUp(self):
        super().setUp()
        self.row=dict(type=0,fileId="f",fileName="旧对话",parentId="root")
        self.kids=[dict(fileId=key,fileName=name,shared=False,parentId="f",type=12)
                   for key,name in [("q","历史问题"),("a","AI回复-历史问题")]]
        self.store.set_meta("session:f","1")
        with self.store.db as db:
            db.execute("UPDATE sessions SET title='旧对话' WHERE id=1")
            db.execute("INSERT INTO jobs(id,folder,note_id,question,status,created) VALUES('j','f','q','q','done',1)")
            db.execute("""INSERT INTO exchanges(job_id,session_id,question,answer,created,completed,day)
                          VALUES('j',1,'q','a',1,1,'d')""")

    def test_only_known_sessions_once(self):
        channel=Mock()
        channel.children.return_value=self.kids
        channel.new_subfolder.return_value="archive"
        for _ in range(2):
            legacy_folders.advance(self.store,channel,"root",[self.row,dict(self.row,fileId="unrelated")],threading.Event())
        channel.move_child_folder.assert_called_once_with("root","f","archive","旧对话")
        self.assertEqual(self.store.meta("legacy-group:root"),"done")
        self.assertTrue(legacy_folders.archived(self.store,"f"))

    def test_archived_folder_stays_silent_after_rename_move_and_mode_switch(self):
        self.store.set_meta("legacy-silent:f","1")
        self.channel.children=Mock(return_value=[dict(self.row,fileName="移回的旧会话")])
        for mode in (True,False):
            atomic_json(self.data/"ai_config.json",dict(self.config,notebook_mode=mode))
            self.assertTrue(self.worker().cycle())
        self.assertEqual([c.args[0] for c in self.channel.children.call_args_list],["root","root"])
        worker=self.worker()
        worker.prepare({"folder":"f"},self.channel,None)
        with patch.object(self.store,"outbox") as outbox:
            self.assertFalse(worker.deliver(self.channel,"f",None))
            outbox.assert_not_called()
        self.provider.answer.assert_not_called()
        self.assertEqual(self.channel.uploads,[])
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM daily_uses").fetchone()[0],0)
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM exchanges").fetchone()[0],1)

    def test_mixed_shared_and_pending_are_excluded(self):
        safe=lambda rows:legacy_folders.safe_contents(self.store,"f",rows)
        self.assertTrue(safe(self.kids))
        for extra in [dict(fileId="other"),dict(shared=True),dict(type=0),dict(isRecycleBin=True)]:
            self.assertFalse(safe([dict(self.kids[0],**extra),self.kids[1]]))
        self.store.db.execute("UPDATE jobs SET status='ready'")
        self.assertFalse(safe(self.kids))
