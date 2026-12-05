import json
import unittest
from unittest.mock import Mock, patch

import requests

from finrag import web
from finrag.news_deepseek import enrich_news
from finrag.provider import Provider


class NewsDeepSeekTests(unittest.TestCase):
    @patch("finrag.news_deepseek.requests.post")
    @patch("finrag.news_deepseek.resolve_provider")
    def test_article_id_and_numbers_bound_the_model_summary(self, provider, post):
        provider.return_value = Provider("https://api.deepseek.com", "deepseek-flash", "deepseek", "sk-test")
        draft = {"items": [
            {"id": "known", "summary": "公司营收同比增长 8%。"},
            {"id": "other", "summary": "公司营收同比增长 80%。"},
        ]}
        post.return_value = Mock(status_code=200, json=lambda: {
            "choices": [{"message": {"content": json.dumps(draft)}}]
        })
        rows = [dict(id=i, title="公司业绩", description="营收同比增长 8%。",
                     summary="原文要点", summary_kind="feed_excerpt") for i in ("known", "other")]
        enrich_news(rows)
        self.assertEqual([r["summary_kind"] for r in rows], ["deepseek", "feed_excerpt"])
        self.assertEqual(post.call_args.args[0], "https://api.deepseek.com/chat/completions")
        post.side_effect = requests.Timeout
        enrich_news(rows)
        self.assertEqual(rows[1]["summary"], "原文要点")

    @patch("finrag.web.requests.get")
    @patch("finrag.web.save_deepseek_key")
    @patch("finrag.web.resolve_provider")
    def test_settings_validate_before_save_and_never_echo_key(self, provider, save, remote):
        provider.return_value = Provider("https://api.deepseek.com", "deepseek-flash", "deepseek", "sk-private")
        remote.return_value = Mock(status_code=200, json=lambda: {"data": [{"id": "deepseek-flash"}]})
        with patch.object(web, "documents", return_value=[]), web.app.test_client() as client:
            path = "/settings/deepseek"
            initial = client.get(path)
            self.assertEqual(initial.status_code, 200)
            self.assertNotIn("sk-private", initial.get_data(as_text=True))
            self.assertEqual(client.post(path, data={"key": "sk-private"}).status_code, 403)
            save.assert_not_called()
            allowed = client.post(path, data={"key": "sk-private", "csrf": web.DEEPSEEK_FORM_TOKEN})
            self.assertEqual(allowed.status_code, 200)
            self.assertNotIn("sk-private", allowed.get_data(as_text=True))
            save.assert_called_once_with("sk-private")
            self.assertFalse(remote.call_args.kwargs["allow_redirects"])
