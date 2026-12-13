import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from test_vps import Base, note
from Crypto.Signature import eddsa
from PIL import Image
from vps import edition
from vps.channel import Channel, PageSnapshot
from vps.provider import DeepSeek
from vps.render import Renderer
from vps.rich import fetch, H
from vps.settings import DEFAULTS, load_config, update_config, atomic_json, ConfigError


class Features(unittest.TestCase):
    def test_auto_image_skips_and_failure(self):
        from vps.illustration import illustrate,search
        mark="\n[[配图:Earth]]"
        with patch("vps.illustration.search",side_effect=TimeoutError) as lookup:
            for text,enabled in (("正文",False),("~~~plot",True),("![图](url)",True)):
                self.assertEqual(illustrate(text+mark,enabled),(text,None))
            lookup.assert_not_called()
            self.assertEqual(illustrate("正文"+mark+mark,True),("正文",None))
            lookup.assert_called_once_with("Earth")
        for query in ("a@example.org","password abc","earth 123456","https://example.org"):
            self.assertEqual(search(query),[])

    def test_offline_grant_and_locked_overrides(self):
        key = eddsa.import_private_key(bytes(range(32)))
        with tempfile.TemporaryDirectory() as path, patch.object(
                edition, 'PUBLIC', key.public_key().export_key(format='raw').hex()):
            atomic_json(Path(path)/"ai_config.json", dict(daily_use_limit=35, system_prompt="original"))
            for k,v in edition.FIXED.items():
                self.assertEqual(load_config(path)[k],v)
                with self.assertRaises(ConfigError):
                    update_config(path,{k:"changed"})
            update_config(path,dict(model='another'))
            code = edition.request(path)['code']
            sig = eddsa.new(key,'rfc8032').sign(edition.message(code)).hex()
            with self.assertRaises(ConfigError):
                edition.request(path,'ff'*64)
            self.assertTrue(edition.request(path,sig)['developer'])
            self.assertFalse(edition.valid("ZY1-"+"0"*32,sig))
            self.assertEqual(load_config(path)['daily_use_limit'],35)
            self.assertEqual(load_config(path)['system_prompt'],'original')

    def test_rich_pages_keep_math_and_images_within_bounds(self):
        r = Renderer(dict(DEFAULTS,reply_images=True))
        with patch("vps.rich.fetch",return_value=Image.new("RGBA",(800,700))) as get:
            pages=r.paginate("# 标题\n\n**重点** $x^2$ 与 " + r"\(\sqrt{2}\)" +
                             "\n\n![说明](https://upload.wikimedia.org/a.png)\n\n" +
                             (r"$$\frac{a+b}{\sqrt{2}}$$"+"\n")*12)
        self.assertEqual(get.call_count,1)
        self.assertGreater(len(pages),1)
        self.assertEqual(sum(k=="png" for p in pages for row in p for k,v in row['runs']),15)
        with tempfile.TemporaryDirectory() as d:
            for p in pages:
                self.assertLessEqual(sum(row['height'] for row in p),H)
                r.render(p,Path(d)/'page.png')

    def test_chinese_math_renders_as_distinct_glyphs_and_complete_fractions(self):
        from vps.rich import formula
        r = Renderer(DEFAULTS)
        for char in ("水","空"):
            im = formula(r"\text{" +char+"}",False,r.regular)
            self.assertIsNotNone(im.getchannel("A").getbbox())
        self.assertNotEqual(formula("水",False,r.regular).tobytes(),formula("空",False,r.regular).tobytes())
        text = (r"\[\frac{\sin i}{\sin r}=\frac{n_{\text{水}}}{n_{\text{空}}}=\frac{v_{\text{空}}}{v_{\text{水}}}\]"
                r"即 \(n_1\sin i=n_2\sin r\)。因为 \(n_{\text{水}}>n_{\text{空}}\)，所以 \(r<i\)。"
                r"$$\frac{\text{路程}}{\text{时间}}$$")
        runs = [run for page in r.paginate(text) for row in page for run in row["runs"]]
        self.assertEqual(sum(style=="png" for style,value in runs),5)
        self.assertFalse(any(style=="code" for style,value in runs))
        with self.assertRaises(ValueError):
            formula(r"\href{水}{空}",False,r.regular)

    def test_plot_expression_bounds_and_pagination(self):
        from vps.plot import expression,sample,plot
        self.assertEqual(expression("x^2+2*x")(3),15)
        self.assertIsNone(sample(expression("1/x"),0))
        self.assertIsNone(sample(expression("ln(x)"),-1))
        for unsafe in ("x.real", "__import__('os')", "open('a')", "x[1]", "x if 1 else 2"):
            with self.assertRaises(ValueError): expression(unsafe)
        renderer = Renderer(DEFAULTS)
        data = '{"functions":["x^2","sin(x)","1/x","ln(x)"],"x":[-3,3]}'
        pages = renderer.paginate("解释\n~~~plot\n"+data+"\n~~~\n后文")
        self.assertTrue(any(k=="png" for p in pages for row in p for k,v in row["runs"]))
        self.assertTrue(all(sum(row["height"] for row in p)<=H for p in pages))

    def test_emphasis_before_chinese_and_line_end_punctuation(self):
        renderer=Renderer(DEFAULTS)
        rows=[row for page in renderer.paginate("**易错点：**两条线\n"+"字"*40+"。") for row in page]
        self.assertIn(["accent","易错点："],rows[0]["runs"])
        self.assertNotEqual(rows[-1]["runs"],[["normal","。"]])

    def test_remote_images_identify_the_client(self):
        import io
        raw=io.BytesIO()
        Image.new('RGB',(32,24)).save(raw,'PNG')
        with patch('socket.gethostbyname',return_value='1.1.1.1'), patch('http.client.HTTPSConnection') as cls:
            conn=cls.return_value
            conn.getresponse.return_value.status=200
            conn.getresponse.return_value.read.return_value=raw.getvalue()
            self.assertEqual(fetch('https://upload.wikimedia.org/x.png',['upload.wikimedia.org']).size,(32,24))
            self.assertIn('ZhongYuNoteAI/',conn.request.call_args.kwargs['headers']['User-Agent'])

    def test_image_host_and_private_ip_rejected(self):
        for url in ("http://example.org/img","https://127.0.0.1/img","https://other.org/img"):
            with self.assertRaises(ValueError):
                fetch(url,["127.0.0.1","example.org"])

    def test_compatible_endpoints_and_vision(self):
        for kind in ("qwen","siliconflow","compatible"):
            model=DeepSeek("offline",dict(DEFAULTS,provider=kind),lambda:True)
            model.request=Mock(return_value={"choices":[{"message":{"content":"回答"}}]})
            model.answer("问题",["https://example.org/img"],[])
            path,body=model.request.call_args.args
            self.assertEqual(path,"/chat/completions")
            self.assertNotIn("thinking",body)
            self.assertIn("手写",body["messages"][-1]["content"][0]["text"])


