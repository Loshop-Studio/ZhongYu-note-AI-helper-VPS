"""Permanent conversations, bounded context, exports and consistent SQLite backups."""
import datetime as dt
import contextlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time


def backup_database(db, target):
    """Publish only a complete, checked backup; never copy a live WAL database."""
    if db.in_transaction:
        raise ValueError('backup_requires_committed_transaction')
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(prefix='.backup-', dir=target.parent)
    os.close(fd)
    try:
        with contextlib.closing(sqlite3.connect(temporary)) as dest:
            db.backup(dest, pages=256)
            if dest.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise ValueError('backup_integrity_failed')
            if dest.execute('PRAGMA foreign_key_check').fetchone():
                raise ValueError('backup_foreign_key_failed')
            # A portable backup is a single file, never a renamed database with orphan WAL files.
            dest.execute('PRAGMA journal_mode=DELETE')
        with open(temporary, 'rb+') as stream:
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return target


class Archive:
    """Mixin sharing Store's connection so history and the outbox commit together."""

    def migrate_archive(self):
        if self.meta('archive_version') == '2':
            return
        if self.meta('archive_version') is not None:
            raise ValueError('unsupported_archive_version')
        if self.db.execute('SELECT 1 FROM history LIMIT 1').fetchone() or self.db.execute('SELECT 1 FROM jobs LIMIT 1').fetchone():
            backup_database(self.db, self.path.parent / 'backups/pre-history-v2.sqlite3')
        # No executescript here: its implicit COMMIT would break atomic migration.
        statements = [
            '''CREATE TABLE IF NOT EXISTS sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
                created REAL NOT NULL, context_epoch INTEGER NOT NULL DEFAULT 0)''',
            '''CREATE TABLE IF NOT EXISTS exchanges (
                id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT UNIQUE REFERENCES jobs(id),
                legacy_id INTEGER UNIQUE, session_id INTEGER NOT NULL REFERENCES sessions(id),
                context_epoch INTEGER NOT NULL DEFAULT 0, question TEXT NOT NULL,
                answer TEXT, created REAL NOT NULL, completed REAL, day TEXT NOT NULL,
                model TEXT NOT NULL DEFAULT '', images TEXT NOT NULL DEFAULT '[]',
                metadata TEXT NOT NULL DEFAULT '{}', outcome TEXT NOT NULL DEFAULT 'pending')''',
            'CREATE INDEX IF NOT EXISTS exchange_context ON exchanges(session_id,context_epoch,id)',
            '''CREATE TABLE IF NOT EXISTS command_receipts (
                job_id TEXT PRIMARY KEY REFERENCES jobs(id), answer TEXT NOT NULL)''',
        ]
        with self.db:
            for statement in statements:
                self.db.execute(statement)
            columns = {r[1] for r in self.db.execute('PRAGMA table_info(jobs)')}
            if 'session_id' not in columns:
                self.db.execute('ALTER TABLE jobs ADD COLUMN session_id INTEGER REFERENCES sessions(id)')
                self.db.execute('ALTER TABLE jobs ADD COLUMN context_epoch INTEGER')
            legacy = self.db.execute('SELECT * FROM history ORDER BY id').fetchall()
            session = self.db.execute('INSERT INTO sessions(title,created) VALUES (?,?)',
                                      ('旧版导入' if legacy else '默认对话', time.time())).lastrowid
            for row in legacy:
                created = dt.datetime.fromisoformat(row['day']).replace(tzinfo=dt.timezone.utc).timestamp()
                self.db.execute('''INSERT INTO exchanges(legacy_id,session_id,question,answer,
                    created,completed,day,outcome,metadata) VALUES (?,?,?,?,?,?,?,?,?)''',
                    (row['id'], session, row['question'], row['answer'], created, created,
                     row['day'], 'success', '{"imported":true,"time_precision":"day"}'))
            # Legacy originals are kept untouched for rollback; they are no longer read or trimmed.
            self.db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', ('active_session', str(session)))
            self.db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', ('archive_version', '2'))

    def ensure_search_index(self):
        if self.meta('search_index') == 'trigram':
            return
        try:
            with self.db:
                self.db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS exchange_fts USING fts5(question,answer,content='exchanges',content_rowid='id',tokenize='trigram')")
                self.db.execute('''CREATE TRIGGER IF NOT EXISTS exchange_ai AFTER INSERT ON exchanges BEGIN
                    INSERT INTO exchange_fts(rowid,question,answer) VALUES(new.id,new.question,new.answer); END''')
                self.db.execute('''CREATE TRIGGER IF NOT EXISTS exchange_au AFTER UPDATE ON exchanges BEGIN
                    INSERT INTO exchange_fts(exchange_fts,rowid,question,answer) VALUES('delete',old.id,old.question,old.answer);
                    INSERT INTO exchange_fts(rowid,question,answer) VALUES(new.id,new.question,new.answer); END''')
                self.db.execute("INSERT INTO exchange_fts(exchange_fts) VALUES('rebuild')")
                self.db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', ('search_index', 'trigram'))
        except sqlite3.OperationalError as exc:
            if 'no such module' not in str(exc) and 'no such tokenizer' not in str(exc):
                raise
            # Older SQLite builds still support exact substring search, including Chinese.

    def active_session(self):
        return self.db.execute('SELECT * FROM sessions WHERE id=?', (int(self.meta('active_session')),)).fetchone()

    def current_folder_session(self):
        sub = self.meta("current_folder")
        return self.session(int(self.meta("session:"+sub))) if sub else {"id":None,"title":"请先在平板新建会话笔记"}

    def session(self, number):
        row = self.db.execute('SELECT * FROM sessions WHERE id=?', (number,)).fetchone()
        if row is None:
            raise ValueError('会话不存在')
        return row

    def sessions(self, page=1):
        return self.db.execute('''SELECT s.*,count(e.id) AS turns FROM sessions s
            LEFT JOIN exchanges e ON e.session_id=s.id GROUP BY s.id
            ORDER BY (s.id=?) DESC,s.id DESC LIMIT 10 OFFSET ?''', (self.current_folder_session()['id'],(page - 1) * 10)).fetchall()

    def delete_session(self, number):
        """Caller holds the worker cycle lock. Never delete cloud notes or refund uses."""
        with self.db as db:
            db.execute("BEGIN IMMEDIATE")
            self.session(number)
            folders = [r[0][8:] for r in db.execute(
                "SELECT key FROM meta WHERE key LIKE 'session:%' AND value=?", (str(number),))]
            for folder in folders:
                db.execute("INSERT OR REPLACE INTO meta VALUES (?, '1')", ("disabled:" + folder,))
                # Commands and pending items do not yet have an exchange/session ID.
                db.execute("UPDATE jobs SET session_id=? WHERE folder=? AND session_id IS NULL", (number,folder))
                for prefix in ("session:","label:","rename:"):
                    db.execute("DELETE FROM meta WHERE key=?", (prefix+folder,))
            for table in ("note_renames","pages","command_receipts","illustrations","page_jobs"):
                db.execute(f"DELETE FROM {table} WHERE job_id IN (SELECT id FROM jobs WHERE session_id=?)", (number,))
            if self.meta("search_index") == "trigram":
                db.execute("""INSERT INTO exchange_fts(exchange_fts,rowid,question,answer)
                              SELECT 'delete',id,question,answer FROM exchanges WHERE session_id=?""", (number,))
            db.execute("DELETE FROM history WHERE id IN (SELECT legacy_id FROM exchanges WHERE session_id=?)", (number,))
            db.execute("DELETE FROM exchanges WHERE session_id=?", (number,))
            db.execute("""UPDATE jobs SET session_id=NULL,context_epoch=NULL,question='',status='ignored',
                          error='session_deleted' WHERE session_id=?""", (number,))
            db.execute("DELETE FROM sessions WHERE id=?", (number,))
            order = [sub for sub in json.loads(self.meta("folder_order","[]")) if sub not in folders]
            db.execute("INSERT OR REPLACE INTO meta VALUES ('folder_order',?)", (json.dumps(order),))
            if self.meta("current_folder") in folders:
                db.execute("UPDATE meta SET value=? WHERE key='current_folder'", (order[0] if order else "",))
            if self.meta("active_session")==str(number):
                current = self.current_folder_session()["id"]
                fallback = db.execute("SELECT max(id) FROM sessions").fetchone()[0]
                db.execute("UPDATE meta SET value=? WHERE key='active_session'", (str(current or fallback or 0),))

    def session_action(self, action, value=None, job_id=None):
        """Receipt and mutation are atomic: a crash before reply upload cannot repeat it."""
        with self.db:
            if job_id:
                receipt = self.db.execute('SELECT answer FROM command_receipts WHERE job_id=?', (job_id,)).fetchone()
                if receipt:
                    return receipt[0]
            if action == 'new':
                title = (value or '新对话').strip()
                if not title or len(title) > 80:
                    return '会话名称需为 1～80 个字符。'
                number = self.db.execute('INSERT INTO sessions(title,created) VALUES (?,?)', (title, time.time())).lastrowid
                self.db.execute('UPDATE meta SET value=? WHERE key=?', (str(number), 'active_session'))
                answer = f'已创建并切换到会话 {number}：{title}。后续问题进入此会话。'
            elif action == 'switch':
                row = self.session(int(value))
                if self.db.execute("SELECT 1 FROM meta WHERE key LIKE 'session:%' AND value=?", (str(row['id']),)).fetchone():
                    raise ValueError("请回到该会话的笔记继续提问")
                self.db.execute('UPDATE meta SET value=? WHERE key=?', (str(row['id']), 'active_session'))
                answer = f"已切换到会话 {row['id']}：{row['title']}。"
            elif action == 'clear':
                row = self.session(int(value)) if value else self.active_session()
                self.db.execute('UPDATE sessions SET context_epoch=context_epoch+1 WHERE id=?', (row['id'],))
                answer = f"已清空会话 {row['id']} 的模型记忆，历史记录仍保留，可查询和导出。"
            else:
                raise ValueError('invalid_session_action')
            if job_id:
                self.db.execute('INSERT INTO command_receipts VALUES (?,?)', (job_id, answer))
            return answer

    def begin_exchange(self, job, day, model):
        with self.db:
            current = self.db.execute('SELECT * FROM jobs WHERE id=?', (job['id'],)).fetchone()
            if current['session_id'] is None:
                bound = self.meta("session:" + current["folder"])
                session = self.session(int(bound)) if bound else self.active_session()
                self.db.execute('UPDATE jobs SET session_id=?,context_epoch=? WHERE id=?',
                                (session['id'], session['context_epoch'], job['id']))
                current = self.db.execute('SELECT * FROM jobs WHERE id=?', (job['id'],)).fetchone()
            self.db.execute('''INSERT OR IGNORE INTO exchanges(job_id,session_id,context_epoch,
                question,created,day,model) VALUES (?,?,?,?,?,?,?)''',
                (job['id'], current['session_id'], current['context_epoch'], job['question'], job['created'], day, model))
            self.db.execute('UPDATE exchanges SET model=? WHERE job_id=? AND outcome=?', (model, job['id'], 'pending'))
        return current

    def exchange_images(self, job_id, urls):
        with self.db:
            self.db.execute('UPDATE exchanges SET images=? WHERE job_id=?',
                            (json.dumps(urls, ensure_ascii=False), job_id))

    def archive_answer(self, job, day, answer, success=True, metadata=None):
        # Called inside Store.ready's transaction, not in a separate transaction.
        row = self.db.execute('SELECT 1 FROM exchanges WHERE job_id=?', (job['id'],)).fetchone()
        if row is None:
            session = self.active_session()
            self.db.execute('''INSERT INTO exchanges(job_id,session_id,context_epoch,question,created,day)
                VALUES (?,?,?,?,?,?)''', (job['id'], session['id'], session['context_epoch'], job['question'], job['created'], day))
        self.db.execute('''UPDATE exchanges SET answer=?,completed=?,outcome=?,metadata=? WHERE job_id=?''',
                        (answer, time.time(), 'success' if success else 'failed',
                         json.dumps(metadata or {}, ensure_ascii=False), job['id']))

    def history(self, day, turns, chars, session_id=None, epoch=None, before_job=None):
        # day retained for compatibility. Context deliberately survives midnight.
        session = self.active_session() if session_id is None else self.session(session_id)
        epoch = session['context_epoch'] if epoch is None else epoch
        cutoff = self.db.execute('SELECT id FROM exchanges WHERE job_id=?', (before_job,)).fetchone() if before_job else None
        rows = self.db.execute('''SELECT question,answer,metadata FROM exchanges
            WHERE session_id=? AND context_epoch=? AND outcome='success' AND id<?
            ORDER BY id DESC LIMIT ?''', (session['id'], epoch, cutoff[0] if cutoff else 9223372036854775807, turns)).fetchall()
        chosen, size = [], 0
        for row in rows:
            transcribed = json.loads(row[2] or "{}").get("page_question","")
            row = (row[0]+("\n"+transcribed if transcribed and transcribed != row[0] else ""),row[1])
            cost = len(row[0]) + len(row[1])
            if size + cost > chars:
                break
            chosen.append(row)
            size += cost
        return [message for row in reversed(chosen) for message in
                ({'role': 'user', 'content': row[0]}, {'role': 'assistant', 'content': row[1]})]

    def clear_history(self):
        return self.session_action('clear')

    def search_history(self, query, page=1):
        query = query.strip()
        params = []
        if len(query) >= 3 and self.meta('search_index') == 'trigram':
            condition = 'e.id IN (SELECT rowid FROM exchange_fts WHERE exchange_fts MATCH ?)'
            params.append('"' + query.replace('"', '""') + '"')
        else:
            condition = "(instr(lower(e.question),lower(?))>0 OR instr(lower(coalesce(e.answer,'')),lower(?))>0)"
            params.extend([query, query])
        return self.db.execute(f'''SELECT e.id,e.session_id,e.day,e.question,e.answer,e.outcome,s.title
            FROM exchanges e JOIN sessions s ON s.id=e.session_id WHERE {condition}
            ORDER BY e.id DESC LIMIT 10 OFFSET ?''', (*params, (page - 1) * 10)).fetchall()

    def get_exchange(self, number):
        row = self.db.execute('''SELECT e.*,j.note_id,j.folder,j.status AS delivery_status
            FROM exchanges e LEFT JOIN jobs j ON j.id=e.job_id WHERE e.id=?''', (number,)).fetchone()
        if row is None:
            raise ValueError('历史记录不存在')
        return row

    def export_session(self, number, data_dir, export_id=None):
        self.session(number)
        export_id = export_id or str(time.time_ns())
        if not export_id.isalnum():
            raise ValueError('invalid_export_id')
        root = Path(data_dir) / 'exports'
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        target = root / f'session-{int(number)}-{export_id}'
        if target.exists():
            return target
        # A separate read transaction streams one coherent snapshot even during live polling.
        with tempfile.TemporaryDirectory(prefix='.export-', dir=root) as temp:
            stage = Path(temp) / 'files'
            stage.mkdir(mode=0o700)
            with contextlib.closing(sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True)) as db:
                db.row_factory = sqlite3.Row
                db.execute('BEGIN')
                session = dict(db.execute('SELECT * FROM sessions WHERE id=?', (number,)).fetchone())
                with (stage / 'conversation.json').open('w', encoding='utf-8') as js, (stage / 'conversation.md').open('w', encoding='utf-8') as md:
                    os.chmod(js.name, 0o600)
                    os.chmod(md.name, 0o600)
                    js.write('{"schema_version":2,"session":' + json.dumps(session, ensure_ascii=False) + ',"exchanges":[')
                    md.write(f"# 会话 {number}：{session['title']}\n\n图片仅记录原链接，未归档原图；旧版导入记录只有日期精度。\n")
                    first = True
                    rows = db.execute('''SELECT e.*,j.note_id,j.folder,j.status AS delivery_status
                        FROM exchanges e LEFT JOIN jobs j ON j.id=e.job_id WHERE e.session_id=? ORDER BY e.id''', (number,))
                    for row in rows:
                        item = dict(row)
                        for key in ('images', 'metadata'):
                            item[key] = json.loads(item[key])
                        if not first:
                            js.write(',')
                        json.dump(item, js, ensure_ascii=False)
                        first = False
                        md.write(f"\n## 记录 {row['id']} · {row['day']} · {row['outcome']}\n\n### 提问\n\n{row['question']}\n\n### 回答\n\n{row['answer'] or '（尚未生成）'}\n")
                        if item['images']:
                            md.write('\n图片原链接（可能过期）：\n' + '\n'.join(item['images']) + '\n')
                    js.write(']}\n')
                    for stream in (js, md):
                        stream.flush()
                        os.fsync(stream.fileno())
            os.replace(stage, target)
        return target

    def daily_backup(self, data_dir, day):
        date = dt.date.fromisoformat(day)
        root = Path(data_dir) / 'backups'
        daily = root / f'daily-{date.isoformat()}.sqlite3'
        if not daily.exists():
            backup_database(self.db, daily)
        year, week, _ = date.isocalendar()
        weekly = root / f'weekly-{year}-{week:02d}.sqlite3'
        if not weekly.exists():
            backup_database(self.db, weekly)
        for pattern, retain in [('daily-????-??-??.sqlite3', 7), ('weekly-????-??.sqlite3', 4)]:
            for old in sorted(root.glob(pattern), reverse=True)[retain:]:
                old.unlink()
        return daily
