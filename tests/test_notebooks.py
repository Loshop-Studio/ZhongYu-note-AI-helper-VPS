"""Native notebook protocol tests. No network, real accounts, or model charges."""
import copy
import unittest
from unittest.mock import Mock, patch

from test_vps import Base
from vps import protocols
from vps.settings import DEFAULTS, atomic_json
from vps.provider import DeepSeek, ProviderError
from vps.channel import Channel
import zy_upload


def page(fid, idx, name):
    base = f"/storage/emulated/0/Android/data/com.friday.cloudsnote/userNote/42/note/{fid}/{name}"
    return dict(fileId=fid, id=base+"/screenshot.png", pageName=base, pageIndex=idx,
                resourceType=2, ossImageUrl=f"https://example.invalid/{fid}/{name}.png", md5="user-"+name)


real_editable_page = zy_upload.editable_page


def field(number, value):
    size = len(value)
    prefix = bytearray([number*8 + 2])
    while size >= 128:
        prefix.append((size & 127) | 128)
        size >>= 7
    return bytes(prefix) + bytes([size]) + value


def snapshot(*texts):
    # Include the non-text header, coordinates and a varint field seen on the tablet.
    return field(1, b"ignore") + field(2, field(1, b"old") + b"".join(
        field(5, b"\x10\x01" + field(9, b"format") + field(10, t.encode())) for t in texts))


class PageText(unittest.TestCase):
    def test_structured_text_only(self):
        from vps.page_text import snapshot_text
        self.assertEqual(snapshot_text(snapshot("光学", "为什么" * 30)), "光学\n" + "为什么" * 30)
        self.assertFalse(snapshot_text(field(2, field(5, field(6, "图片文字".encode())))))
        for invalid in (b"\x80", b"\x12\xff", snapshot("abc")[:-1], b"\x00"):
            with self.assertRaises(ValueError):
                snapshot_text(invalid)

    def test_invalid_snapshot_falls_back(self):
        from vps.page_text import current_text
        row = dict(resourceType=1, id="current/snapshot.bin", md5="a"*32,
                   ossImageUrl="https://example.invalid/snapshot.bin")
        with patch("vps.notebook_archive.read_blob", side_effect=TimeoutError):
            self.assertEqual(current_text([row]), "")
        with patch("vps.notebook_archive.read_blob", return_value=b"\xff"):
            self.assertEqual(current_text([row]), "")


