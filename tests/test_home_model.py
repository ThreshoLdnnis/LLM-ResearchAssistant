import json
import os
import unittest
from unittest.mock import Mock, patch

from finrag import web
from finrag.search import Chunk, Search


class HomeModelTests(unittest.TestCase):
    def test_home_selection_reaches_deepseek_and_saves_pdf_evidence(self):
        engine = Search([Chunk("sample", 3, 1, "年报", "公司销售渠道包括直营网点和经销商。")])
        response = Mock()
        response.json.return_value = {"choices": [{"message": {"content": json.dumps({
            "claims": [{"answer": "公司通过直营网点和经销商销售。", "evidence": 1}]
        })}}]}
        with (
            patch.dict(os.environ, {"DEEPSEEK_API_KEY": "sk-home-test-only"}, clear=True),
            patch.object(web, "documents", return_value=[]),
            patch.object(web, "save_run", return_value={"id": "run"}) as save,
            patch("finrag.library.engine", return_value=engine),
            patch("finrag.answer.requests.post", return_value=response) as post,
            web.app.test_client() as client,
        ):
            home = client.get("/").get_data(as_text=True)
            self.assertIn("DeepSeek 投研", home)
            self.assertIn("DeepSeek 对话", home)
            self.assertNotIn("sk-home-test-only", home)
            form = {"question": "公司销售渠道有哪些？", "mode": "bm25"}
            self.assertEqual(client.post("/ask", data=dict(form, answer_mode="source")).status_code, 303)
            post.assert_not_called()
            self.assertEqual(client.post("/ask", data=dict(form, answer_mode="model")).status_code, 303)
            post.assert_called_once()
            self.assertEqual(post.call_args.args[0], "https://api.deepseek.com/chat/completions")
            saved = save.call_args.args[1]
            self.assertEqual(saved["generation"], "deepseek-flash")
            self.assertEqual(saved["claims"][0]["page"], 3)

    def test_original_checkbox_remains_supported(self):
        with (
            patch.object(web, "documents", return_value=[]),
            patch.object(web, "query_library", return_value={}) as query,
            patch.object(web, "save_run", return_value={"id": "run"}),
            web.app.test_client() as client,
        ):
            client.post("/ask", data={"question": "研究问题", "generate": "on"})
            self.assertIs(query.call_args.args[2], True)
