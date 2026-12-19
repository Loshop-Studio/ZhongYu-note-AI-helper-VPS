import unittest
from unittest.mock import Mock, patch
import test_vps  # Adds app to the module path.
from vps import protocols
from vps.catalog import PROVIDERS
from vps.provider import DeepSeek, ProviderError
from vps.settings import DEFAULTS, validate


class Providers(unittest.TestCase):
    def test_minimax_model_and_endpoint(self):
        config=dict(DEFAULTS, provider="minimax", model="MiniMax H3", deepseek_base_url="https://api.minimax.cn")
        client=DeepSeek("test-key",config,Mock(return_value=True))
        client.opener.open=Mock()
        with self.assertRaisesRegex(ProviderError,"unsupported_model"):
            client.answer("问题",[],[])
        client.opener.open.assert_not_called()
        client.reserve.assert_not_called()
        config["model"]="MiniMax-M4"
        client.opener.open.return_value.__enter__=Mock()
        client.opener.open.return_value.__exit__=Mock(return_value=False)
        client.opener.open.return_value.__enter__.return_value.read.return_value=b'{"base_resp":{"status_code":1004,"status_msg":"private"}}'
        for url in ("https://api.minimax.cn", "https://api.minimax.io/v1/chat/completions",
                    "https://api.minimaxi.com/v1"):
            config["deepseek_base_url"]=url
            with self.assertRaisesRegex(ProviderError,"^minimax_1004$") as error:
                client.answer("问题",[],[])
            self.assertTrue(error.exception.permanent)
            req=client.opener.open.call_args.args[0]
            self.assertEqual(req.full_url,url.split("/v1")[0]+"/v1/chat/completions")
            self.assertEqual(req.get_header("Authorization"),"Bearer test-key")

    @patch("vps.protocols.jpeg", return_value="IMAGE")
    def test_every_protocol_preserves_system_history_vision_and_hides_reasoning(self, jpeg):
        responses = {
            "chat":{"choices":[{"message":{"content":"ANSWER","reasoning_content":"SECRET"}}]},
            "messages":{"content":[{"type":"thinking","thinking":"SECRET"},{"type":"text","text":"ANSWER"}]},
            "generateContent":{"candidates":[{"content":{"parts":[{"thought":True,"text":"SECRET"},{"text":"ANSWER"}]}}]},
            "responses":{"output":[{"type":"reasoning","text":"SECRET"},
                                   {"type":"message","content":[{"type":"output_text","text":"ANSWER"}]}]},
        }
        for name,(_,base,_,wire,_) in PROVIDERS.items():
            with self.subTest(provider=name):
                cfg=validate(dict(DEFAULTS,provider=name,deepseek_base_url=base or "https://example.org",
                                  model="test-id",system_prompt="SYSTEM"))
                model=DeepSeek("test",cfg,lambda:True)
                model.request=Mock(return_value=responses[wire])
                answer=model.answer("QUESTION",["https://test.invalid/page.png"],
                                    [{"role":"user","content":"BEFORE"},{"role":"assistant","content":"REPLY"}])
                self.assertEqual(answer,"ANSWER")
                path,body=model.request.call_args.args
                for marker in ("SYSTEM","BEFORE","REPLY","QUESTION","plot"):
                    self.assertIn(marker,str(body))
                if wire=="responses":
                    self.assertFalse(body["store"])
                    self.assertEqual(path,"/responses")
                if name=="claude":
                    self.assertEqual(path,"/messages")
                    self.assertEqual(body["system"],"SYSTEM")
                if name=="gemini":
                    self.assertEqual(path,"/models/test-id:generateContent")
                    self.assertEqual(body["contents"][1]["role"],"model")
                if wire!="chat" or name in ("kimi","mimo"):
                    self.assertIn("IMAGE",str(body))

    def test_native_keys_and_image_origin(self):
        for name,header in [("gemini","x-goog-api-key"),("claude","x-api-key"),("mimo","api-key")]:
            h=protocols.headers(name,"secret")
            self.assertEqual(h[header],"secret")
            self.assertNotIn("Authorization",h)
        for url in ["https://127.0.0.1/img","http://test.aliyuncs.com.example.org/file"]:
            with self.assertRaises(ValueError):protocols.jpeg(url)

    def test_model_discovery_and_path_validation(self):
        model=DeepSeek("test-key",dict(DEFAULTS,provider="gemini",model="../path"),lambda:False)
        model.request=Mock(return_value={"models":[{"name":"models/flash","supportedGenerationMethods":["generateContent"]},
                                                  {"name":"models/embed","supportedGenerationMethods":["embedContent"]}]})
        self.assertEqual(model.models(),["flash"])
        self.assertFalse(model.request.call_args.kwargs["billed"])
        with self.assertRaises(ProviderError):model.answer("x",[],[])
        self.assertEqual(model.request.call_count,1)
