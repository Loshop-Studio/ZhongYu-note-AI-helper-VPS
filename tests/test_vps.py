"""Offline behavioral tests. Never use real accounts or API keys."""
import hashlib
import contextlib
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
import urllib.error

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from vps.settings import DEFAULTS, ConfigError, atomic_json, load_config, validate
from vps.state import Store, instance_lock, AlreadyRunning, job_key
from vps.provider import DeepSeek, DailyLimit, ProviderError
from vps.channel import Channel, PageSnapshot, is_question
from vps.render import Renderer, LINES_PER_PAGE, RIGHT, LEFT
from vps.worker import Worker
import zy_upload


def note(number, title=None, version="1"):
    return {"fileId": f"n{number}", "fileName": title or f"问题{number}", "type": 12, "updateTime": version}


class FakeChannel:
    def __init__(self):
        self.notes, self.uploads, self.image_calls = [], [], []
        self.delivered = set()
        self.fail_upload = False
        self.commit_then_timeout = False
        self.urls = []

    def resolve(self, config):
        return "root"

    def page_snapshot(self,note_id,limit):
        return PageSnapshot(self.images(note_id,limit), "stamp")

    def children(self, folder):
        if folder=="root":
            return [dict(fileId="inbox",fileName="学习",type=0)]
        assert folder == "inbox"
        return list(self.notes)

    def images(self, note_id, limit):
        self.image_calls.append(note_id)
        return self.urls[:limit]

    def upload(self, paths, name, folder, created, *, delivery_key):
        assert all(Path(p).exists() for p in paths)
        if self.fail_upload:
            raise TimeoutError("fake timeout")
        if delivery_key in self.delivered:
            return {"fileName": name}
        self.delivered.add(delivery_key)
        self.uploads.append((name, "\n".join(Path(p).read_text() for p in paths)))
        self.notes.append(note("reply" + str(len(self.uploads)), name))
        if self.commit_then_timeout:
            raise TimeoutError("response lost after server commit")
        return {"fileName": name}


class FakeRenderer:
    def __init__(self, config):
        pass

    def paginate(self, text):
        return [[part] for part in text.split("<PAGE>")]

    def render(self, lines, path, page=1, total=1):
        Path(path).write_text(json.dumps({"lines": lines, "page": page, "total": total}, ensure_ascii=False))


class Base(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name)
        self.store = Store(self.data / "worker.sqlite3")
        self.addCleanup(lambda: self.store.close())
        license_patch = patch("vps.edition.developer", return_value=True)
        license_patch.start()
        self.addCleanup(license_patch.stop)
        self.config = dict(DEFAULTS, notebook_mode=False, daily_use_limit=6, ignore_existing_on_first_run=False)
        atomic_json(self.data / "ai_config.json", self.config)
        atomic_json(self.data / "zy_credentials.json", {
            "userName": "offline-test", "password": "not-a-real-password", "apiBase": "https://notes.example.invalid"})
        (self.data / "deepseek_key.txt").write_text("offline-test-key-not-a-real-secret")
        self.channel = FakeChannel()
        self.provider = Mock()
        self.provider.answer.return_value = "这是回答"
        self.provider.balance.return_value = "余额测试"
        self.network = patch("socket.socket.connect", side_effect=AssertionError("Network forbidden in offline tests"))
        self.network.start()
        self.addCleanup(self.network.stop)

    def worker(self):
        return Worker(self.data, self.store, threading.Event(),
                      channel_factory=lambda *_: self.channel,
                      provider_factory=lambda *_: self.provider, renderer_factory=FakeRenderer)

    def restart(self):
        self.store.close()
        self.store = Store(self.data / "worker.sqlite3")


