import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from test_vps import Base, note
from Crypto.Signature import eddsa
from PIL import Image
from vps import edition
from vps.provider import DeepSeek
from vps.render import Renderer
from vps.rich import fetch, H
from vps.settings import DEFAULTS, load_config, update_config, atomic_json, ConfigError


class Features(unittest.TestCase):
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
