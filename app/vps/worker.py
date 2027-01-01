"""Polling and durable delivery. All external operations are injectable for offline tests."""
import datetime as dt
import json
import re
import logging
import os
from pathlib import Path
import tempfile
import time
from .clock import ZoneInfo
from . import account_usage, notebooks, page_text, notices, legacy_folders

from .titles import folder_placeholder, placeholder, topic, reconcile
from .channel import Channel, active_folders, is_question
from .provider import DeepSeek, ProviderError, DailyLimit, failure_hint
from .render import Renderer
from .settings import (atomic_json, config_revision, configuration_lock, credentials_lock,
                       has_credentials, load_config, load_credentials, load_key, update_config)


LOG = logging.getLogger("zhongyu.ai")
HELP = """中育云笔记 AI 助手

默认在助手目录直接新建笔记，在新页提问，回答会追加到笔记末尾。
分发版每日 10 次，开发版可设置（含指令），超额消息静默跳过，零点恢复额度。
把指令写在新笔记的名称里，正文可留空。结果追加到本笔记。再次查询请另建笔记。

/搜索 问题：搜索网页后整理回答，并列出来源
/会话列表：列出会话，后接页码可翻页
/清空记忆：重置当前会话上下文，保留历史
/历史 关键词：检索历史；/历史翻页 页码 关键词 可翻页
/查看历史 编号：查看一轮完整问答
/导出会话 编号：在服务器生成 Markdown 和 JSON 文件
/状态：查看轮询间隔、模型、待处理数量
/余额：查询 DeepSeek 账户余额
/频率 3：设置检查间隔为 3 分钟（1～60）
/上限 4000：设置单次输出 token 上限（200～8192）
/思考 关、低、标准、最高：调整思考强度
/开启搜索、/关闭搜索：启停搜索指令
/帮助：显示本说明

问答历史长期保存，跨天可继续对话。模型只使用当前会话的有限上下文。
每次最多读取配置数量的图片（默认 3 张），历史原图不自动归档。
本版本只提供 AI 功能，没有截图、点击或任何系统命令执行功能。"""


def apply_timezone(config):
    os.environ["TZ"] = config["timezone"]
    if hasattr(time, "tzset"):
        time.tzset()


def error_code(exc):
    return exc.code if isinstance(exc, ProviderError) else type(exc).__name__


