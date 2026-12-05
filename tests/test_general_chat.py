from datetime import datetime, timezone
import unittest
from unittest.mock import Mock, patch

import requests

from finrag import web
from finrag.chat import chat
from finrag.chat_news_query import parse_news_query
from finrag.deepseek_news_search import fetch_deepseek_news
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

    @patch("finrag.chat_news.fetch_topic_news")
    @patch("finrag.chat_news.model_summary")
    @patch("finrag.chat_news.NEWS_STREAM.published_between", return_value=[])
    @patch("finrag.chat_news.fetch_deepseek_news")
    @patch("finrag.chat.parse_news_query")
    def test_weekly_chat_uses_only_related_current_sources(self, parse, fetch, cached, summarize, fallback):
        end = datetime(2026, 12, 5, 10, tzinfo=timezone.utc)
        parse.return_value = query = parse_news_query("具身智能本周情况", now=end)
        start = datetime(2026, 11, 29, 16, tzinfo=timezone.utc)
        self.assertEqual((query.topic, query.start, query.end), ("具身智能", start, end))
        sample = dict(id="current", title="具身智能开发者大会举办", description="大会公布了比赛安排。",
                      source="测试发布者", published="2026-12-02T04:00:00+00:00",
                      url="https://example.org/robotics")
        fetch.return_value = ([sample, dict(sample, id="old", published="2026-11-28T10:00:00+00:00"),
                               dict(sample, id="future", published="2026-12-05T11:00:00+00:00"),
                               dict(sample, id="wrong", title="水产市场行情", description="价格下调。")], [])
        summarize.return_value = [{"text": "开发者大会公布比赛安排。", "evidence_ids": ["current"]}]

        result = chat("具身智能本周情况")

        fetch.assert_called_once_with("具身智能", start, end)
        cached.assert_called_once_with(start, end)
        fallback.assert_not_called()
        self.assertEqual([row["id"] for row in summarize.call_args.args[0]], ["current"])
        self.assertIn("开发者大会公布比赛安排。 [1]", result["chat_answer"])
        self.assertEqual(result["news_context"]["start"], "2026-11-30T00:00:00+08:00")
        self.assertEqual([row["url"] for row in result["news_context"]["sources"]], [sample["url"]])
        self.assertIsNone(parse_news_query("本周怎么学 Python", now=end))

    @patch("finrag.chat_news.model_summary")
    @patch("finrag.chat_news.fetch_topic_news", return_value=([], []))
    @patch("finrag.chat_news.NEWS_STREAM.published_between", return_value=[])
    @patch("finrag.chat_news.fetch_deepseek_news", return_value=([], [{"source": "DeepSeek 搜索"}]))
    def test_news_without_evidence_explains_the_gap(self, fetch, cached, fallback, summarize):
        result = chat("具身智能本周情况")
        self.assertIn("没有检索到", result["chat_answer"])
        self.assertIn("DeepSeek 搜索", result["news_context"]["error"])
        self.assertEqual(result["news_context"]["sources"], [])
        fallback.assert_called_once()
        summarize.assert_not_called()

    @patch("finrag.deepseek_news_search.requests.post")
    @patch("finrag.deepseek_news_search.resolve_provider")
    def test_search_requires_dated_sources_and_refuses_redirects(self, provider, post):
        provider.return_value = Provider("https://api.deepseek.com", "deepseek-flash", "deepseek", "sk-unit-test")
        sample = dict(title="<b>具身智能</b>", url="https://example.org/robotics", site_name="测试发布者",
                      date="2026-12-02T04:00:00+00:00", snippet="<p>导语</p>")
        post.return_value = Mock(status_code=200, json=lambda: {"results": [
            sample, dict(sample, date=None), dict(sample, url="https://example.test@bad.test/news"),
        ]})
        query = parse_news_query("具身智能本周情况", now=datetime(2026, 12, 5, 10, tzinfo=timezone.utc))
        items, errors = fetch_deepseek_news(query.topic, query.start, query.end)
        self.assertEqual(errors, [])
        self.assertEqual([(r["title"], r["description"], r["url"]) for r in items],
                         [("具身智能", "导语", "https://example.org/robotics")])
        self.assertEqual(post.call_args.args[0], "https://api.deepseek.com/v1/tools/search")
        self.assertFalse(post.call_args.kwargs["allow_redirects"])
