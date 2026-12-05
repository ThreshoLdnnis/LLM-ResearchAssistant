import unittest
from unittest.mock import patch

from finrag.news_sources import FEEDS, Feed, fetch_news, parse_feed, utc_timestamp


TEST_FEED = Feed("测试", "https://news.example.org/rss.xml", ("news.example.org",))


class NewsSourcesTests(unittest.TestCase):
    def test_rss_normalizes_timestamps_plain_text_and_tracking_links(self):
        rss = """<rss><channel>
        <item><title>财经 &amp; 公告</title>
        <link>https://news.example.org/article?utm_source=rss&amp;id=7#headline</link>
        <pubDate>2026-12-05 17:14:37  +0800</pubDate>
        <description><![CDATA[<p>公告摘要。</p><script>ignore()</script><p>原文可查。</p>]]></description>
        <content>全文不采集</content></item>
        <item><title>外部链接</title><link>https://example.org.evil.test/news</link>
        <pubDate>Sat, 5 Dec 2026 17:14:37 +0800</pubDate></item>
        </channel></rss>"""
        entries = parse_feed(rss.encode(), TEST_FEED)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["published"], "2026-12-05T09:14:37+00:00")
        self.assertEqual(entries[0]["title"], "财经 & 公告")
        self.assertEqual(entries[0]["description"], "公告摘要。 原文可查。")
        self.assertEqual(entries[0]["url"], "https://news.example.org/article?id=7")
        self.assertNotIn("全文", str(entries))

    def test_atom_uses_true_publication_time_and_requires_timezone(self):
        atom = """<feed xmlns="http://www.w3.org/2005/Atom"><entry>
        <title>发行结果</title><link rel="self" href="/meta"/><link rel="alternate" href="/actual"/>
        <published>2026-12-05T09:15:37Z</published><updated>2026-12-05T10:15:37Z</updated>
        <summary>披露摘要。</summary></entry></feed>"""
        items = parse_feed(atom.encode(), TEST_FEED)
        self.assertEqual(items[0]["url"], "https://news.example.org/actual")
        self.assertEqual(items[0]["published"], "2026-12-05T09:15:37+00:00")
        self.assertIsNone(utc_timestamp("2026-12-05T09:15:37"))
        with self.assertRaises(ValueError):
            parse_feed(b"<!DOCTYPE rss><rss><channel/></rss>", TEST_FEED)

    @patch("finrag.news_sources.fetch_one")
    def test_single_feed_failure_preserves_other_results(self, fetch_one):
        successful = [dict(id="test1", published="2026-12-05T10:00:00+00:00")]
        fetch_one.side_effect = lambda feed: successful if feed == FEEDS["36kr"] else self.invalid_feed()
        rows, errors = fetch_news(("36kr", "hkex", "https://example.com/feed"))
        self.assertEqual(rows, successful)
        self.assertEqual(len(errors), 2)
        self.assertEqual({e["source"] for e in errors}, {"香港交易所", "订阅配置"})
        self.assertEqual(fetch_one.call_count, 2)

    @staticmethod
    def invalid_feed():
        raise ValueError("example feed failure")
