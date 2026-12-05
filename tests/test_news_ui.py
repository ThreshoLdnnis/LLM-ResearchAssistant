import unittest

from flask import render_template

from finrag.web import app


class NewsPageTests(unittest.TestCase):
    def render(self, **state):
        context = dict(screen="news_search", docs=[], samples={}, news=None, topic="", hours=72, generate=False)
        return render_template("index.html", **(context | state))

    def test_sidebar_and_form_work_without_retrieved_news(self):
        with app.test_request_context("/news/search"):
            html = self.render()
        self.assertIn('href="/news" aria-current="page">', html)
        self.assertIn('method="post" action="/news/search"', html)
        self.assertIn('value="72" selected', html)
        self.assertIn('name="generate" type="checkbox"', html)
        self.assertNotIn('id="news-results-heading"', html)

    def test_summary_anchors_resolve_to_displayed_sources(self):
        items = [
            dict(id="one", title="官方报道", source="来源甲", published="2026-12-05T10:00:00+00:00",
                 description="<script>alert(1)</script>", url="https://example.org/news"),
            dict(id="two", title="第二条报道", source="来源甲", url="javascript:alert(2)"),
        ]
        news = dict(status="ok", items=items, sources=["来源甲"], fetched_at="2026-12-05T10:01:00+00:00",
                    sources_failed=[dict(source="来源乙", error="连接超时")],
                    summary_mode="model", summary=[dict(text="带来源的要点", evidence_ids=["two", "unknown", "two"])])
        with app.test_request_context("/news"):
            html = self.render(news=news, topic="市场", hours=24, generate=True)
        self.assertIn("模型摘要", html)
        self.assertIn('id="news-article-2"', html)
        self.assertEqual(html.count('href="#news-article-2"'), 1)
        self.assertNotIn('href="#news-article-1"', html)
        self.assertNotIn('href="#news-article-3"', html)
        self.assertIn('href="https://example.org/news" target="_blank" rel="noopener noreferrer"', html)
        self.assertNotIn('href="javascript:', html)
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("2026-12-05 10:00:00 UTC", html)
        self.assertIn("来源乙", html)
        self.assertIn('value="24" selected', html)
        self.assertIn('value="市场"', html)
        self.assertIn('type="checkbox" checked', html)

    def test_no_sources_and_no_matches_have_distinct_messages(self):
        with app.test_request_context("/news"):
            unavailable = self.render(news=dict(status="unavailable", items=[], sources=[], summary=[]))
            empty = self.render(news=dict(status="empty", items=[], sources=["来源甲"], summary=[]))
        self.assertIn("本次查询未能取得资讯源。", unavailable)
        self.assertIn("所选时间范围内没有匹配的报道。", empty)

    def test_live_screen_renders_newest_first_and_retains_manual_search(self):
        live = dict(
            status="ok", cursor=6, last_fetch="2026-12-05T10:01:00+00:00", sources_failed=[],
            items=[
                dict(seq=4, title="旧消息", source="来源甲", url="javascript:alert(1)"),
                dict(seq=6, title="新消息", source="来源乙", url="https://example.org/news",
                     published="2026-12-05T10:00:00+00:00", summary="报道摘编", summary_kind="deepseek"),
            ],
        )
        with app.test_request_context("/news"):
            html = self.render(screen="news", live=live)
        self.assertIn('data-poll-url="/api/news/live" data-cursor="6"', html)
        self.assertIn('href="/news/search"', html)
        self.assertIn('href="/settings/deepseek"', html)
        self.assertIn('src="/static/news_stream.js"', html)
        self.assertLess(html.index('data-seq="6"'), html.index('data-seq="4"'))
        self.assertIn("报道摘编", html)
        self.assertIn("DeepSeek 摘要", html)
        self.assertIn('href="https://example.org/news"', html)
        self.assertNotIn('href="javascript:', html)
