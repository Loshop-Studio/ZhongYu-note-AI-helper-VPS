"""Durable jobs, page outbox, daily budgets and history; no 300-record eviction."""
import contextlib
import hashlib
import json
import sqlite3
import time
from pathlib import Path
from .archive import Archive


class AlreadyRunning(RuntimeError):
    pass


@contextlib.contextmanager
def instance_lock(data_dir):
    from . import locks as fcntl
    with (Path(data_dir) / "worker.lock").open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise AlreadyRunning("已有 AI worker 使用此数据目录") from None
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def job_key(folder, note):
    # Include title as some clients do not bump updateTime on a rename.
    payload = [str(folder), str(note["fileId"]), str(note.get("updateTime") or
               note.get("createTime") or ""), str(note.get("fileName") or "")]
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False).encode()).hexdigest()


def account_identity(credentials):
    # Historical database encoding differs from the device registration format.
    return hashlib.sha256(json.dumps([credentials["apiBase"].rstrip("/"),
                                      credentials["userName"]]).encode()).hexdigest()


class Store(Archive):
    def __init__(self, path, readonly=False):
        self.path = Path(path).resolve()
        self.db = sqlite3.connect(self.path.as_uri() + '?mode=ro' if readonly else self.path,
                                  timeout=30, uri=readonly)
        self.db.row_factory = sqlite3.Row
        if readonly:
            if self.meta('archive_version') != '2':
                self.db.close()
                raise ValueError('请先启动新版服务完成历史迁移')
            return
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, folder TEXT NOT NULL, note_id TEXT NOT NULL,
                question TEXT NOT NULL, status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
                next_try REAL NOT NULL DEFAULT 0, created REAL NOT NULL, error TEXT);
            CREATE INDEX IF NOT EXISTS jobs_pending ON jobs(folder, status, next_try);
            CREATE TABLE IF NOT EXISTS page_jobs (
                job_id TEXT PRIMARY KEY REFERENCES jobs(id), page_name TEXT NOT NULL,
                stamp TEXT NOT NULL, title TEXT, publish_version INTEGER, publish_name TEXT);
            CREATE TABLE IF NOT EXISTS note_renames (
                job_id TEXT PRIMARY KEY REFERENCES jobs(id), title TEXT NOT NULL,
                fingerprint TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS illustrations (
                job_id TEXT PRIMARY KEY REFERENCES jobs(id), url TEXT NOT NULL, png BLOB NOT NULL);
            CREATE TABLE IF NOT EXISTS pages (
                job_id TEXT NOT NULL REFERENCES jobs(id), number INTEGER NOT NULL,
                name TEXT NOT NULL, lines TEXT NOT NULL, sent INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY(job_id, number));
            CREATE TABLE IF NOT EXISTS history (
                id INTEGER PRIMARY KEY, day TEXT NOT NULL, question TEXT NOT NULL, answer TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS budget (day TEXT PRIMARY KEY, requests INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS daily_uses (
                day TEXT NOT NULL, job_id TEXT NOT NULL,
                PRIMARY KEY (day, job_id));
        """)
        self.migrate_archive()
        self.ensure_search_index()

    def close(self):
        self.db.close()

    def meta(self, key, default=None):
        row = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def set_meta(self, key, value):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (key, str(value)))

    def bind_account(self, credentials):
        identity = account_identity(credentials)
        old = self.meta("account")
        if old and old != identity:
            raise ValueError("此数据目录已绑定其他账号或服务器，请使用新的数据目录")
        self.set_meta("account", identity)

    def identity(self, folder, note):
        identity = job_key(folder, note)
        if note.get("version") is not None:
            # Preserve legacy job IDs on first encounter. Detect later body-only saves.
            version = str(note["version"])
            key = "version:" + identity
            first_version = self.meta(key)
            if first_version is None:
                self.db.execute("INSERT INTO meta VALUES (?,?)", (key, version))
            elif version != first_version:
                identity = hashlib.sha256((identity + ":" + version).encode()).hexdigest()
        return identity

    def discover(self, folder, notes, ignore_existing):
        initial = self.meta("initialized:" + folder) is None
        count = 0
        with self.db:
            for note in notes:
                identity = self.identity(folder,note)
                cursor = self.db.execute(
                    "INSERT OR IGNORE INTO jobs(id,folder,note_id,question,status,created) VALUES (?,?,?,?,?,?)",
                    (identity, folder, str(note["fileId"]), str(note.get("fileName") or ""),
                     "ignored" if initial and ignore_existing else "pending", time.time()))
                count += cursor.rowcount
            self.db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", ("initialized:" + folder, "1"))
        return count, initial and ignore_existing

    def pending(self, folder, limit):
        return self.db.execute(
            "SELECT * FROM jobs WHERE folder=? AND status='pending' AND next_try<=? ORDER BY created,rowid LIMIT ?",
            (folder, time.time(), limit)).fetchall()

    def start_attempt(self, job_id):
        with self.db:
            self.db.execute("UPDATE jobs SET attempts=attempts+1 WHERE id=?", (job_id,))
        return self.db.execute("SELECT attempts FROM jobs WHERE id=?", (job_id,)).fetchone()[0]

    def retry(self, job_id, error, delay):
        with self.db:
            self.db.execute("UPDATE jobs SET error=?,next_try=? WHERE id=?", (error, time.time() + delay, job_id))

    def defer_budget(self, job_id, delay):
        with self.db:
            self.db.execute("UPDATE jobs SET attempts=max(0,attempts-1),error='daily_limit',next_try=? WHERE id=?",
                            (time.time() + delay, job_id))

    def ready(self, job, pages, day=None, answer=None, success=True, metadata=None, illustration=None):
        with self.db:
            status = self.db.execute('SELECT status FROM jobs WHERE id=?', (job['id'],)).fetchone()
            if status and status[0] in ('ready', 'done'):
                return
            question = " ".join(job["question"].split()) or "图片提问"
            if illustration:
                self.db.execute("INSERT INTO illustrations VALUES (?,?,?)", (job["id"], *illustration))
            self.db.execute("INSERT INTO pages VALUES (?,?,?,?,0)",
                            (job["id"], 1, f"AI回复-{question}",
                             json.dumps({"pages": pages}, ensure_ascii=False)))
            self.db.execute("UPDATE jobs SET status='ready',error=NULL WHERE id=?", (job["id"],))
            if job["folder"].startswith("note:") and isinstance(job, dict):
                if job.get("page_title"):
                    self.db.execute("UPDATE page_jobs SET title=? WHERE job_id=?", (job["page_title"],job["id"]))
                if job.get("transcript"):
                    self.db.execute("UPDATE exchanges SET question=? WHERE job_id=?", (job["transcript"],job["id"]))
            if isinstance(job, dict) and job.get("topic"):
                self.db.execute("UPDATE exchanges SET question=? WHERE job_id=?", (question,job["id"]))
                if job.get("rename_stamp"):
                    self.db.execute("INSERT INTO note_renames(job_id,title,fingerprint) VALUES (?,?,?)",
                                    (job["id"],question,job["rename_stamp"]))
            if day and answer is not None:
                self.archive_answer(job, day, answer, success, metadata)

    def finish_rename(self, task, renamed):
        with self.db:
            if renamed:
                self.db.execute("""INSERT OR IGNORE INTO jobs(id,folder,note_id,question,status,created,error)
                    VALUES (?,?,?,'','ignored',?,'auto_rename')""",
                    (self.identity(task["folder"],renamed), task["folder"],task["note_id"],time.time()))
            self.db.execute("DELETE FROM note_renames WHERE job_id=?", (task["job_id"],))

    def outbox(self, folder, limit=10):
        return self.db.execute("""SELECT pages.*, jobs.created,
            (SELECT count(*) FROM pages p WHERE p.job_id=pages.job_id) AS total
            FROM pages JOIN jobs ON jobs.id=pages.job_id
            WHERE jobs.folder=? AND jobs.status='ready' AND pages.sent=0 ORDER BY jobs.created,pages.number LIMIT ?""",
                               (folder, limit)).fetchall()

    def sent(self, job_id, number):
        with self.db:
            self.db.execute("UPDATE pages SET sent=1 WHERE job_id=? AND number=?", (job_id, number))
            if not self.db.execute("SELECT 1 FROM pages WHERE job_id=? AND sent=0", (job_id,)).fetchone():
                self.db.execute("UPDATE jobs SET status='done' WHERE id=?", (job_id,))
                # Keep dedupe records permanently, but do not retain delivered images/text forever.
                self.db.execute("DELETE FROM pages WHERE job_id=?", (job_id,))
                self.db.execute("UPDATE jobs SET question='' WHERE id=?", (job_id,))

    def reserve_use(self, day, job_id, limit):
        # Commands, answers and retries share a persistent allowance per incoming job.
        self.db.execute("BEGIN IMMEDIATE")
        try:
            admitted = self.db.execute(
                "SELECT 1 FROM daily_uses WHERE day=? AND job_id=?", (day, job_id)).fetchone()
            if not admitted:
                used = self.db.execute("SELECT count(*) FROM daily_uses WHERE day=?", (day,)).fetchone()[0]
                if used >= limit:
                    self.db.commit()
                    return False
                self.db.execute("INSERT INTO daily_uses VALUES (?,?)", (day, job_id))
            self.db.commit()
            return True
        except BaseException:
            self.db.rollback()
            raise

    def silence_job(self, job_id):
        with self.db:
            self.db.execute("DELETE FROM pages WHERE job_id=?", (job_id,))
            self.db.execute("UPDATE jobs SET status='ignored', question='', error='daily_use_limit' WHERE id=?",
                            (job_id,))

    def silence_excess_pending(self, day, folder, limit):
        with self.db:
            self.db.execute("""UPDATE jobs SET status='ignored', question='', error='daily_use_limit'
                WHERE folder=? AND status='pending'
                AND id NOT IN (SELECT job_id FROM daily_uses WHERE day=?)
                AND (SELECT count(*) FROM daily_uses WHERE day=?)>=?""",
                (folder, day, day, limit))

    def reserve_request(self, day, limit):
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO budget VALUES (?,0)", (day,))
            cur = self.db.execute("UPDATE budget SET requests=requests+1 WHERE day=? AND requests<?", (day, limit))
        return cur.rowcount == 1

    def counts(self):
        return dict(self.db.execute("SELECT status,count(*) FROM jobs GROUP BY status").fetchall())