class Folders(Base):
    def test_new_folders_after_initial_scan_are_independent_after_restart(self):
        update_config(self.data,dict(ignore_existing_on_first_run=True))
        self.channel.resolve=lambda config:"inbox"
        folders={"inbox":[]}
        self.channel.children=folders.__getitem__
        self.channel.rename_folder=Mock()
        self.worker().cycle()
        for i in ("a","b"):
            folders["inbox"].append(dict(fileId=i,type=0,fileName="新建"))
            folders[i]=[note(i)]
            self.provider.answer.return_value="主题：知识"+i+"\n回答"+i
            self.worker().cycle()
            self.assertEqual(self.provider.answer.call_args.args[2],[])
        folders["a"].append(note("follow"))
        self.worker().cycle()
        self.assertEqual(self.channel.rename_folder.call_count,2)
        self.assertEqual(self.provider.answer.call_args.args[2][-1]["content"],"回答a")
        self.assertNotEqual(self.store.meta("session:a"),self.store.meta("session:b"))
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM daily_uses").fetchone()[0],3)

    def test_root_is_silent_and_latest_means_newest_folder_not_last_question(self):
        folders = {"root":[note(99),note(88,"/状态"),
                           dict(fileId="b",type=0,createTime="2026-12-05"),
                           dict(fileId="a",type=0,createTime="2026-12-02")],
                   "b":[],"a":[]}
        self.channel.children=folders.__getitem__
        self.store.discover("root",[note(99)],False)
        task=self.store.pending("root",1)[0]
        self.store.ready(task,[["old reply"]])
        self.worker().cycle()
        self.assertEqual(self.channel.uploads,[])
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM daily_uses").fetchone()[0],0)
        folders["a"].append(note(3))
        self.worker().cycle()
        self.assertEqual(self.store.current_folder_session()["id"],int(self.store.meta("session:b")))
        self.assertEqual(self.store.get_exchange(1)["session_id"],int(self.store.meta("session:a")))
        folders["root"]=[folders["root"][-1]]
        self.worker().cycle()
        self.assertEqual(self.store.current_folder_session()["id"],int(self.store.meta("session:a")))