class FolderBindingTests(Base):
    def setUp(self):
        super().setUp()
        self.config.update(control_dir="old", control_subdir="AI学习助手", work_dir="0")
        atomic_json(self.data / "ai_config.json", self.config)
        self.request = self.data / "folder-name.json"
        self.rename = dict(folder="old", parent="0", name="AI助手")
        self.new = dict(fileId="new", parentId="0", type=0, fileName="AI助手", shared=False)
        self.old = dict(self.new, fileId="old", fileName="AI学习助手")
        self.roots = [self.new]
        self.channel = Channel.__new__(Channel)
        self.channel.cli = Mock()
        self.channel.children = Mock(side_effect=lambda parent: self.roots if parent == "0" else [])
        self.channel.rename_folder = Mock(side_effect=AssertionError("unexpected cloud rename"))
        create = patch("zy_upload.create_folder", side_effect=AssertionError("unexpected creation"))
        self.create = create.start()
        self.addCleanup(create.stop)

    def test_recreated_with_requested_name_rebinds_and_keeps_polling(self):
        atomic_json(self.request, self.rename)
        with self.assertLogs("zhongyu.ai", level="WARNING") as events:
            self.assertTrue(self.worker().cycle())
        self.assertIn("folder_rename_skipped", " ".join(events.output))
        self.assertFalse(self.request.exists())
        saved = load_config(self.data)
        self.assertEqual((saved["control_dir"], saved["control_subdir"]), ("new", "AI助手"))
        self.assertTrue(self.worker().cycle())
        self.assertTrue(self.store.meta("last_poll"))
        self.assertEqual([args[0] for args, _ in self.channel.children.call_args_list if args[0] != "0"],
                         ["new", "new"])

    def test_recreated_with_original_name_does_not_inherit_rename(self):
        self.roots.append(dict(self.old, fileId="replacement"))
        atomic_json(self.request, self.rename)
        self.assertTrue(self.worker().cycle())
        self.assertFalse(self.request.exists())
        self.assertEqual(load_config(self.data)["control_dir"], "replacement")
        self.channel.rename_folder.assert_not_called()

    def test_after_rebinding_only_new_questions_get_a_reply_in_their_session(self):
        self.config["ignore_existing_on_first_run"] = True
        atomic_json(self.data / "ai_config.json", self.config)
        atomic_json(self.request, self.rename)
        contents = {"0": self.roots, "new": [dict(fileId="inbox", type=0, fileName="学习")],
                    "inbox": [note(1)]}
        self.channel.children.side_effect = contents.__getitem__
        self.channel.page_snapshot = Mock(return_value=PageSnapshot([], "stamp"))
        self.channel.upload = Mock(return_value={"fileName": "AI回复-问题2"})
        self.assertTrue(self.worker().cycle())
        self.provider.answer.assert_not_called()
        contents["inbox"].append(note(2))
        self.assertTrue(self.worker().cycle())
        self.assertTrue(self.worker().cycle())
        self.provider.answer.assert_called_once()
        self.channel.upload.assert_called_once()
        self.assertEqual(self.channel.upload.call_args[0][1:3], ("AI回复-问题2", "inbox"))
        self.assertEqual(self.store.counts(), {"done": 1, "ignored": 1})

    def test_disappears_between_rename_checks(self):
        self.roots = [self.old]
        atomic_json(self.request, self.rename)

        def disappeared(*args):
            self.roots = [self.new]
            return None

        self.channel.rename_folder.side_effect = disappeared
        self.assertTrue(self.worker().cycle())
        self.assertFalse(self.request.exists())
        self.assertEqual(load_config(self.data)["control_dir"], "new")

    def test_no_replacement_respects_creation_setting_and_never_scans_root(self):
        self.roots = []
        atomic_json(self.request, self.rename)
        atomic_json(self.data / "ai_config.json", dict(self.config, create_folder=False))
        with self.assertRaisesRegex(ValueError, "不存在"):
            self.worker().cycle()
        self.assertFalse(self.request.exists())
        self.create.assert_not_called()
        self.assertIsNone(self.store.meta("last_poll"))
        self.create.side_effect = None
        self.create.return_value = "created"
        self.assertEqual(self.channel.resolve(self.config), "created")
        self.create.assert_called_once_with(self.channel.cli, "AI学习助手", "0")

    def test_valid_id_wins_over_name_and_duplicate_names_fail_closed(self):
        self.roots = [dict(self.old, fileName="手动改名"), dict(self.old, fileId="a"),
                      dict(self.old, fileId="b")]
        self.assertEqual(self.channel.resolve(self.config), "old")
        self.roots.pop(0)
        with self.assertRaisesRegex(ValueError, "重名"):
            self.channel.resolve(self.config)

    def test_inactive_folder_ids_and_names_are_ignored(self):
        for flag in [dict(isDeleted=True), dict(wasDeleted=True), dict(isRecycleBin=True),
                     dict(shared=True), dict(type=12), dict(parentId="elsewhere")]:
            with self.subTest(flag=flag):
                self.roots = [dict(self.old, **flag), dict(self.old, fileId="live")]
                self.assertEqual(self.channel.resolve(self.config), "live")

    def test_wrong_parent_request_never_selects_a_different_folder(self):
        atomic_json(self.request, dict(self.rename, parent="other"))
        self.roots.append(self.old)
        self.assertTrue(self.worker().cycle())
        self.assertFalse(self.request.exists())
        self.assertEqual(load_config(self.data)["control_dir"], "old")
        self.channel.rename_folder.assert_not_called()

    def test_rename_network_error_preserves_request(self):
        self.roots = [self.old]
        atomic_json(self.request, self.rename)
        self.channel.rename_folder.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            self.worker().cycle()
        self.assertEqual(json.loads(self.request.read_text("utf8")), self.rename)

    def test_valid_rename_does_not_remove_a_newer_request(self):
        self.roots = [self.old]
        atomic_json(self.request, self.rename)
        newer = dict(self.rename, name="下次改名")

        def renamed(parent, folder, old, title):
            atomic_json(self.request, newer)
            self.old["fileName"] = title
            return title

        self.channel.rename_folder.side_effect = renamed
        self.assertTrue(self.worker().cycle())
        self.assertEqual(load_config(self.data)["control_subdir"], "AI助手")
        self.assertEqual(json.loads(self.request.read_text("utf8")), newer)