class Worker:
    def __init__(self, data_dir, store, stop, channel_factory=Channel, provider_factory=DeepSeek,
                 renderer_factory=Renderer):
        self.data_dir, self.store, self.stop = Path(data_dir), store, stop
        self.channel_factory, self.provider_factory = channel_factory, provider_factory
        self.renderer_factory = renderer_factory
        self.config = load_config(data_dir)

    def day(self):
        return dt.datetime.now(ZoneInfo(self.config["timezone"])).date().isoformat()

    def until_tomorrow(self):
        now = dt.datetime.now(ZoneInfo(self.config["timezone"]))
        tomorrow = dt.datetime.combine(now.date() + dt.timedelta(days=1), dt.time(), tzinfo=now.tzinfo)
        return max(1, (tomorrow - now).total_seconds())

    def provider(self):
        return self.provider_factory(load_key(self.data_dir), self.config,
                                     lambda: self.store.reserve_request(self.day(), self.config["max_ai_requests_per_day"]))

    def update(self, field, value):
        self.config = update_config(self.data_dir, {field: value})

    def command(self, question, job_id=None, session=None):
        word = question.strip().replace("／", "/", 1)
        if word in ("帮助", "/帮助", "/help"):
            return HELP
        if word == "/清空记忆":
            return self.store.session_action('clear', session, job_id=job_id)
        if word in ("/状态", "/仪表盘"):
            current = self.store.session(int(session)) if session else self.store.active_session()
            return (f"AI 助手运行中\n模型：{self.config['model']}\n"
                    f"轮询间隔：{self.config['poll_interval_seconds']} 秒\n"
                    f"每日使用上限：{self.config['daily_use_limit']} 次（含指令）\n"
                    f"输出上限：{self.config['max_tokens']} token\n"
                    f"搜索：{'开启' if self.config['web_search'] else '关闭'}\n"
                    f"当前会话：{current['id']} · {current['title']}\n"
                    f"任务统计：{json.dumps(self.store.counts(), ensure_ascii=False)}")
        if word in ("/余额", "/DeepSeek余额"):
            return self.provider().balance()
        if word in ("/开启搜索", "/关闭搜索"):
            enabled = word == "/开启搜索"
            self.update("web_search", enabled)
            return "搜索已" + ("开启。" if enabled else "关闭。")
        fields = word.split(maxsplit=1)
        if fields[0] in ('/新对话', '/切换会话', '/会话列表', '/历史', '/历史翻页', '/查看历史', '/导出会话'):
            argument = fields[1].strip() if len(fields) > 1 else ''
            try:
                if fields[0] == '/新对话':
                    return self.store.session_action('new', argument or '新对话', job_id)
                if fields[0] == '/切换会话':
                    return self.store.session_action('switch', self.positive_id(argument), job_id)
                if fields[0] == '/会话列表':
                    page = self.positive_id(argument or '1')
                    rows = self.store.sessions(page)
                    return (f'会话列表 · 第 {page} 页（每页最多 10 条）\n' + '\n'.join(
                        f"{r['id']} · {r['title']} · {r['turns']} 轮" for r in rows)
                        + '\n回到对应笔记继续对话。/会话列表 页码 翻页。') if rows else '本页没有会话。'
                if fields[0] in ('/历史', '/历史翻页'):
                    page = 1
                    if fields[0] == '/历史翻页':
                        pieces = argument.split(maxsplit=1)
                        page = self.positive_id(pieces[0] if pieces else '')
                        argument = pieces[1] if len(pieces) > 1 else ''
                    if len(argument) > 200:
                        return '检索关键词最多 200 个字符。'
                    rows = self.store.search_history(argument, page)
                    return (f'历史检索 · 第 {page} 页（每页最多 10 条）\n' + '\n\n'.join(
                        f"记录 {r['id']} · 会话 {r['session_id']} · {r['day']}\n"
                        f"问：{r['question'][:100]}\n答：{(r['answer'] or '尚未生成')[:180]}" for r in rows)
                        + '\n\n/查看历史 编号 可查看全文；/历史翻页 页码 关键词 可翻页。') if rows else '本页没有匹配的历史记录。'
                if fields[0] == '/查看历史':
                    row = self.store.get_exchange(self.positive_id(argument))
                    return (f"记录 {row['id']} · 会话 {row['session_id']} · {row['day']}\n"
                            f"提问：\n{row['question']}\n\n回答：\n{row['answer'] or '尚未生成'}")
                number = self.positive_id(argument) if argument else int(session or self.store.active_session()['id'])
                target = self.store.export_session(number, self.data_dir, job_id)
                return (f'会话 {number} 已导出为 conversation.md 和 conversation.json。\n'
                        f'请从服务器文件管理器下载：\n{target}\n云笔记中返回此说明，不自动上传文件。')
            except ValueError as exc:
                return str(exc)
        if fields[0] in ("/频率", "/上限", "/字数"):
            try:
                value = int(fields[1])
            except (ValueError, IndexError):
                return "请使用 /频率 3 或 /上限 4000。上限的单位是 token。"
            interval = fields[0] == "/频率"
            low, high = (1, 60) if interval else (200, 8192)
            if not low <= value <= high:
                return f"请输入 {low}～{high} 范围内的整数。"
            self.update("poll_interval_seconds" if interval else "max_tokens", value * 60 if interval else value)
            return f"已设置为 {value} {'分钟' if interval else 'token'}。"
        if fields[0] == "/思考":
            levels = {"关": "off", "低": "low", "标准": "high", "最高": "max"}
            if len(fields) != 2 or fields[1] not in levels:
                return "请使用 /思考 关、低、标准或最高。"
            self.update("thinking", levels[fields[1]])
            return f"思考强度已设置为：{fields[1]}。仍受配置的输出上限约束。"
        if word.startswith("/") and fields[0] != "/搜索":
            return "不支持此指令。本版本只提供 AI 功能。发送 /帮助 查看可用指令。"
        return None

    @staticmethod
    def positive_id(value):
        try:
            number = int(value)
            if not 1 <= number <= 2147483647:
                raise ValueError()
            return number
        except ValueError:
            raise ValueError('请填写有效的正整数编号或页码。') from None

    def admit(self,job_id,delivery=False):
        if not account_usage.binding(self.data_dir):
            return self.store.reserve_use(self.day(),job_id,self.config["daily_use_limit"])
        if delivery and self.store.db.execute(
                "SELECT 1 FROM daily_uses WHERE day=? AND job_id=?",(account_usage.day(),job_id)).fetchone():
            return True
        day=account_usage.sync(self.data_dir,job_id)
        return bool(day) and self.store.reserve_use(day,job_id,2**31-1)

    def silence_excess(self,folder):
        if not account_usage.binding(self.data_dir):
            self.store.silence_excess_pending(self.day(),folder,self.config["daily_use_limit"])

    def prepare(self, job, channel, renderer, source=None):
        if source is None and legacy_folders.archived(self.store,job["folder"]):
            return
        # Read settings for each question, including changes saved during a batch.
        self.config = load_config(self.data_dir)
        apply_timezone(self.config)
        if not self.config["worker_enabled"]:
            return
        title_command = source is notebooks.TITLE_COMMAND
        if source and (not self.config["notebook_mode"] or (not title_command and not self.config["page_vision"])):
            return
        if title_command:
            source = None
        snapshot=None
        if source is None and not title_command and self.config["page_vision"] and not job["attempts"]:
            prev=self.store.db.execute("""SELECT e.question,e.metadata FROM exchanges e
                JOIN jobs j ON j.id=e.job_id WHERE j.folder=? AND j.note_id=? AND e.outcome='success'
                ORDER BY e.id DESC LIMIT 1""",(job["folder"],job["note_id"])).fetchone()
            if prev:
                meta=json.loads(prev["metadata"])
                if job["question"] in (prev["question"],meta.get("input_title")) and meta.get("snapshot"):
                    snapshot=channel.page_snapshot(job["note_id"],self.config["max_images"])
                    if snapshot.stamp==meta["snapshot"]:
                        self.store.silence_job(job["id"])
                        return
        if not self.admit(job["id"]):
            self.store.silence_job(job["id"])
            return
        self.silence_excess(job["folder"])
        if job["attempts"] >= self.config["max_attempts"]:
            text = "该问题连续处理失败，已停止自动重试。请检查服务日志后在新页重试。"
            archived = self.store.db.execute('SELECT 1 FROM exchanges WHERE job_id=?', (job['id'],)).fetchone()
            self.store.ready(job, renderer.paginate(text), self.day() if archived else None, text, success=False)
            return
        attempts = self.store.start_attempt(job["id"])
        try:
            question = job["question"].strip() or "请识别笔记中的问题并讲解相关知识点。"
            child = self.store.meta("session:" + job["folder"])
            if source:
                # Page text and images never enter the command parser.
                question = ("本轮只回答当前新增页面中的问题。历史对话仅用于理解本页的指代和追问，"
                            "不要重复解答旧题，不要把笔记标题或历史回复当作新问题。")
                answer = None
            elif child and question.replace("／", "/", 1).split()[0] in ("/切换会话","/新对话"):
                answer = (f"当前笔记对应独立会话 {child}。请在助手目录新建笔记开启新对话。" if title_command else
                          f"当前文件夹对应独立会话 {child}。请回到助手目录，新建同级文件夹开启新对话。")
            else:
                answer = self.command(question, job['id'], child)
            remember = answer is None
            metadata = {}
            if remember:
                parts = question.replace("／", "/", 1).split(maxsplit=1)
                search = parts[0] == "/搜索"
                if search and (len(parts) < 2 or not self.config["web_search"]):
                    answer = "搜索已关闭，请发送 /开启搜索。" if not self.config["web_search"] else "用法：/搜索 你的问题"
                    remember = False
                else:
                    query = parts[1] if search else question
                    job = self.store.begin_exchange(job, self.day(), self.config['model'])
                    urls, stamp, inserted = [], None, False
                    page_input = {}
                    if source:
                        urls, stamp, page_rows = source
                        search = "typed" if self.config["web_search"] else False
                        if search and self.config["provider"] in ("deepseek", "openai", "gemini", "qwen"):
                            text = page_text.current_text(page_rows)
                            if text:
                                page_input["page_text"] = text
                    elif not title_command and self.config["page_vision"]:
                        urls, stamp, inserted = snapshot or channel.page_snapshot(job["note_id"],self.config["max_images"])
                    input_title=job["question"]
                    self.store.exchange_images(job['id'], urls)
                    history = self.store.history(self.day(), self.config["history_turns"], self.config["history_chars"],
                                                 job['session_id'], job['context_epoch'], job['id'])
                    provider = self.provider()
                    naming = (child and not search and not self.store.meta("label:" + job["folder"])
                              and folder_placeholder(self.store.meta("rename:" + job["folder"]) or ""))
                    generic = bool(urls) and placeholder(job["question"])
                    if source:
                        naming = False
                        if generic:
                            query += " 首行写“提问标题：”加不超过24字的主题，另起一行回答。"
                    elif generic:
                        query = ("请先为笔记命名，再按系统要求回答。命名独立于能否回答。"
                                 "只要能清楚读出键入的内容，即使是问候、陈述或不能回答的请求，"
                                 "也要在首行写“提问标题：”加简短名称。短句可直接用原文。"
                                 "若只有可辨认的手写或图片，首行改用“主题：”加简短名称。"
                                 "有插图或截图时，请根据图中问题或主要内容命名，避免使用“图片”或“截图”等泛称。"
                                 "名称不超过24字，不带编号或格式，另起一行回答。"
                                 "空白页或无法辨认时不要输出标题或主题。")
                    elif naming:
                        query += "\n请先单独写一行“主题：”加简短的知识点名称，再换行回答。"
                    try:
                        answer = provider.answer(query, urls, history, search=search, **page_input)
                    except ProviderError as exc:
                        self.record_model_call(exc.code)
                        raise
                    self.record_model_call("ok")
                    info = getattr(provider, 'last_metadata', {})
                    metadata = dict(info) if isinstance(info, dict) else {}
                    if source:
                        LOG.info("page_search job=%s input=%s status=%s sources=%d", job["id"][:12],
                                 "snapshot" if page_input else "vision",
                                 metadata.get("search_status","unknown"),len(metadata.get("sources") or []))
                        label = ""
                        transcript = str(metadata.get("page_question") or "").strip()
                        if generic:
                            answer, label, _ = topic(answer, transcript)
                        job = dict(job, page_title=label, transcript=transcript or label)
                        metadata["page_id"] = job["id"]
                    elif naming or generic:
                        answer, label, typed = topic(answer, metadata.get("page_question") if generic else "")
                        if naming and (label or not placeholder(job["question"])):
                            folder_title = label or re.sub(r"[^\w ·-]", "", job["question"]).strip()
                            if folder_title:
                                self.store.set_meta("label:" + job["folder"], folder_title[:24])
                        if generic and label:
                            job = dict(job, question=label, topic=True, rename_stamp=stamp if typed or inserted else None)
                    if stamp and urls:
                        metadata.update(snapshot=stamp,input_title=input_title)
            # Commit the generated answer before attempting any upload.
            illustration = None
            if remember:
                from .illustration import illustrate
                answer, illustration = illustrate(answer, self.config["auto_images"])
            renderer.cached_image = illustration
            try:
                pages = renderer.paginate(answer)
            finally:
                renderer.cached_image = None
            self.store.ready(job, pages, self.day() if remember else None,
                             answer if remember else None, metadata=metadata, illustration=illustration)
            LOG.info("answer_ready job=%s", job["id"][:12])
        except DailyLimit:
            self.store.defer_budget(job["id"], self.until_tomorrow())
            LOG.warning("daily_budget_exhausted job=%s", job["id"][:12])
        except Exception as exc:
            code = error_code(exc)
            LOG.warning("generation_failed job=%s code=%s attempt=%d", job["id"][:12], code, attempts)
            if attempts >= self.config["max_attempts"] or (isinstance(exc, ProviderError) and exc.permanent):
                hint = failure_hint(code, self.config["provider"])
                text = f"暂时无法完成这个问题（{code}）。\n{hint}\n本条已停止自动重试。修正后请在新页重试。"
                archived = self.store.db.execute('SELECT 1 FROM exchanges WHERE job_id=?', (job['id'],)).fetchone()
                self.store.ready(job, renderer.paginate(text), self.day() if archived else None, text, success=False)
            else:
                self.store.retry(job["id"], code, min(3600, 30 * 2 ** attempts))

    def record_model_call(self, code):
        # Reporting failures must never cause another paid model call.
        try:
            atomic_json(self.data_dir / "model-call.json", {
                "provider": self.config["provider"], "model": self.config["model"],
                "result": code, "at": int(time.time())})
        except OSError:
            LOG.warning("model_status_not_saved")

    def deliver(self, channel, folder, renderer, *, available=None, only_job=None):
        if not folder.startswith("note:") and legacy_folders.archived(self.store,folder):
            return False
        rows = self.store.outbox(folder)
        for row in rows:
            if only_job and only_job != row["job_id"]:
                continue
            source = None
            if folder.startswith("note:"):
                source = self.store.db.execute("SELECT * FROM page_jobs WHERE job_id=?",
                                               (row["job_id"],)).fetchone()
                if available is not None and source["page_name"] and source["page_name"] not in available:
                    continue
            self.config = load_config(self.data_dir)
            apply_timezone(self.config)
            if not self.config["worker_enabled"] or self.stop.is_set():
                return False
            if source is not None and not self.config["notebook_mode"]:
                return False
            if not self.admit(row["job_id"],delivery=True):
                self.store.silence_job(row["job_id"])
                continue
            try:
                scratch = self.data_dir / "tmp"
                scratch.mkdir(exist_ok=True, mode=0o700)
                with tempfile.TemporaryDirectory(prefix="render-", dir=scratch) as temp:
                    content = json.loads(row["lines"])
                    if isinstance(content, dict):
                        pages = content["pages"]
                        delivery_key = row["job_id"]
                    else:
                        # Older outbox rows each represent a separately published note.
                        pages = renderer.paginate("\n".join(content))
                        delivery_key = f"AI回复-{row['job_id'][:20]}-{row['number']:03d}共{row['total']:03d}页"
                    paths = []
                    for page, lines in enumerate(pages, 1):
                        path = Path(temp) / f"{page}.png"
                        renderer.render(lines, path, page, len(pages))
                        paths.append(path)
                    if source is not None:
                        title = notebooks.append(channel, self.config["control_dir"], folder[5:],
                                                 paths, row["job_id"], source, self.store)
                        if source["title"] and title == source["title"]:
                            with self.store.db as db:
                                db.execute("UPDATE sessions SET title=? WHERE id=?",
                                           (title, self.store.meta("session:" + folder)))
                    else:
                        channel.upload(paths, row["name"], folder, row["created"], delivery_key=delivery_key)
                self.store.sent(row["job_id"], row["number"])
                LOG.info("page_sent job=%s page=%d", row["job_id"][:12], row["number"])
            except notebooks.QuestionChanged:
                with self.store.db as db:
                    db.execute("UPDATE jobs SET status='ignored',error='question_changed' WHERE id=?", (row["job_id"],))
                    db.execute("UPDATE exchanges SET outcome='failed' WHERE job_id=?", (row["job_id"],))
                LOG.warning("question_changed job=%s", row["job_id"][:12])
            except Exception as exc:
                LOG.warning("upload_deferred job=%s code=%s", row["job_id"][:12], error_code(exc))
                return False
        return available is not None or only_job is not None or not self.store.outbox(folder, 1)

    def cycle(self):
        with credentials_lock(self.data_dir):
            return self._cycle()

    def apply_folder_name(self, channel, folder):
        request_file = self.data_dir / "folder-name.json"
        if not request_file.exists():
            return
        with configuration_lock(self.data_dir):
            if not request_file.exists():
                return
            request = json.loads(request_file.read_text("utf8"))

        parent = self.config["work_dir"]
        if not folder or request["folder"] != folder or request["parent"] != parent:
            LOG.warning("folder_rename_skipped reason=binding_changed")
        else:
            folders = active_folders(channel.children(parent), parent)
            current = next((n for n in folders if str(n["fileId"]) == folder), None)
            name = request["name"]
            if current and current["fileName"] != name:
                name = channel.rename_folder(parent, folder, current["fileName"], name)
                if name is None:  # Disappeared during the final check before renaming.
                    folders = active_folders(channel.children(parent), parent)
            if not current or name is None:
                LOG.warning("folder_rename_skipped reason=folder_missing")
                # The tablet may already have recreated it under the requested name.
                # Only use that name for lookup. Never rename the replacement.
                names = {str(n.get("fileName", "")).strip() for n in folders}
                name = (request["name"] if self.config["control_subdir"].strip() not in names
                        and request["name"] in names else None)
            if name and name != self.config["control_subdir"]:
                self.config = update_config(self.data_dir, {"control_subdir": name},
                                            config_revision(self.config))

        # Keep requests submitted while the cloud calls were in flight.
        with configuration_lock(self.data_dir):
            if request_file.exists() and json.loads(request_file.read_text("utf8")) == request:
                request_file.unlink()

    def _cycle(self):
        self.config = load_config(self.data_dir)
        apply_timezone(self.config)
        if not self.config['worker_enabled']:
            return True
        if not has_credentials(self.data_dir):
            self.config["worker_enabled"] = False
            return True
        load_key(self.data_dir)
        credentials = load_credentials(self.data_dir)
        if self.store.meta("account"):
            self.store.bind_account(credentials)
        renderer = self.renderer_factory(self.config)
        channel = self.channel_factory(credentials)
        self.store.bind_account(credentials)
        self.apply_folder_name(channel, self.config["control_dir"])
        folder = channel.resolve(self.config)
        if legacy_folders.archived(self.store,folder):
            return True
        if self.config["control_dir"] != folder:
            self.config = update_config(self.data_dir, {"control_dir": folder}, config_revision(self.config))
            LOG.info("folder_binding_updated")
        items = sorted(channel.children(folder),key=lambda n:str(n.get("createTime") or ""))
        try:
            notices.deliver(self.data_dir,credentials,self.store,channel,renderer,folder,items)
        except Exception as exc:
            LOG.warning("notice_deferred code=%s",error_code(exc))
        if self.config["notebook_mode"]:
            result = notebooks.cycle(self, channel, renderer, folder, items)
            if result and not self.stop.is_set():
                try:
                    legacy_folders.advance(self.store,channel,folder,items,self.stop)
                except Exception as exc:
                    self.store.set_meta("legacy-group:"+folder,"review")
                    LOG.warning("legacy_group_paused code=%s",error_code(exc))
            return result
        # Retire the legacy inbox without deleting any cloud notes or exchanges.
        with self.store.db as db:
            db.execute("""UPDATE jobs SET status='ignored',error='root_disabled'
                          WHERE folder=? AND status IN ('pending','ready')""", (folder,))
        children = {str(n["fileId"]): str(n.get("fileName") or "新对话") for n in items
                    if str(n.get("type")) == "0" and n.get("fileId") and str(n["fileId"]) not in ("0", folder)
                    and not legacy_folders.reserved(self.store,n)
                    and not self.store.meta("disabled:"+str(n["fileId"]))
                    and not self.store.meta("rebuild-unbound:"+str(n["fileId"]))
                    and not any(n.get(k) for k in ("isRecycleBin","isDeleted","wasDeleted","shared"))}
        first = not self.store.meta("children:" + folder)
        ignore = self.config["ignore_existing_on_first_run"]
        if first:
            for sub in children:
                self.store.set_meta("old:" + sub, "1")
            self.store.set_meta("children:" + folder, "1")
        folders, ok = [], True
        for sub in children:
            if self.stop.is_set():
                return True
            try:
                unresolved = reconcile(self.store,channel,sub)
                notes = [n for n in channel.children(sub)
                         if (str(n.get("fileId")),n.get("fileName")) not in unresolved]
            except Exception as exc:
                LOG.warning("child_scan_failed code=%s", error_code(exc))
                ok = False
                continue
            old = self.store.meta("old:" + sub)
            if not self.store.meta("session:" + sub):
                with self.store.db as db:
                    number = db.execute("INSERT INTO sessions(title,created) VALUES (?,?)",
                                        (children[sub][:80], time.time())).lastrowid
                    db.execute("INSERT INTO meta VALUES (?,?)", ("session:" + sub, str(number)))
            # First-scan protection skips old notes, not future questions in that folder.
            # Missing intent also covers sessions initialized before this fix. An empty
            # intent denotes a completed rename and must never be armed again.
            if (folder_placeholder(children[sub]) and self.store.meta("rename:" + sub) is None
                    and not self.store.meta("label:" + sub)):
                self.store.set_meta("rename:" + sub, children[sub])
            questions = sorted((n for n in notes if is_question(n)
                                and not self.store.meta("restored-note:" + str(n["fileId"]))),
                               key=lambda n: str(n.get("updateTime") or n.get("createTime") or ""))
            self.store.discover(sub, questions, ignore and bool(old))
            folders.append(sub)
        sessions = {k: int(self.store.meta("session:"+k) or 0) for k in children}
        dates = {str(n["fileId"]):str(n.get("createTime") or "") for n in items
                 if sessions.get(str(n.get("fileId")))}
        if dates:
            all_dates = all(dates.values())
            order = sorted(dates,key=lambda k:(dates[k] if all_dates else "",sessions[k]),reverse=True)
            self.store.set_meta("folder_order",json.dumps(order))
            latest = order[0]
            self.store.set_meta("active_session",sessions[latest])
            self.store.set_meta("current_folder",latest)
        else:
            self.store.set_meta("folder_order","[]")
            self.store.set_meta("current_folder","")
        self.store.set_meta("last_poll", dt.datetime.now(dt.timezone.utc).isoformat())
        limit = self.config["max_jobs_per_poll"]
        pending = []
        for sub in folders:
            self.silence_excess(sub)
            if self.deliver(channel, sub, renderer):
                pending.extend(self.store.pending(sub, limit))
            else:
                ok = False
        blocked = set()
        for job in sorted(pending, key=lambda row: row["created"])[:limit]:
            if self.stop.is_set() or not load_config(self.data_dir)["worker_enabled"]:
                break
            sub = job["folder"]
            if sub in blocked:
                continue
            self.prepare(job, channel, renderer)
            if not self.deliver(channel, sub, renderer):
                blocked.add(sub)
                ok = False
        for sub in folders:
            self.silence_excess(sub)
            reconcile(self.store,channel,sub)
            original = self.store.meta("rename:" + sub)
            label = self.store.meta("label:" + sub)
            if original and label and sub != folder and folder_placeholder(original):
                try:
                    actual = channel.rename_folder(folder, sub, original, label)
                    if isinstance(actual,str) and actual:
                        label = actual[:80]
                    self.store.set_meta("rename:" + sub, "")
                    with self.store.db as db:
                        db.execute("UPDATE sessions SET title=? WHERE id=?", (label,self.store.meta("session:" + sub)))
                except Exception as exc:
                    LOG.warning("rename_deferred code=%s", error_code(exc))
        return ok