class QuestionTitles(Base):
    def setUp(self):
        super().setUp()
        self.item=dict(note(4,"新建笔记（2）"),version=1,parentId="inbox",shared=False)
        self.channel.notes=[self.item]
        self.channel.urls=["https://example.invalid/screenshot.png"]
        self.provider.answer.return_value="提问标题：为什么会发生折射\n折射是……"
        self.lose_ack=False
        def rename(folder,original,title):
            self.item.update(fileName=title,version=2,updateTime="2")
            if self.lose_ack:raise TimeoutError()
            return dict(self.item)
        self.channel.rename_question=Mock(side_effect=rename)

    def test_existing_default_session_gets_a_name_only_on_the_next_question(self):
        update_config(self.data, dict(ignore_existing_on_first_run=True))
        folder = dict(fileId="inbox", type=0, fileName="新建文件夹（2）")
        old = dict(note(3, "新建笔记"), parentId="inbox")
        notes = [old]
        self.channel.children = {"root": [folder], "inbox": notes}.__getitem__
        self.channel.rename_folder = Mock(return_value="你好")
        self.worker().cycle()
        # Simulate an already initialized session from the previous worker.
        with self.store.db:
            self.store.db.execute("DELETE FROM meta WHERE key='rename:inbox'")
        self.restart()
        self.worker().cycle()
        self.channel.rename_folder.assert_not_called()
        self.channel.rename_question.assert_not_called()
        self.provider.answer.assert_not_called()
        notes.append(self.item)
        self.provider.answer.return_value = "**提问标题：** 你好\n请提出学习问题。"
        self.worker().cycle()
        self.restart()
        self.worker().cycle()
        self.assertIn("问候", self.provider.answer.call_args[0][0])
        self.channel.rename_folder.assert_called_once_with("root", "inbox", "新建文件夹（2）", "你好")
        self.channel.rename_question.assert_called_once_with("inbox", self.item, "你好")
        self.assertEqual(old["fileName"], "新建笔记")
        self.assertEqual(self.store.current_folder_session()["title"], "你好")
        self.assertEqual([name for name, _ in self.channel.uploads], ["AI回复-你好"])
        self.provider.answer.assert_called_once()

    def test_manual_folder_name_is_preserved_even_for_a_new_session(self):
        folders = {"root": [], "inbox": self.channel.notes}
        self.channel.children = folders.__getitem__
        self.channel.rename_folder = Mock()
        self.worker().cycle()
        folders["root"].append(dict(fileId="inbox", type=0, fileName="我整理的光学"))
        self.worker().cycle()
        self.channel.rename_folder.assert_not_called()
        self.channel.rename_question.assert_called_once()

    def test_blank_page_does_not_use_up_folder_naming(self):
        folder = dict(fileId="inbox", type=0, fileName="新建文件夹")
        notes = [dict(note(1, "新建笔记"), parentId="inbox")]
        self.channel.children = {"root": [folder], "inbox": notes}.__getitem__
        self.channel.rename_folder = Mock(return_value="光的折射")
        self.provider.answer.return_value = "页面空白，请补充问题。"
        self.worker().cycle()
        self.channel.rename_folder.assert_not_called()
        self.channel.rename_question.assert_not_called()
        notes.append(self.item)
        self.provider.answer.return_value = "提问标题：光的折射\n解释"
        self.worker().cycle()
        self.channel.rename_folder.assert_called_once_with("root", "inbox", "新建文件夹", "光的折射")
        self.channel.rename_question.assert_called_once_with("inbox", self.item, "光的折射")

    def test_transcript_without_typed_evidence_names_reply_only(self):
        self.provider.answer.return_value = "折射是……"
        self.provider.last_metadata = {"page_question": "光为什么会折射"}
        self.worker().cycle()
        self.assertEqual(self.channel.uploads[0][0], "AI回复-光为什么会折射")
        self.channel.rename_question.assert_not_called()

    def test_inserted_image_uses_topic_for_note_even_when_preview_wins(self):
        source = Channel.__new__(Channel)
        source.cli = Mock()
        source.cli.get_resources.return_value = [
            dict(resourceType=2, pageIndex=0, ossImageUrl=self.channel.urls[0]),
            dict(resourceType=0, pageIndex=0, ossImageUrl="https://example.invalid/photo.png"),
            dict(resourceType=1, pageIndex=0, ossImageUrl="https://example.invalid/data.mdb"),
        ]
        self.channel.page_snapshot = source.page_snapshot
        self.provider.answer.return_value = "主题：光路图分析\n先看入射角。"
        self.worker().cycle()
        self.restart()
        self.worker().cycle()
        self.assertEqual(self.provider.answer.call_args[0][1], self.channel.urls)
        self.provider.answer.assert_called_once()
        self.channel.rename_question.assert_called_once_with("inbox", self.item, "光路图分析")
        self.assertEqual(self.item["fileName"], "光路图分析")
        self.assertEqual([name for name, _ in self.channel.uploads], ["AI回复-光路图分析"])
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM daily_uses").fetchone()[0], 1)

    def test_image_changed_before_rename_is_preserved(self):
        self.channel.page_snapshot = Mock(side_effect=[
            PageSnapshot(self.channel.urls, "before", True),
            PageSnapshot(self.channel.urls, "after", True),
        ])
        self.provider.answer.return_value = "主题：光的反射\n说明"
        self.worker().cycle()
        self.channel.rename_question.assert_not_called()

    def test_only_inserted_images_on_selected_pages_enable_naming(self):
        channel = Channel.__new__(Channel)
        channel.cli = Mock()
        photo = dict(resourceType="0", pageIndex=1, ossImageUrl="https://example.invalid/figure.jpg")
        preview = dict(resourceType=2, pageIndex=0, ossImageUrl=self.channel.urls[0])
        channel.cli.get_resources.return_value = [
            preview, photo, dict(photo, pageIndex=0, wasDeleted=True),
            dict(photo, pageIndex=0, ossImageUrl="https://example.invalid/data.bin"),
        ]
        self.assertFalse(channel.page_snapshot("n", 1).has_inserted_image)
        self.assertTrue(channel.page_snapshot("n", 2).has_inserted_image)
        channel.cli.get_resources.return_value = [photo]
        self.assertTrue(channel.page_snapshot("n", 1).has_inserted_image)

    def test_rename_once_lost_response_and_restart_then_body_edit(self):
        self.lose_ack=True
        self.worker().cycle()
        self.restart()
        self.worker().cycle()
        self.channel.rename_question.assert_called_once()
        self.assertEqual([title for title,_ in self.channel.uploads],["AI回复-为什么会发生折射"])
        self.assertIn("折射是……",self.channel.uploads[0][1])
        self.assertEqual(self.store.get_exchange(1)["question"],self.item["fileName"])
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM daily_uses").fetchone()[0],1)
        self.item["version"]=3
        self.worker().cycle()
        self.assertEqual(len(self.channel.uploads),1)  # metadata-only sync
        self.item["version"]=4
        self.channel.page_snapshot=lambda *_:PageSnapshot(self.channel.urls,"new body fingerprint")
        self.worker().cycle()
        self.assertEqual(len(self.channel.uploads),2)

    def test_user_rename_or_edit_wins(self):
        def answer(*args,**kwargs):
            self.item.update(version=2)
            return "提问标题：折射现象\n回答"
        self.provider.answer.side_effect=answer
        self.worker().cycle()
        self.channel.rename_question.assert_not_called()

    def test_no_rename_without_clear_typed_question(self):
        for i,label in enumerate(("主题：手写内容","提问标题：空白","看不清","提问标题：未命名笔记")):
            self.item["version"]=i
            self.provider.answer.return_value=label+"\n说明"
            self.worker().cycle()
        self.item["fileName"]="笔记里的折射现象"
        self.provider.answer.return_value="提问标题：折射\n说明"
        self.worker().cycle()
        self.channel.rename_question.assert_not_called()

    def test_source_index_preserves_resources_and_location(self):
        c=Channel.__new__(Channel)
        c.cli=Mock()
        original=dict(self.item,fileUrl="original-url")
        updated=dict(original,fileName="折射",version=2)
        c.children=Mock(return_value=[updated])
        with patch("zy_upload._write_index") as write:
            self.assertEqual(c.rename_question("inbox",original,"折射"),updated)
            write.assert_called_once_with(c.cli,dict(fileId="n4",fileUrl="original-url",
                                          parentId="inbox",type="12",fileName="折射"))