class WorkerTests(Base):
    def test_text_answer_and_no_self_reply(self):
        self.channel.notes = [note(1)]
        worker = self.worker()
        self.assertTrue(worker.cycle())
        self.assertTrue(worker.cycle())
        self.assertEqual(self.provider.answer.call_count, 1)
        self.assertEqual(len(self.channel.uploads), 1)
        self.assertEqual(self.store.counts(), {"done": 1})

    def test_matching_question_titles_are_delivered_separately(self):
        self.channel.notes = [note(1, "二次函数"), note(2, "二次函数")]
        self.assertTrue(self.worker().cycle())
        self.assertEqual([name for name, _ in self.channel.uploads], ["AI回复-二次函数"] * 2)

    def test_six_daily_uses_including_commands_survive_restart(self):
        self.channel.notes = [note(i, "/状态" if i % 2 else "问题" + str(i)) for i in range(1, 12)]
        worker = self.worker()
        for _ in range(4):
            worker.cycle()
        self.assertEqual(len(self.channel.uploads), 6)
        self.assertEqual(self.store.counts(), {"done": 6, "ignored": 5})
        self.assertEqual(self.provider.answer.call_count, 3)
        self.restart()
        self.channel.notes.append(note(12, "/新对话 超额"))
        self.worker().cycle()
        self.assertEqual(len(self.channel.uploads), 6)
        self.assertEqual(self.store.counts(), {"done": 6, "ignored": 6})
        # Fresh notes on the next day work. Yesterday's excess never receives a late response.
        worker = self.worker()
        worker.day = lambda: "2099-01-01"
        self.channel.notes.append(note(13))
        worker.cycle()
        self.assertEqual(len(self.channel.uploads), 7)
        self.assertEqual(self.store.db.execute(
            "SELECT count(*) FROM daily_uses WHERE day='2099-01-01'").fetchone()[0], 1)

    def test_retries_and_multipage_reply_use_one_allowance(self):
        self.channel.notes = [note(1)]
        self.provider.answer.return_value = "一页<PAGE>二页"
        self.channel.commit_then_timeout = True
        worker = self.worker()
        self.assertFalse(worker.cycle())
        self.restart()
        self.channel.commit_then_timeout = False
        self.worker().cycle()
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM daily_uses").fetchone()[0], 1)
        self.assertEqual(len(self.channel.uploads), 1)

    def test_ready_reply_also_respects_daily_limit(self):
        self.channel.notes = [note(1)]
        self.channel.fail_upload = True
        worker = self.worker()
        self.assertFalse(worker.cycle())
        next_day = "2099-01-02"
        for i in range(6):
            self.assertTrue(self.store.reserve_use(next_day, "used" + str(i), 6))
        worker.day = lambda: next_day
        self.channel.fail_upload = False
        worker.cycle()
        self.assertEqual(self.channel.uploads, [])
        self.assertEqual(self.store.counts(), {"ignored": 1})

    def test_first_run_ignores_existing_then_accepts_new(self):
        atomic_json(self.data / "ai_config.json", dict(self.config, ignore_existing_on_first_run=True))
        self.channel.notes = [note(1)]
        worker = self.worker()
        worker.cycle()
        self.provider.answer.assert_not_called()
        self.channel.notes.append(note(2))
        worker.cycle()
        self.assertEqual(self.store.counts(), {"done": 1, "ignored": 1})

    def test_upload_failure_restarts_without_regenerating(self):
        self.channel.notes = [note(1)]
        self.channel.fail_upload = True
        self.assertFalse(self.worker().cycle())
        self.assertEqual(self.store.counts(), {"ready": 1})
        self.assertEqual(list((self.data / "tmp").iterdir()), [])
        self.restart()
        self.channel.fail_upload = False
        self.assertTrue(self.worker().cycle())
        self.assertEqual(self.provider.answer.call_count, 1)
        self.assertEqual(self.store.counts(), {"done": 1})

    def test_ambiguous_upload_reconciles_remote_name(self):
        self.channel.notes = [note(1)]
        self.channel.commit_then_timeout = True
        self.assertFalse(self.worker().cycle())
        self.restart()
        self.channel.commit_then_timeout = False
        self.assertTrue(self.worker().cycle())
        self.assertEqual(len(self.channel.uploads), 1)
        self.assertEqual(self.provider.answer.call_count, 1)

    def test_long_answer_in_one_book_survives_lost_response(self):
        self.channel.notes = [note(1)]
        self.provider.answer.return_value = "<PAGE>".join(f"页面{i}" for i in range(12))
        self.channel.commit_then_timeout = True
        self.assertFalse(self.worker().cycle())
        self.restart()
        self.channel.commit_then_timeout = False
        self.assertTrue(self.worker().cycle())
        self.assertEqual(len(self.channel.uploads), 1)
        name, content = self.channel.uploads[0]
        self.assertEqual(name, "AI回复-问题1")
        self.assertEqual([json.loads(line)["page"] for line in content.splitlines()], list(range(1, 13)))
        self.assertEqual(self.provider.answer.call_count, 1)
        self.assertEqual(self.store.counts(), {"done": 1})

    def test_images_pass_to_ai(self):
        self.channel.notes = [note(1)]
        self.channel.urls = ["https://images.example.invalid/math.png"]
        self.worker().cycle()
        self.assertEqual(self.provider.answer.call_args.args[1], self.channel.urls)

    def test_search_is_explicit_and_disable_is_local(self):
        self.channel.notes = [note(1, "/搜索 天气")]
        self.worker().cycle()
        self.assertTrue(self.provider.answer.call_args.kwargs["search"])
        self.assertEqual(self.provider.answer.call_args.args[0], "天气")
        self.channel.notes.append(note(2, "/关闭搜索", "2"))
        self.channel.notes.append(note(3, "/搜索 明天", "3"))
        self.worker().cycle()
        self.assertEqual(self.provider.answer.call_count, 1)

    def test_desktop_commands_never_reach_provider(self):
        self.channel.notes = [note(i, text) for i, text in enumerate(
            ["/截图", "/重启", "/点按钮", "／关闭workbuddy", "/执行 rm -rf /"], 1)]
        self.worker().cycle()
        self.provider.answer.assert_not_called()
        self.assertEqual(self.channel.image_calls, [])

    def test_frequency_changes_persist_and_reload(self):
        self.channel.notes = [note(1, "/频率 3")]
        worker = self.worker()
        worker.cycle()
        self.assertEqual(worker.config["poll_interval_seconds"], 180)
        self.assertEqual(load_config(self.data)["poll_interval_seconds"], 180)
        self.assertEqual(self.worker().config["poll_interval_seconds"], 180)

    def test_output_limit_still_applies_to_max_thinking(self):
        self.channel.notes = [note(1, "/思考 最高"), note(2, "/上限 999999", "2")]
        self.worker().cycle()
        self.assertEqual(load_config(self.data)["thinking"], "max")
        self.assertEqual(load_config(self.data)["max_tokens"], 4000)

    def test_transient_failure_backoff_and_bounded_retries(self):
        self.channel.notes = [note(1)]
        self.provider.answer.side_effect = ProviderError("network_error")
        worker = self.worker()
        for _ in range(3):
            worker.cycle()
            with self.store.db:
                self.store.db.execute("UPDATE jobs SET next_try=0")
        worker.cycle()
        self.assertEqual(self.provider.answer.call_count, 3)
        self.assertEqual(self.store.counts(), {"done": 1})

    def test_crashed_attempts_do_not_retry_forever(self):
        self.channel.notes = [note(1)]
        self.store.discover("inbox", self.channel.notes, False)
        key = job_key("inbox", self.channel.notes[0])
        for _ in range(3):
            self.store.start_attempt(key)
        self.restart()
        self.worker().cycle()
        self.provider.answer.assert_not_called()
        self.assertEqual(self.store.counts(), {"done": 1})

    def test_daily_limit_defers_without_spending_retry_attempt(self):
        self.channel.notes = [note(1)]
        self.provider.answer.side_effect = DailyLimit()
        worker = self.worker()
        worker.cycle()
        worker.cycle()
        self.assertEqual(self.provider.answer.call_count, 1)
        row = self.store.db.execute("SELECT attempts,error FROM jobs").fetchone()
        self.assertEqual(tuple(row), (0, "daily_limit"))

    def test_changed_title_is_a_new_request(self):
        self.channel.notes = [note(1)]
        self.worker().cycle()
        self.channel.notes[0]["fileName"] = "改过的问题"
        self.worker().cycle()
        self.assertEqual(self.provider.answer.call_count, 2)

    def test_missing_folder_never_falls_back_to_root(self):
        self.channel.resolve = Mock(side_effect=ValueError("folder missing"))
        self.channel.children = Mock()
        with self.assertRaises(ValueError):
            self.worker().cycle()
        self.channel.children.assert_not_called()
        self.provider.answer.assert_not_called()

    def test_history_clear_command(self):
        self.channel.notes = [note(1)]
        worker = self.worker()
        worker.cycle()
        self.assertTrue(self.store.history(worker.day(), 8, 12000))
        self.channel.notes.append(note(2, "/清空记忆", "2"))
        worker.cycle()
        self.assertEqual(self.store.history(worker.day(), 8, 12000), [])


