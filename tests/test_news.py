from datetime import datetime, timezone
import json
import unittest
from unittest.mock import Mock, patch

from finrag.news import model_summary, news_digest


NOW = datetime(2026, 12, 5, 12, tzinfo=timezone.utc)


def article(article_id, title, lead, published="2026-12-05T07:00:00Z"):
    return dict(id=article_id, title=title, description=lead, source="试验源",
                published=published, url=f"https://news.example.com/{article_id}")


class NewsTests(unittest.TestCase):
    @patch("finrag.news.fetch_news")
    def test_filter_deduplicate_and_use_bilingual_topics(self, fetch):
        fetch.return_value = ([
            article("x", "Federal Reserve sets interest rates", "The Fed sets its interest rate at 4%."),
            article("y", "Federal Reserve sets interest rates", "Duplicate headline."),
            article("z", "美联储利率政策", "这是一条陈旧信息。", "2026-12-01T21:00:00Z"),
            article("future", "美联储宣布加息", "未来时间的内容。", "2026-12-15T21:00:00Z"),
            article("unrelated", "农产品市场价格变化", "无关主题。"),
        ], [{"source": "第二来源", "error": "暂时无法读取"}])
        digest = news_digest("美联储 利率", 24, now=NOW)
        self.assertEqual([r["id"] for r in digest["items"]], ["x"])
        self.assertEqual(digest["summary"][0]["evidence_ids"], ["x"])
        self.assertEqual(digest["input_basis"], "publisher_feed")
        self.assertEqual(digest["sources_failed"][0]["source"], "第二来源")
        self.assertEqual(news_digest("芯片", 24, now=NOW)["status"], "empty")

    @patch("finrag.news.requests.post")
    @patch("finrag.news.fetch_news")
    def test_model_requires_valid_references_and_matching_numbers(self, fetch, post):
        fetch.return_value = ([article("x", "行业销量同比增长8%", "行业统计本期销量同比增长8%。")], [])
        response = Mock()
        post.return_value = response

        def set_response(text, ids):
            response.json.return_value = {"choices": [{"message": {"content":
                json.dumps({"summary": [{"text": text, "evidence_ids": ids}]})}}]}

        set_response("行业销量同比增长8%。", ["x"])
        self.assertEqual(news_digest(generate=True, now=NOW)["summary_mode"], "model")
        for bad_text, ids in (("销量增长80%。", ["x"]), ("销量增长8%。", ["invented"])):
            with self.subTest(ids=ids, text=bad_text):
                set_response(bad_text, ids)
                result = news_digest(generate=True, now=NOW)
                self.assertEqual(result["summary_mode"], "extractive")
                self.assertEqual(result["summary"][0]["evidence_ids"], ["x"])
                self.assertIn("model_message", result)

    @patch("finrag.news.fetch_news")
    def test_outage_and_validation(self, fetch):
        fetch.return_value = ([], [{"source": "试验源", "error": "超时"}])
        self.assertEqual(news_digest(now=NOW)["status"], "unavailable")
        with self.assertRaises(ValueError):
            news_digest(hours=1, now=NOW)

    @patch("finrag.news.requests.post")
    def test_topic_summary_keeps_supported_points_when_another_point_fails(self, post):
        rows = [article("a", "具身智能开发者大会发布计划", "大会发布了开源社区建设计划。")]
        post.return_value.json.return_value = {"choices": [{"message": {"content": json.dumps({
            "summary": [
                {"text": "2026年12月1日大会发布了开源社区建设计划。", "evidence_ids": ["a"]},
                {"text": "大会发布了开源社区建设计划。", "evidence_ids": ["a"]},
            ]
        })}}]}

        points = model_summary(rows, "具身智能", date_range=["2026-11-30", "2026-12-05"])

        self.assertEqual(points, [{"text": "大会发布了开源社区建设计划。", "evidence_ids": ["a"]}])

    @patch("finrag.news.fetch_news")
    def test_digest_keeps_distinct_topics_when_one_category_has_more_items(self, fetch):
        fetch.return_value = ([
            article("a", "股票公司公告", ""), article("b", "行业盈利数据", ""),
            article("c", "美联储利率决定", ""), article("d", "关税政策变化", ""),
        ], [])
        result = news_digest(limit=3, now=NOW)
        self.assertEqual(len(result["summary"]), 3)
        self.assertEqual({row["category"] for row in result["items"]}, {"宏观与利率", "股市与公司", "贸易与商品"})
