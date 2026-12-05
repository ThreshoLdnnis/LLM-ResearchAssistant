import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from finrag.agent.runner import model_plan
from finrag.answer import ask
from finrag.news import model_summary
from finrag.provider import DEEPSEEK_URL, LOCAL_URL, resolve_provider, save_deepseek_key
from finrag.search import Chunk


TEST_TOKEN = "sk-unit-test-only"


class ProviderTests(unittest.TestCase):
    def test_legacy_defaults_and_explicit_endpoint_stay_compatible(self):
        with patch.dict(os.environ, {}, clear=True), TemporaryDirectory() as folder:
            key_path = Path(folder) / "key"
            provider = resolve_provider(key_path)
            self.assertEqual((provider.base_url, provider.model, provider.kind), (LOCAL_URL, "local", "compatible"))
            self.assertEqual(provider.headers, {})
            self.assertEqual(provider.payload_options(json_schema={"name": "test"}),
                             {"response_format": {"type": "json_schema", "json_schema": {"name": "test"}}})
            save_deepseek_key(TEST_TOKEN, key_path)
            settings = {"FINRAG_BASE_URL": "https://gateway.example.org/v1/", "FINRAG_MODEL": "existing",
                        "FINRAG_API_KEY": "gateway-test-token", "FINRAG_JSON_MODE": "object"}
            with patch.dict(os.environ, settings):
                provider = resolve_provider(key_path)
            self.assertEqual(provider.chat_url, "https://gateway.example.org/v1/chat/completions")
            self.assertEqual(provider.model, "existing")
            self.assertEqual(provider.headers, {"Authorization": "Bearer gateway-test-token"})
            self.assertEqual(provider.payload_options(json_schema={"name": "test"}), {"response_format": {"type": "json_object"}})

    def test_deepseek_key_storage_rotation_and_env_precedence(self):
        with TemporaryDirectory() as folder, patch.dict(os.environ, {}, clear=True):
            path = Path(folder) / "data" / "key"
            save_deepseek_key(TEST_TOKEN, path)
            provider = resolve_provider(path)
            self.assertEqual((provider.base_url, provider.model, provider.kind), (DEEPSEEK_URL, "deepseek-flash", "deepseek"))
            self.assertEqual(provider.headers, {"Authorization": "Bearer " + TEST_TOKEN})
            self.assertNotIn(TEST_TOKEN, repr(provider))
            self.assertFalse(provider.request_options["allow_redirects"])
            self.assertEqual(provider.payload_options(), {"reasoning_effort": "none"})
            self.assertEqual(provider.payload_options(json_schema={"name": "test"}), {
                "reasoning_effort": "none", "response_format": {"type": "json_object"},
            })
            save_deepseek_key("sk-rotated-test", path)
            self.assertEqual(resolve_provider(path).api_key, "sk-rotated-test")
            original = path.read_bytes()
            with self.assertRaisesRegex(ValueError, "格式无效"):
                save_deepseek_key("not\r\nvalid", path)
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(list(path.parent.iterdir()), [path])
            with patch.dict(os.environ, {"DEEPSEEK_API_KEY": TEST_TOKEN, "DEEPSEEK_MODEL": "deepseek-v4-pro"}):
                provider = resolve_provider(path)
                self.assertEqual((provider.model, provider.api_key), ("deepseek-v4-pro", TEST_TOKEN))

    def test_missing_explicit_key_and_no_share_with_compatible_url(self):
        with TemporaryDirectory() as folder:
            key_path = Path(folder) / "key"
            with patch.dict(os.environ, {"FINRAG_PROVIDER": "deepseek"}, clear=True):
                with self.assertRaisesRegex(ValueError, "尚未配置"):
                    resolve_provider(key_path)
            with patch.dict(os.environ, {"FINRAG_BASE_URL": "https://api.deepseek.com.example.org",
                                         "DEEPSEEK_API_KEY": TEST_TOKEN}, clear=True):
                self.assertEqual(resolve_provider(key_path).headers, {})
            with patch.dict(os.environ, {"FINRAG_BASE_URL": DEEPSEEK_URL + "/v1", "FINRAG_API_KEY": TEST_TOKEN,
                                         "FINRAG_MODEL": "deepseek-v4-pro"}, clear=True):
                provider = resolve_provider(key_path)
                self.assertEqual(provider.kind, "deepseek")
                self.assertEqual(provider.chat_url, DEEPSEEK_URL + "/v1/chat/completions")
                self.assertEqual(provider.model, "deepseek-v4-pro")

    def test_qa_and_news_use_json_object_with_deepseek(self):
        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": TEST_TOKEN}, clear=True):
            engine = Mock()
            engine.rank.return_value = [Chunk("sample", 1, 1, "样例报告", "销售额 25 元。")]
            response = Mock()
            response.json.return_value = {"choices": [{"message": {"content":
                json.dumps({"claims": [{"answer": "销售额 25 元", "evidence": 1}]})}}]}
            with patch("finrag.answer.requests.post", return_value=response) as post:
                result = ask(engine, "销售额是多少？", generate=True)
                self.assertEqual(result["status"], "answered")
                self.assertEqual(result["claims"][0]["page"], 1)
                self.assertEqual(post.call_args.args[0], DEEPSEEK_URL + "/chat/completions")
                self.assertEqual(post.call_args.kwargs["json"]["response_format"], {"type": "json_object"})
                self.assertIn("JSON", post.call_args.kwargs["json"]["messages"][0]["content"])
            item = {"id": "feed-example", "title": "统计增长 25%", "description": "本期营业额增长 25%。"}
            response.json.return_value = {"choices": [{"message": {"content": json.dumps({
                "summary": [{"text": "营业额增长 25%。", "evidence_ids": ["feed-example"]}],
            })}}]}
            with patch("finrag.news.requests.post", return_value=response) as post:
                self.assertEqual(model_summary([item], "")[0]["evidence_ids"], ["feed-example"])
                self.assertEqual(post.call_args.kwargs["json"]["model"], "deepseek-flash")
                self.assertEqual(post.call_args.kwargs["json"]["reasoning_effort"], "none")
                self.assertEqual(post.call_args.kwargs["json"]["response_format"], {"type": "json_object"})

    def test_agent_round_trip_uses_non_thinking_tool_calls(self):
        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": TEST_TOKEN}, clear=True):
            call = {"id": "tool-example", "type": "function", "function": {
                "name": "list_documents", "arguments": "{}",
            }}
            first, final = Mock(), Mock()
            first.json.return_value = {"choices": [{"message": {"tool_calls": [call]}}]}
            final.json.return_value = {"choices": [{"message": {"content": "已查找。"}}]}
            session = Mock(receipts=[])
            session.call.return_value = {"status": "ok"}
            with patch("finrag.agent.runner.requests.post", side_effect=[first, final]) as post:
                self.assertEqual(model_plan(session, "查询资料", []), "已查找。")
            session.call.assert_called_once_with("list_documents", {})
            payload = post.call_args.kwargs["json"]
            self.assertEqual(payload["reasoning_effort"], "none")
            self.assertEqual(payload["messages"][-1]["tool_call_id"], "tool-example")
            self.assertNotIn("response_format", payload)
