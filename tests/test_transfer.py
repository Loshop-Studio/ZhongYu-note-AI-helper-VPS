import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from test_vps import Base
from vps import transfer
from vps.state import Store


class Transfers(unittest.TestCase):
    def test_batch_import_idempotent_and_atomic(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            a=Store(root/"source.sqlite3")
            b=Store(root/"target.sqlite3")
            try:
                s=a.active_session()["id"]
                with a.db:
                    a.db.execute("INSERT INTO exchanges(session_id,question,answer,created,day,outcome) VALUES (?,?,?,?,?,?)",
                                 (s,"为什么海洋呈蓝色","海水的光谱吸收",1,"2026-12-05","success"))
                    second=a.db.execute("INSERT INTO sessions(title,created) VALUES ('空会话',2)").lastrowid
                out=root/"exports"/transfer.export_bundle(a,[s,second],root)
                self.assertEqual(transfer.restore(b,out),dict(imported=2,turns=1,skipped=0))
                self.assertEqual(transfer.restore(b,out)["skipped"],2)
                self.assertEqual(b.db.execute("SELECT count(*) FROM jobs").fetchone()[0],0)
                self.assertEqual(b.db.execute("SELECT count(*) FROM daily_uses").fetchone()[0],0)
                self.assertEqual(transfer.restore(a,out)["skipped"],2)
                old=a.export_session(s,root)/"conversation.json"
                self.assertEqual(transfer.restore(b,old)["skipped"],1)
                broken=root/"broken.zip"
                with zipfile.ZipFile(out) as src,zipfile.ZipFile(broken,"w") as dest:
                    for f in src.namelist():
                        if f.endswith("/1.json"):dest.writestr(f,src.read(f).replace('海洋'.encode(),'天空'.encode()))
                        elif f.endswith("/2.json"):dest.writestr(f,b"{}")
                        else:dest.writestr(f,src.read(f))
                with self.assertRaises(ValueError):transfer.restore(b,broken)
                self.assertEqual(b.db.execute("SELECT count(*) FROM sessions").fetchone()[0],3)
            finally:a.close();b.close()