class NativeNotebook(Base):
    def setUp(self):
        super().setUp()
        self.assertTrue(DEFAULTS["notebook_mode"])
        self.config.update(notebook_mode=True)
        atomic_json(self.data/"ai_config.json",self.config)
        self.notes, self.rows = {}, {}
        self.channel = Channel.__new__(Channel)
        self.channel.resolve = lambda config: "root"
        self.channel.children = lambda parent: list(self.notes.values()) if parent=="root" else []
        self.channel.cli = Mock()
        self.channel.cli.get_resources.side_effect = lambda fid:copy.deepcopy(self.rows[fid])
        def mock(name, **kwargs):
            obj = patch.object(zy_upload,name,**kwargs)
            self.addCleanup(obj.stop)
            return obj.start()
        mock("get_user_id",return_value="42")
        mock("generate_sts_token",return_value=({"bucket":"test"},None))
        self.put=mock("oss_put")
        mock("editable_page",side_effect=lambda tpl,path: (tpl,path.read_bytes(),"image/webp"))
        self.save=mock("save_resource_list",side_effect=self.register)
        self.publish=mock("_write_index",side_effect=self.index)
        self.provider.last_metadata={"page_question":"问题一"}
        self.provider.answer.return_value="提问标题：透镜成像\n第一段<PAGE>第二段"

    def book(self,fid="a",title="新建笔记"):
        self.notes[fid]=dict(fileId=fid,parentId="root",type=12,version=1,fileName=title,
                             shared=False,fileUrl="old",createTime=str(len(self.notes)+1))
        self.rows[fid]=[page(fid,0,"first")]

    def register(self,cli,rows):
        self.rows[rows[0]["fileId"]].extend(rows)

    def index(self,cli,payload):
        note = self.notes[payload["fileId"]]
        self.assertEqual(payload["fileUrl"], "old")
        note.update(payload,version=note["version"]+1)

    def test_search_reads_only_current_page_and_never_replays_old_question(self):
        self.book()
        first = "请联网搜索最近一次日食发生的时间，并解释日食的形成原理"
        second = "月食发生时太阳地球月球的相对位置是什么？"
        def text_resource(preview):
            name = preview["pageName"]
            return dict(preview, id=name+"/snapshot.bin",resourceType=1,
                        ossImageUrl=preview["ossImageUrl"]+".snapshot",md5="a"*32)
        self.rows["a"].append(text_resource(self.rows["a"][0]))
        provider = DeepSeek("fake", self.config, lambda:True)
        results = {"results":[{"url":"https://example.invalid/s","title":"天文学","summary":"资料"}]}
        provider.request = Mock(side_effect=[
            results,response("提问标题：日食原理\n页内提问：简略转写\n第一轮回复"),
            results,response("页内提问：日食原理\n第二轮回复")])
        self.provider = provider
        with patch("vps.notebook_archive.read_blob",side_effect=[snapshot(first),snapshot(second)]) as read, \
             patch.object(provider,"typed_query",side_effect=AssertionError("do not classify a native text box")):
            self.assertTrue(self.worker().cycle())
            self.restart()
            self.rows["a"][0]["md5"]="edited-on-tablet"
            self.assertTrue(self.worker().cycle())
            self.assertEqual(provider.request.call_count,2)
            new = page("a",2,"followup")
            self.rows["a"].extend([new,text_resource(new)])
            self.assertTrue(self.worker().cycle())
            self.assertTrue(self.worker().cycle())
            self.assertEqual(read.call_count,2)
            self.assertEqual(read.call_args.args[0],new["ossImageUrl"]+".snapshot")
        calls=provider.request.call_args_list
        self.assertEqual(len(calls),4)
        self.assertEqual([c.args[1]["query"] for c in calls if c.args[0]=="/v1/tools/search"],[first,second])
        current=calls[-1].args[1]["messages"][-1]["content"]
        self.assertEqual([p["image_url"]["url"] for p in current if p["type"]=="image_url"],[new["ossImageUrl"]])
        self.assertIn(second,current[0]["text"])
        self.assertNotIn(first,current[0]["text"])
        self.assertEqual(provider.last_metadata["page_question"],second)
        self.assertEqual(provider.last_metadata["search_status"],"sources")
        self.assertEqual(self.store.counts(),{"done":2})
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM daily_uses").fetchone()[0],2)

    def test_multipage_conversation_restart_and_isolation(self):
        self.book()
        original=copy.deepcopy(self.rows["a"][0])
        self.assertTrue(self.worker().cycle())
        self.assertEqual(self.notes["a"]["fileName"],"透镜成像")
        self.assertEqual(self.rows["a"][0],original)
        self.assertEqual(len(self.rows["a"]),19)
        self.assertEqual([r["pageIndex"] for r in self.rows["a"] if r["resourceType"]==2],[0,1,2])
        self.assertEqual(self.put.call_count,18)
        self.restart()
        self.notes["a"].update(fileName="手动命名",version=8)
        self.rows["a"][0]["md5"]="edited"
        self.worker().cycle()
        self.provider.answer.assert_called_once()
        self.rows["a"].append(page("a",3,"second"))
        self.book("b","另一门课")
        self.provider.last_metadata={"page_question":"问题二"}
        self.provider.answer.return_value="第三段"
        self.assertTrue(self.worker().cycle())
        calls=self.provider.answer.call_args_list
        self.assertEqual(len(calls),3)
        self.assertEqual(calls[1].args[1],["https://example.invalid/a/second.png"])
        self.assertEqual(calls[1].args[2][0]["content"],"问题一")
        self.assertIn("第一段",calls[1].args[2][1]["content"])
        self.assertEqual(calls[2].args[2],[])
        self.assertEqual(calls[1].kwargs["search"],"typed")
        self.assertEqual(self.notes["a"]["fileName"],"手动命名")
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM daily_uses").fetchone()[0],3)
        sid=int(self.store.meta("session:note:a"))
        self.store.delete_session(sid)
        self.rows["a"].append(page("a",5,"third"))
        self.worker().cycle()
        self.assertEqual(self.provider.answer.call_count,3)
        self.assertEqual(len(self.notes),2)

    def test_ignore_imports_blanks_and_first_inventory_then_answer_only_new_page(self):
        self.config.update(ignore_existing_on_first_run=True,web_search=False)
        atomic_json(self.data/"ai_config.json",self.config)
        self.book()
        self.notes["folder"]=dict(fileId="legacy",type=0)
        self.worker().cycle()
        self.book("b")
        self.store.set_meta("restored-note:b","1")
        self.rows["a"].append(dict(page("a",1,"blank"),md5="3F5CEDB9706E1A6FC2999EEC5E116252"))
        self.worker().cycle()
        self.provider.answer.assert_not_called()
        self.rows["a"][1]["md5"]="filled"
        self.rows["b"].append(page("b",1,"followup"))
        self.assertTrue(self.worker().cycle())
        self.assertEqual(self.provider.answer.call_count,2)
        self.assertFalse(self.provider.answer.call_args.kwargs["search"])

    def test_resource_ack_loss_does_not_duplicate_after_restart(self):
        self.book()
        def lost(cli, rows):
            self.register(cli, rows)
            raise TimeoutError()
        self.save.side_effect=lost
        self.assertFalse(self.worker().cycle())
        self.restart()
        self.assertTrue(self.worker().cycle())
        self.assertTrue(self.worker().cycle())
        self.assertEqual(self.save.call_count,1)
        self.provider.answer.assert_called_once()
        self.assertEqual(len(self.rows["a"]),19)
        self.assertEqual(self.store.counts(),{"done":1})

    def test_concurrent_addition_retries_at_new_end_and_keeps_context(self):
        self.book()
        def edit(*args,**kwargs):
            if len(self.rows["a"])==1:
                self.rows["a"].append(page("a",1,"second"))
        self.put.side_effect=edit
        self.assertFalse(self.worker().cycle())
        self.save.assert_not_called()
        self.publish.assert_not_called()
        self.assertTrue(self.worker().cycle())
        self.assertEqual(self.provider.answer.call_count,2)
        self.assertEqual(self.save.call_args_list[0].args[1][0]["pageIndex"],2)
        self.assertIn("第一段",self.provider.answer.call_args.args[2][1]["content"])

    def test_real_editable_page_has_matching_body_preview_and_unique_slot(self):
        from PIL import Image
        import io
        from vps.render import Renderer
        self.book()
        self.provider.answer.return_value="提问标题：函数图像\\n函数 y=x² 的图像是一条抛物线。"
        worker=self.worker()
        worker.renderer_factory=Renderer
        with patch.object(zy_upload,"editable_page",real_editable_page):
            self.assertTrue(worker.cycle())
        self.assertEqual(len(self.rows["a"]),10)
        blobs={c.args[1].split("/")[-1]:c.args[2] for c in self.put.call_args_list}
        with Image.open(io.BytesIO(blobs["screenshot.png"])) as preview, Image.open(
                io.BytesIO(blobs[zy_upload.IMG_FILENAME])) as body:
            self.assertEqual(body.size,(2880,1800))
            self.assertEqual(preview.size,body.size)
            self.assertEqual(preview.convert("RGB").tobytes(),body.convert("RGB").tobytes())
            self.assertNotEqual(body.getextrema()[0][0],255)

    def test_lost_index_ack_keeps_original_title_and_no_second_upload(self):
        self.book(title="物理")
        def lose(cli,payload):
            self.index(cli,payload)
            raise TimeoutError()
        self.publish.side_effect=lose
        self.assertFalse(self.worker().cycle())
        self.publish.side_effect=self.index
        self.restart()
        self.assertTrue(self.worker().cycle())
        self.save.assert_called_once()
        self.provider.answer.assert_called_once()
        self.assertEqual(self.notes["a"]["fileName"],"物理")
        self.publish.assert_called_once()

    def test_edited_question_does_not_get_stale_answer_or_block_next_page(self):
        self.book()
        def edit(*args, **kwargs):
            self.rows["a"][0]["md5"]="new"
            return "过期回答"
        self.provider.answer.side_effect=edit
        self.assertTrue(self.worker().cycle())
        self.put.assert_not_called()
        self.rows["a"].append(page("a",1,"second"))
        self.assertTrue(self.worker().cycle())
        self.save.assert_called_once()
        self.assertEqual(self.provider.answer.call_args.args[2],[])

    def test_duplicate_page_reorder_and_quota(self):
        self.config.update(daily_use_limit=1)
        atomic_json(self.data/"ai_config.json",self.config)
        self.book()
        self.rows["a"].append(page("a",1,"second"))
        self.assertTrue(self.worker().cycle())
        self.rows["a"][0]["pageIndex"]=1
        self.rows["a"][1]["pageIndex"]=0
        self.restart()
        self.assertTrue(self.worker().cycle())
        self.provider.answer.assert_called_once()
        self.assertEqual(self.store.counts(),{"done":1,"ignored":1})

    def test_multiple_pages_arrive_together_in_page_order(self):
        self.book()
        self.rows["a"].insert(0,page("a",1,"second"))
        self.assertTrue(self.worker().cycle())
        self.assertEqual([c.args[1][0] for c in self.provider.answer.call_args_list],
                         ["https://example.invalid/a/first.png","https://example.invalid/a/second.png"])
        self.assertEqual(self.provider.answer.call_args.args[2][0]["content"],"问题一")
        self.assertEqual([c.args[1][0]["pageIndex"] for c in self.save.call_args_list],[2,4])

    def test_missing_preview_is_rechecked_and_vision_off_has_no_side_effects(self):
        self.book()
        self.rows["a"]=[]
        self.worker().cycle()
        self.config.update(page_vision=False)
        atomic_json(self.data/"ai_config.json",self.config)
        self.rows["a"].append(page("a",0,"first"))
        self.worker().cycle()
        self.provider.answer.assert_not_called()
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM daily_uses").fetchone()[0],0)
        self.config.update(page_vision=True)
        atomic_json(self.data/"ai_config.json",self.config)
        self.worker().cycle()
        self.provider.answer.assert_called_once()

    def test_ambiguous_slot_is_not_written(self):
        self.book()
        self.rows["a"].append(page("a",0,"conflict"))
        self.assertFalse(self.worker().cycle())
        self.save.assert_not_called()
        self.provider.answer.assert_not_called()

    def test_commands_preempt_pages_and_survive_restart(self):
        self.book(title="/帮助")
        self.rows["a"].append(page("a",1,"second"))
        self.assertTrue(self.worker().cycle())
        self.restart()
        self.rows["a"].append(page("a",3,"third"))
        self.assertTrue(self.worker().cycle())
        self.save.assert_called_once()
        self.assertEqual(self.save.call_args.args[1][0]["pageIndex"],2)
        self.assertEqual(self.notes["a"]["fileName"],"/帮助")
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM daily_uses").fetchone()[0],1)
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM exchanges").fetchone()[0],0)
        self.notes["a"]["fileName"]=" ／余额 "
        self.save.side_effect=TimeoutError()
        self.assertFalse(self.worker().cycle())
        self.save.side_effect=self.register
        self.restart()
        self.assertTrue(self.worker().cycle())
        self.provider.balance.assert_called_once()
        self.provider.answer.assert_not_called()
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM daily_uses").fetchone()[0],2)

    def test_empty_note_can_run_commands_without_page_recognition(self):
        self.config.update(page_vision=False)
        atomic_json(self.data/"ai_config.json", self.config)
        self.book(title="/频率 3")
        self.rows["a"]=[]
        self.assertTrue(self.worker().cycle())
        self.assertEqual(self.worker().config["poll_interval_seconds"],180)
        self.assertEqual(self.rows["a"][0]["pageIndex"],0)
        self.notes["a"]["fileName"]="/未知"
        self.assertTrue(self.worker().cycle())
        self.assertEqual(self.save.call_count,2)
        self.provider.answer.assert_not_called()

    def test_baseline_restores_and_upgrade_do_not_execute_old_commands(self):
        self.config.update(ignore_existing_on_first_run=True)
        atomic_json(self.data/"ai_config.json", self.config)
        self.book(title="/关闭搜索")
        self.worker().cycle()
        self.book("b","/余额")
        self.store.set_meta("restored-note:b","1")
        self.book("c","/频率 3")
        # Existing v2.9.0 session without a command receipt.
        self.store.set_meta("session:note:c",self.store.db.execute(
            "INSERT INTO sessions(title,created) VALUES ('/频率 3',1)").lastrowid)
        self.assertTrue(self.worker().cycle())
        self.assertTrue(self.worker().config["web_search"])
        self.save.assert_not_called()
        self.provider.balance.assert_not_called()
        self.provider.answer.assert_not_called()

    def test_search_command_uses_title_argument_only(self):
        self.book(title="/搜索 凸透镜 成像")
        self.assertTrue(self.worker().cycle())
        self.provider.answer.assert_called_once_with("凸透镜 成像",[],[],search=True)
        self.save.assert_called_once()

    def test_renamed_command_drops_stale_outbox_and_obeys_quota(self):
        self.config.update(daily_use_limit=1)
        atomic_json(self.data/"ai_config.json", self.config)
        self.book(title="/帮助")
        self.save.side_effect=TimeoutError()
        self.assertFalse(self.worker().cycle())
        self.save.side_effect=self.register
        self.notes["a"]["fileName"]="/余额"
        self.assertTrue(self.worker().cycle())
        self.assertFalse(self.store.outbox("note:a"))
        self.save.assert_called_once()
        self.provider.balance.assert_not_called()
        self.provider.answer.assert_not_called()

    def test_body_cannot_execute_settings_and_rename_targets_own_session(self):
        self.book(title="物理")
        self.provider.last_metadata={"page_question":"/关闭搜索"}
        self.assertTrue(self.worker().cycle())
        self.assertTrue(self.worker().config["web_search"])
        self.notes["a"]["fileName"]="/关闭搜索"
        self.assertTrue(self.worker().cycle())
        self.assertFalse(self.worker().config["web_search"])
        self.notes["a"]["fileName"]="/清空记忆"
        self.book("b","/状态")
        self.assertTrue(self.worker().cycle())
        self.assertTrue(self.worker().cycle())
        self.assertEqual(self.store.session(int(self.store.meta("session:note:a")))["context_epoch"],1)
        self.assertEqual(self.store.session(int(self.store.meta("session:note:b")))["context_epoch"],0)
        self.provider.answer.assert_called_once()


