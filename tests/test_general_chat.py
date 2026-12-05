import unittest
from unittest.mock import Mock, patch

import requests

from finrag import web
from finrag.chat import chat
from finrag.provider import Provider


class GeneralChatTests(unittest.TestCase):
    @patch("finrag.chat.resolve_provider")
    @patch("finrag.chat.requests.post")
    def test_general_question_only_sends_user_text_and_uses_provider(self, post, provider):
        provider.return_value = Provider("https://api.deepseek.com", "deepseek-flash", "deepseek", "sk-unit-test")
        post.return_value = Mock(status_code=200, json=lambda: {
            "choices": [{"message": {"content": "彩虹由光的折射、反射和色散形成。"}}]
        })
        message = "彩虹为什么会有很多种颜色？"
        result = chat(message)
        self.assertEqual(result["status"], "chat_answered")
        self.assertEqual(result["hits"], [])
        call = post.call_args
        self.assertEqual(call.args[0], "https://api.deepseek.com/chat/completions")
        self.assertEqual(call.kwargs["json"]["messages"][-1], {"role": "user", "content": message})
        self.assertFalse(call.kwargs["allow_redirects"])
        post.side_effect = requests.Timeout
        with self.assertRaisesRegex(ValueError, "超时"):
            chat(message)

    @patch("finrag.web.query_library")
    @patch("finrag.web.chat")
    @patch("finrag.web.save_run", return_value={"id": "sample"})
    def test_explicit_chat_bypasses_pdf_even_if_a_document_was_selected(self, save, direct, research):
        direct.return_value = dict(status="chat_answered", chat_answer="一共有七种常见颜色。", claims=[], hits=[])
        with web.app.test_client() as client:
            result = client.post("/ask", data={"question": "你好", "mode": "bm25",
                                               "doc": "pdf-example", "answer_mode": "chat"})
        self.assertEqual(result.status_code, 303)
        research.assert_not_called()
        direct.assert_called_once_with("你好")
        self.assertEqual(save.call_args.args[2:], (None, "chat", True, []))