class StateTests(Base):
    def test_more_than_300_records_survive_restart(self):
        notes = [note(i) for i in range(1001)]
        self.store.discover("inbox", notes, True)
        self.restart()
        count, _ = self.store.discover("inbox", notes, True)
        self.assertEqual(count, 0)
        self.assertEqual(self.store.counts(), {"ignored": 1001})
        self.assertEqual(self.store.pending("inbox", 20), [])

    def test_budget_is_atomic_and_survives_restart(self):
        self.assertTrue(self.store.reserve_request("2026-11-15", 2))
        self.assertTrue(self.store.reserve_request("2026-11-15", 2))
        self.restart()
        self.assertFalse(self.store.reserve_request("2026-11-15", 2))
        self.assertTrue(self.store.reserve_request("2026-11-16", 2))

    def test_history_survives_midnight(self):
        self.store.discover("inbox", [note(1)], False)
        job = self.store.pending("inbox", 1)[0]
        self.store.ready(job, [["hello"]], "2026-11-14", "昨天的回答")
        self.assertEqual(len(self.store.history("2026-11-14", 8, 12000)), 2)
        self.assertEqual(len(self.store.history("2026-11-15", 8, 12000)), 2)
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM exchanges").fetchone()[0], 1)

    def test_account_cannot_accidentally_reuse_another_accounts_state(self):
        self.store.bind_account({"apiBase": "https://a.invalid", "userName": "a"})
        with self.assertRaises(ValueError):
            self.store.bind_account({"apiBase": "https://a.invalid", "userName": "b"})

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux file lock")
    def test_lock_excludes_second_process_and_releases(self):
        code = "import sys; from vps.state import instance_lock; from pathlib import Path\nwith instance_lock(Path(sys.argv[1])): print('locked')"
        env = dict(os.environ, PYTHONPATH=str(ROOT / "app"))
        with instance_lock(self.data):
            result = subprocess.run([sys.executable, "-c", code, str(self.data)], env=env, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("AlreadyRunning", result.stderr)
        result = subprocess.run([sys.executable, "-c", code, str(self.data)], env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


class ProviderTests(unittest.TestCase):
    def provider(self, responses):
        provider = DeepSeek("offline-key", dict(DEFAULTS), lambda: True)
        provider.request = Mock(side_effect=responses)
        return provider

    def test_vision_payload_and_no_desktop_tools(self):
        provider = self.provider([{"choices": [{"message": {"content": "答案"}}]}])
        provider.answer("题目", ["https://images.invalid/q.png"], [])
        body = provider.request.call_args.args[1]
        self.assertEqual(body["messages"][-1]["content"][1]["type"], "image_url")
        self.assertNotIn("tools", body)
        self.assertEqual(body["thinking"], {"type": "disabled"})

    def test_search_uses_evidence_and_sources(self):
        provider = self.provider([{"results": [{"title": "来源", "url": "https://example.invalid", "summary": "资料"}]},
                                  {"choices": [{"message": {"content": "检索答案"}}], "usage": {"total_tokens": 99}}])
        answer = provider.answer("问题", [], [], search=True)
        self.assertIn("https://example.invalid", answer)
        self.assertEqual(provider.request.call_args_list[0].args[0], "/v1/tools/search")
        self.assertIn("资料", provider.request.call_args_list[1].args[1]["messages"][-1]["content"])

    def test_empty_answer_is_failure_not_reasoning_leak(self):
        provider = self.provider([{"choices": [{"message": {"content": "", "reasoning_content": "private thought"}}]}])
        with self.assertRaises(ProviderError) as error:
            provider.answer("问题", [], [])
        self.assertEqual(error.exception.code, "empty_answer")

    def test_http_errors_do_not_leak_response_or_key(self):
        provider = DeepSeek("secret-test-key", dict(DEFAULTS), lambda: True)
        provider.opener.open = Mock(side_effect=urllib.error.HTTPError(
            "https://x.invalid?secret=test", 401, "secret-test-key", {}, io.BytesIO(b"secret-response")))
        with self.assertRaises(ProviderError) as error:
            provider.request("/v1/chat/completions", {})
        self.assertEqual(str(error.exception), "http_401")
        self.assertTrue(error.exception.permanent)

    def test_budget_exhaustion_makes_no_http_call(self):
        provider = DeepSeek("test", dict(DEFAULTS), lambda: False)
        provider.opener.open = Mock()
        with self.assertRaises(DailyLimit):
            provider.request("/v1/tools/search", {})
        provider.opener.open.assert_not_called()


class ConfigurationTests(Base):
    def test_invalid_configuration_fails_closed(self):
        for change in ({"control_dir": "0"}, {"poll_interval_seconds": 0}, {"max_tokens": True},
                       {"timezone": "not-a-zone"}, {"deepseek_base_url": "https://user:pass@host"}):
            with self.subTest(change=change), self.assertRaises(ConfigError):
                validate(dict(DEFAULTS, **change))

    def test_unknown_fields_are_not_silently_ignored(self):
        atomic_json(self.data / "ai_config.json", {"poll_intervl_seconds": 60})
        with self.assertRaises(ConfigError):
            load_config(self.data)

    def test_folder_and_reply_filters(self):
        self.assertFalse(is_question(note(1, "AI回复-generated")))
        self.assertFalse(is_question(dict(note(2), type="0")))
        self.assertFalse(is_question(dict(note(3), wasDeleted=True)))
        self.assertTrue(is_question(note(4)))

    def test_resource_filter_and_order(self):
        channel = Channel.__new__(Channel)
        channel.cli = Mock()
        channel.cli.get_resources.return_value = [
            {"ossImageUrl": "https://images.invalid/screenshot.png"},
            {"ossImageUrl": "https://images.invalid/a.bin"},
            {"ossImageUrl": "https://images.invalid/second.png", "pageIndex": 1},
            {"ossImageUrl": "https://images.invalid/first.jpg", "pageIndex": 0},
            {"ossImageUrl": "https://images.invalid/first.jpg", "pageIndex": 0},
            {"ossImageUrl": "file:///etc/passwd.png"},
        ]
        self.assertEqual(channel.images("n1", 3), ["https://images.invalid/screenshot.png", "https://images.invalid/second.png"])


class TabletWriteTests(unittest.TestCase):
    def setUp(self):
        self.cli = Mock()
        self.notes = {}
        self.writes = []
        self.cli.get_all_notes.side_effect = lambda: [dict(n) for n in self.notes.values()]
        self.cli.enc.side_effect = lambda raw: raw
        self.post = patch.object(zy_upload, "_post_raw", side_effect=self.register).start()
        self.addCleanup(patch.stopall)

    def register(self, cli, path, raw):
        payload = json.loads(raw)
        if path.endswith("Resources/AddOrUpdate"):
            self.cli.get_resources.return_value = payload
        else:
            self.writes.append(payload)
            fid = payload["fileId"]
            version = self.notes.get(fid, {}).get("version", -1) + 1
            self.notes[fid] = dict(payload, shared=False, version=version)
        return 200, '{"code":0}'

    def test_new_folder_and_page_match_tablet_format(self):
        folder = zy_upload.create_folder(self.cli, "AI助手")
        self.assertRegex(folder, r"^[0-9a-f]{32}$")
        self.assertEqual(self.writes[0], dict(fileId=folder, type="0", fileName="AI助手",
                                              fileUrl="", parentId="0"))
        sts = {"bucket": "test", "endpoint": "https://test.invalid"}
        page = Path(zy_upload.TEMPLATE_BASE) / zy_upload.SCREENSHOT_REL
        with patch.object(zy_upload, "get_user_id", return_value="42"), patch.object(
                zy_upload, "generate_sts_token", return_value=(sts, None)) as token, patch.object(
                zy_upload, "oss_put") as put:
            result = zy_upload.upload_note_page(self.cli, page, "测试", folder, keep_source=True,
                                                progress=lambda _: None)
            fid = result["fileId"]
            self.assertRegex(fid, r"^[0-9a-f]{32}$")
            self.assertEqual(token.call_args.kwargs["nonce"], fid)
            self.assertEqual(put.call_count, 9)
            keys = {c.args[1] for c in put.call_args_list}
            resources = self.cli.get_resources.return_value
            self.assertEqual({r["ossImageUrl"] for r in resources},
                             {"http://test.invalid/" + key for key in keys})
            self.assertTrue(all(r["fileId"] == fid for r in resources))
            self.assertEqual(self.writes[1:], [self.writes[1]] * 2)
            self.assertEqual(self.notes[fid]["parentId"], folder)
            self.assertEqual(self.notes[fid]["version"], 1)
            self.assertTrue(all(key.startswith(result["fileUrl"].split(".invalid/")[1])
                                for key in keys))
            # Lost delivery acknowledgement: recover the same ID without another PUT or POST.
            zy_upload.upload_note_page(self.cli, page, "测试", folder, file_id=fid)
            self.assertEqual((put.call_count, self.post.call_count), (9, 4))
            # A retry can also encounter the initial version 0 after a timeout.
            self.notes[fid]["version"] = 0
            zy_upload.upload_note_page(self.cli, page, "测试", folder, file_id=fid)
            self.assertEqual((put.call_count, self.post.call_count), (9, 5))
            self.assertEqual(self.notes[fid]["version"], 1)

    def test_success_response_without_version_advance_does_not_complete(self):
        expected = dict(fileId="b" * 32, type="12", fileName="答复", fileUrl="url", parentId="p")
        self.notes[expected["fileId"]] = dict(expected, version=0, shared=False)
        self.cli.get_resources.return_value = [
            dict(fileId=expected["fileId"], resourceType=2, ossImageUrl="preview")]
        self.post.side_effect = None
        self.post.return_value = (200, '{"code":0}')
        with self.assertRaises(zy_upload.zy_client.ZhongYuError):
            zy_upload._publish_note(self.cli, expected)
        self.post.assert_called_once()

    def test_editable_book_embeds_whole_pages_and_valid_hash_chain(self):
        from PIL import Image
        sts = {"bucket": "test", "endpoint": "https://test.invalid"}
        with tempfile.TemporaryDirectory() as tmp, patch.object(
                zy_upload, "get_user_id", return_value="42"), patch.object(
                zy_upload, "generate_sts_token", return_value=(sts, None)), patch.object(
                zy_upload, "oss_put") as put:
            paths = []
            for color in ("red", "blue"):
                path = Path(tmp) / (color + ".png")
                with Image.new("RGB", (2880, 1800), "white") as source:
                    for point in ((0, 0), (2879, 0), (0, 1799), (2879, 1799)):
                        source.putpixel(point, (255, 0, 0) if color == "red" else (0, 0, 255))
                    source.save(path)
                paths.append(path)
            result = zy_upload.upload_note_page(self.cli, paths[0], "AI回复-测试", "folder",
                                                editable_pages=paths, keep_source=True, progress=lambda _: None)
            blobs = {call.args[1]: call.args[2] for call in put.call_args_list}
            rows = self.cli.get_resources.return_value
            self.assertEqual((result["uploadedObjects"], len(blobs), len(rows)), (18, 18, 18))
            self.assertEqual(len({r["pageName"] for r in rows}), 2)
            for i in (0, 1):
                page = {r["ossImageUrl"].rsplit("/", 1)[1]: blobs[r["ossImageUrl"].split(".invalid/")[1]]
                        for r in rows if r["pageIndex"] == i}
                body = page[zy_upload.IMG_FILENAME]
                descriptor = next(blob for key, blob in page.items() if key.endswith("_file.bin"))
                self.assertIn(hashlib.sha256(body).hexdigest().encode(), descriptor)
                self.assertIn(hashlib.sha256(descriptor).hexdigest().encode(), page["router.bin"])
                with Image.open(io.BytesIO(body)) as image, Image.open(paths[i]) as source:
                    self.assertEqual((image.format, image.size), ("WEBP", (2880, 1800)))
                    self.assertEqual(image.convert("RGB").tobytes(), source.tobytes())

    def test_conflicting_index_cannot_be_republished(self):
        expected = dict(fileId="a" * 32, type="12", fileName="答复", fileUrl="url", parentId="p")
        self.cli.get_resources.return_value = [
            dict(fileId=expected["fileId"], resourceType=2, ossImageUrl="preview")]
        for change in (dict(fileName="已改名"), dict(parentId="moved"), dict(shared=True),
                       dict(isRecycleBin=1), dict(fileUrl="changed"), dict(version=None)):
            with self.subTest(change=change):
                self.notes[expected["fileId"]] = {**dict(expected, shared=False, version=0), **change}
                with self.assertRaises(zy_upload.zy_client.ZhongYuError):
                    zy_upload._publish_note(self.cli, expected)
        self.post.assert_not_called()


class RenderTests(unittest.TestCase):
    def test_long_text_is_paginated_without_losing_characters(self):
        renderer = Renderer(DEFAULTS)
        text = "长段落：" + "中文 α β ∑ √ ∫ ≤ ≥ x² H₂O。" * 500
        pages = renderer.paginate(text)
        self.assertGreater(len(pages), 2)
        self.assertEqual("".join(line for page in pages for line in page), text)
        for page in pages:
            self.assertLessEqual(len(page), LINES_PER_PAGE)
            for line in page:
                self.assertLessEqual(sum(renderer.char_width(ch) for ch in line), RIGHT - LEFT + 0.01)

    def test_chinese_page_is_real_png(self):
        from PIL import Image
        renderer = Renderer(DEFAULTS)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "page.png"
            renderer.render(["中文数学：α β ∑ √ ∫ ≤ ≥ x² H₂O"], path)
            with Image.open(path) as img:
                self.assertEqual(img.size, (2880, 1800))
                self.assertEqual(img.format, "PNG")


if __name__ == "__main__":
    unittest.main()