def response(text):
    return {"choices":[{"message":{"content":text}}]}


class TypedSearch(unittest.TestCase):
    def ask(self, replies, **config):
        self.p = DeepSeek("fake",dict(DEFAULTS,**config),lambda:True)
        self.p.request = Mock(side_effect=replies)
        return self.p.answer("只看新页",["https://example.invalid/p.png"],[],search="typed")

    def test_search_actual_text_not_title_and_keep_source(self):
        result=self.ask([response("键入：为什么天空是蓝色？"),
            {"results":[{"url":"https://example.invalid/s","title":"散射","snippet":"证据"}]},
            response("页内提问：天空为何蓝\n解释")],deepseek_base_url="https://api.deepseek.com/v1")
        self.assertIn("https://example.invalid/s",result)
        search=self.p.request.call_args_list[1]
        self.assertEqual(search.args,("/tools/search",{"query":"为什么天空是蓝色？","count":5}))
        self.assertIn("证据",self.p.request.call_args.args[1]["messages"][-1]["content"][0]["text"])
        self.assertEqual(self.p.last_metadata["page_question"],"天空为何蓝")

    def test_handwriting_and_disabled_do_not_search(self):
        self.ask([response("其他"),response("回答")])
        self.assertEqual(self.p.request.call_count,2)
        self.assertTrue(all(c.args[0].endswith("completions") for c in self.p.request.call_args_list))
        self.ask([response("回答")],web_search=False)
        self.p.request.assert_called_once()

    def test_fallback_accepts_explicit_request_or_formatted_transcript(self):
        for value in ("请联网搜索月食", "**键入：**月食", "「键入：」月食", "页内提问：月食"):
            self.ask([response(value), {"results":[]}, response("回答")])
            self.assertEqual(self.p.request.call_args_list[1].args[0],"/v1/tools/search")
            self.assertEqual(self.p.last_metadata["search_status"], "empty")

    def test_failed_search_is_disclosed(self):
        text=self.ask([response("键入：天气"),ProviderError("network_error"),response("回答")])
        self.assertIn("未联网",text)

    def test_native_search_and_citations(self):
        self.ask([response("键入：天气"),response("回答")],provider="qwen")
        self.assertTrue(self.p.request.call_args.args[1]["enable_search"])
        self.assertTrue(self.p.request.call_args.args[1]["search_options"]["forced_search"])
        for kind,key in (("gemini","uri"),("openai","url")):
            ref={key:"https://example.invalid/s","title":"来源","type":"url_citation"}
            reply=({"candidates":[{"content":{"parts":[{"text":"回答"}]},
                                    "groundingMetadata":{"groundingChunks":[{"web":ref}]}}]} if kind=="gemini"
                   else {"output":[{"type":"message","content":[{"type":"output_text","text":"回答","annotations":[ref]}]}]})
            with patch.object(protocols,"jpeg",return_value="data"),patch.object(DeepSeek,"typed_query",return_value="天气"):
                self.assertIn("https://example.invalid/s",self.ask([reply],provider=kind))
            self.assertIn("tools",self.p.request.call_args.args[1])
