"""History upgrade acceptance: retention, isolation, crash recovery and restore."""
import datetime as dt
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_vps import Base, ROOT, note
from vps.archive import backup_database
from vps.provider import ProviderError
from vps.state import Store, job_key


class ArchiveTests(Base):
    def add(self, number, question=None, answer=None, day='2026-11-15'):
        item = note(number, question)
        self.store.discover('inbox', [item], False)
        job = self.store.db.execute('SELECT * FROM jobs WHERE id=?', (job_key('inbox', item),)).fetchone()
        self.store.begin_exchange(job, day, 'offline-model')
        self.store.ready(job, [['page']], day, answer or f'回答{number}')
        self.store.sent(job['id'], 1)
        return job

    def test_full_retention_bounded_context_and_restart(self):
        for n in range(45):
            self.add(n, day='2026-11-14' if n < 30 else '2026-11-15')
        self.restart()
        self.assertEqual(self.store.db.execute('SELECT count(*) FROM exchanges').fetchone()[0], 45)
        history = self.store.history('2026-11-16', 8, 12000)
        self.assertEqual(len(history), 16)
        self.assertEqual(history[0]['content'], '问题37')
        self.assertEqual(self.store.history('2026-11-16', 0, 12000), [])
        self.assertEqual(self.store.history('2026-11-16', 8, 2), [])

    def test_clear_is_context_boundary_not_deletion(self):
        self.add(1, '长期保留的问题', '长期保留的回答')
        self.store.clear_history()
        self.assertEqual(self.store.history('2026-11-15', 8, 12000), [])
        self.assertEqual(len(self.store.search_history('长期保留')), 1)
        self.add(2)
        history = self.store.history('2026-11-15', 8, 12000)
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0]['content'], '问题2')

    def test_sessions_isolated_and_switch_survives_restart(self):
        self.add(1, '数学', '数学答案')
        original = self.store.active_session()['id']
        self.store.session_action('new', '英语')
        self.add(2, '英语', '英语答案')
        self.assertNotIn('数学', str(self.store.history('', 8, 12000)))
        self.store.session_action('switch', original)
        self.restart()
        self.assertEqual(self.store.active_session()['id'], original)
        self.assertNotIn('英语', str(self.store.history('', 8, 12000)))

    def test_retry_remains_in_original_session_after_switch(self):
        self.channel.notes = [note(1, '延迟回答')]
        self.provider.answer.side_effect = ProviderError('network_error')
        self.worker().cycle()
        original = self.store.active_session()['id']
        folders = {"root":[dict(fileId=i,type=0,fileName=i) for i in ("inbox","other")],
                   "other":[],"inbox":self.channel.notes}
        self.channel.children=folders.__getitem__
        self.provider.answer.side_effect = None
        with self.store.db:
            self.store.db.execute('UPDATE jobs SET next_try=0')
        self.worker().cycle()
        row = self.store.db.execute('SELECT * FROM exchanges').fetchone()
        self.assertEqual(row['session_id'], original)
        self.assertEqual(self.store.history('', 8, 12000), [])

    def test_old_pending_reply_does_not_undo_clear(self):
        self.channel.notes = [note(1)]
        self.provider.answer.side_effect = ProviderError('network_error')
        self.worker().cycle()
        self.store.clear_history()
        self.provider.answer.side_effect = None
        with self.store.db:
            self.store.db.execute('UPDATE jobs SET next_try=0')
        self.worker().cycle()
        self.assertEqual(self.store.history('', 8, 12000), [])
        self.assertEqual(len(self.store.search_history('问题1')), 1)

    def test_receipt_survives_crash_before_outbox_commit(self):
        self.worker().cycle()
        item = note(1, '/清空记忆')
        self.store.discover('inbox', [item], False)
        key = job_key('inbox', item)
        answer = self.worker().command(item['fileName'], key)
        self.restart()
        self.channel.notes = [item]
        self.worker().cycle()
        self.assertEqual(len(self.store.sessions()), 2)
        self.assertEqual(self.store.active_session()['context_epoch'],1)
        self.assertIn(answer, self.channel.uploads[0][1])
        self.provider.answer.assert_not_called()

    def test_clear_receipt_does_not_clear_later_context_again(self):
        item = note('clear', '/清空记忆')
        self.store.discover('inbox', [item], False)
        key = job_key('inbox', item)
        self.worker().command('/清空记忆', key)
        self.add(5)
        self.restart()
        self.worker().command('/清空记忆', key)
        self.assertEqual(len(self.store.history('', 8, 12000)), 2)

    def test_answer_and_outbox_rollback_together(self):
        self.store.discover('inbox', [note(1)], False)
        job = self.store.pending('inbox', 1)[0]
        self.store.begin_exchange(job, '2026-11-15', 'offline')
        with self.assertRaises(TypeError):
            self.store.ready(job, [['page']], '2026-11-15', '完整回答', metadata={'invalid': object()})
        self.assertEqual(self.store.counts(), {'pending': 1})
        self.assertEqual(len(self.store.outbox('inbox')), 0)
        self.assertIsNone(self.store.db.execute('SELECT answer FROM exchanges').fetchone()[0])
        self.store.ready(job, [['page']], '2026-11-15', '完整回答')
        self.store.ready(job, [['page']], '2026-11-15', '不应替换')
        self.assertEqual(self.store.db.execute('SELECT answer FROM exchanges').fetchone()[0], '完整回答')
        self.assertEqual(len(self.store.outbox('inbox')), 1)

    def test_failed_answer_preserved_but_excluded_from_context(self):
        self.channel.notes = [note(1)]
        self.provider.answer.side_effect = ProviderError('http_402', True)
        self.worker().cycle()
        row = self.store.get_exchange(1)
        self.assertEqual(row['outcome'], 'failed')
        self.assertEqual(row['delivery_status'], 'done')
        self.assertIn('http_402', row['answer'])
        self.assertEqual(self.store.history('', 8, 12000), [])

    def test_search_chinese_short_literals_and_pagination(self):
        self.add(1, '二次函数的性质', '斜率、图像与零点，100%正确？')
        self.assertEqual(self.store.meta('search_index'), 'trigram')
        for query in ('二次函数', '函数', '100%', '图'):
            self.assertEqual(len(self.store.search_history(query)), 1)
        for query in ('" OR *', "' OR 1=1 --", '%_', '不存在'):
            self.assertEqual(self.store.search_history(query), [])
        for n in range(2, 15):
            self.add(n, '同一关键词')
        self.assertEqual(len(self.store.search_history('同一关键词')), 10)
        self.assertEqual(len(self.store.search_history('同一关键词', 2)), 3)

    def test_no_fts_fallback_still_searches_chinese(self):
        self.add(1, '中文搜索测试')
        self.store.set_meta('search_index', 'fallback')
        self.assertEqual(len(self.store.search_history('搜索测试')), 1)

    def test_export_is_complete_private_and_idempotent(self):
        job = self.add(1, '中文问题', '原始文本\n第二行')
        self.store.exchange_images(job['id'], ['https://example.invalid/original.png'])
        target = self.store.export_session(1, self.data, 'stablejob')
        data = json.loads((target / 'conversation.json').read_text())
        row = data['exchanges'][0]
        self.assertEqual(row['question'], '中文问题')
        self.assertEqual(row['answer'], '原始文本\n第二行')
        self.assertEqual(row['delivery_status'], 'done')
        self.assertEqual(row['note_id'], 'n1')
        self.assertEqual(len(row['images']), 1)
        self.assertIn('第二行', (target / 'conversation.md').read_text())
        self.add(2)
        self.assertEqual(self.store.export_session(1, self.data, 'stablejob'), target)
        self.assertEqual(len(json.loads((target / 'conversation.json').read_text())['exchanges']), 1)
        if sys.platform.startswith('linux'):
            self.assertEqual((target / 'conversation.json').stat().st_mode & 0o777, 0o600)
        with self.assertRaises(ValueError):
            self.store.export_session(1, self.data, '../escape')

    def test_archive_commands_never_call_model(self):
        self.add(1, '可查询的问题', '可查询的回答')
        worker = self.worker()
        self.assertIn('会话列表', worker.command('/会话列表'))
        self.assertIn('可查询', worker.command('/历史 可查询'))
        self.assertIn('可查询的回答', worker.command('/查看历史 1'))
        self.assertIn('已导出', worker.command('/导出会话 1'))
        self.assertIn('没有匹配', worker.command('/历史翻页 20 可查询'))
        self.assertIn('正整数', worker.command('/切换会话 -1'))
        self.assertIn('不存在', worker.command('/切换会话 999'))
        self.provider.answer.assert_not_called()

    def test_backup_retention_and_actual_restore(self):
        self.add(1, '备份问题', '备份答案')
        for offset in range(40):
            date = dt.date(2026, 10, 1) + dt.timedelta(days=offset)
            latest = self.store.daily_backup(self.data, date.isoformat())
        self.assertEqual(len(list((self.data / 'backups').glob('daily-*'))), 7)
        self.assertEqual(len(list((self.data / 'backups').glob('weekly-*'))), 4)
        restored = self.data / 'restored.sqlite3'
        shutil.copyfile(latest, restored)
        check = Store(restored)
        try:
            self.assertEqual(check.db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            self.assertEqual(check.get_exchange(1)['answer'], '备份答案')
            self.assertEqual(check.get_exchange(1)['delivery_status'], 'done')
            self.assertEqual(len(check.search_history('备份问题')), 1)
            self.assertEqual(check.discover('inbox', [note(1, '备份问题')], False)[0], 0)
        finally:
            check.close()

    def test_failed_backup_preserves_previous_file(self):
        target = backup_database(self.store.db, self.data / 'backup.sqlite3')
        original = target.read_bytes()
        with patch('vps.archive.os.replace', side_effect=OSError('disk error')):
            with self.assertRaises(OSError):
                backup_database(self.store.db, target)
        self.assertEqual(target.read_bytes(), original)
        self.assertEqual(list(self.data.glob('.backup-*')), [])

    def test_cli_export_and_backup_while_worker_store_is_open_without_credentials(self):
        self.add(1)
        (self.data / 'zy_credentials.json').unlink()
        (self.data / 'deepseek_key.txt').unlink()
        command = [sys.executable, str(ROOT / 'app/ai_worker.py'), '--data-dir', str(self.data)]
        for mode in (['--list-sessions'], ['--search-history', '问题'], ['--show-history', '1'],
                     ['--export-session', '1'], ['--backup']):
            result = subprocess.run(command + mode, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue(json.loads(result.stdout))


class MigrationTests(unittest.TestCase):
    def test_legacy_migration_preserves_records_once_and_backup_can_be_opened(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'worker.sqlite3'
            with sqlite3.connect(path) as db:
                db.execute('CREATE TABLE history(id INTEGER PRIMARY KEY,day TEXT,question TEXT,answer TEXT)')
                db.executemany('INSERT INTO history VALUES (?,?,?,?)', [
                    (1, '2026-11-14', '旧问题甲', '旧回答甲'), (2, '2026-11-15', '旧问题乙', '旧回答乙')])
            db.close()
            for _ in range(2):
                store = Store(path)
                try:
                    self.assertEqual(store.active_session()['title'], '旧版导入')
                    self.assertEqual(len(store.search_history('旧问题')), 2)
                    self.assertEqual(len(store.history('2026-11-16', 8, 12000)), 4)
                    self.assertEqual(store.get_exchange(1)['legacy_id'], 1)
                    self.assertEqual(json.loads(store.get_exchange(1)['metadata'])['time_precision'], 'day')
                finally:
                    store.close()
            with sqlite3.connect(Path(directory) / 'backups/pre-history-v2.sqlite3') as backup:
                self.assertEqual(backup.execute('SELECT count(*) FROM history').fetchone()[0], 2)
                self.assertIsNone(backup.execute("SELECT name FROM sqlite_master WHERE name='exchanges'").fetchone())
            backup.close()


if __name__ == '__main__':
    unittest.main()
