from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from finrag.news_stream import NewsStream


ORIGIN = datetime(2026, 12, 5, 9, 0, tzinfo=timezone.utc)


def story(number, **changes):
    minute = ORIGIN - timedelta(hours=1) + timedelta(minutes=number)
    return dict(dict(id=f"story-{number}", title=f"企业{number}披露财报",
                     published=minute.isoformat(), source="测试源", url=f"https://example.com/articles/{number}",
                     description="来源导语为已披露财务数据。后续信息见原文。"), **changes)


class NewsStreamTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "news.sqlite"
        self.now = ORIGIN

    def test_insert_deduplicates_and_pages_without_skips_across_restart(self):
        batches = iter([
            ([story(3), story(1), story(2), story(0, title="企业１ 披露财报！")], []),
            ([story(2), story(4), story(5), story(6), story(7, url="https://example.com/articles/2")], []),
        ])
        stream = NewsStream(self.path, fetcher=lambda: next(batches), clock=lambda: self.now)
        first = stream.poll_once()
        self.assertEqual([r["id"] for r in first["items"]], ["story-3", "story-2", "story-0"])
        self.assertEqual(first["items"][0]["summary"], "来源导语为已披露财务数据。")
        checkpoint = first["cursor"]
        self.now += timedelta(minutes=2)
        stream.poll_once()
        restored = NewsStream(self.path, fetcher=lambda: self.fail("snapshot must not fetch"), clock=lambda: self.now)
        a = restored.snapshot(after=checkpoint, limit=2)
        b = restored.snapshot(after=a["cursor"], limit=2)
        self.assertEqual([r["id"] for r in a["items"] + b["items"]], ["story-4", "story-5", "story-6"])
        self.assertTrue(a["has_more"])
        self.assertFalse(b["has_more"])
        self.assertEqual(restored.snapshot(after=b["cursor"])["items"], [])
        self.assertEqual(restored.snapshot(limit=1)["items"][0]["id"], "story-6")

    def test_partial_failure_recovers_and_retains_stored_items(self):
        waves = iter([
            ([story(1)], [dict(source="故障源", error="超时")]),
            ([story(2, source="故障源")], []),
        ])
        stream = NewsStream(self.path, fetcher=lambda: next(waves), clock=lambda: self.now)
        failed = stream.poll_once()
        self.assertEqual(failed["status"], "partial")
        self.assertEqual(failed["sources_failed"], [dict(source="故障源", error="超时")])
        self.now += timedelta(minutes=2)
        fixed = stream.poll_once()
        self.assertEqual(fixed["status"], "ok")
        self.assertEqual(fixed["sources_failed"], [])
        self.assertNotEqual(failed["last_fetch"], fixed["last_fetch"])
        self.assertEqual([r["source"] for r in fixed["items"]], ["故障源", "测试源"])

    def test_db_lease_prevents_simultaneous_fetch_and_keeps_schedule(self):
        claimed = Event()
        release = Event()
        self.addCleanup(release.set)

        def fetch():
            claimed.set()
            if not release.wait(2):
                raise RuntimeError("test timed out")
            return ([story(1)], [])

        a = NewsStream(self.path, fetcher=fetch, clock=lambda: self.now)
        b = NewsStream(self.path, fetcher=lambda: self.fail("second publisher request"), clock=lambda: self.now)
        with ThreadPoolExecutor(max_workers=1) as pool:
            first = pool.submit(a.poll_once)
            self.assertTrue(claimed.wait(2))
            second = b.poll_once()
            self.assertEqual(second["status"], "fetching")
            release.set()
            self.assertEqual(first.result(2)["status"], "ok")
        self.assertEqual(b.poll_once(force=False)["cursor"], 1)

    @patch("finrag.news_stream.MAX_ITEMS", 2)
    def test_retention_gap_keeps_highwater_and_remaining_rows(self):
        stream = NewsStream(self.path, fetcher=lambda: ([story(1), story(2), story(3)], []),
                            clock=lambda: self.now)
        stream.poll_once()
        page = stream.snapshot(after=0, limit=1)
        self.assertTrue(page["retention_gap"])
        self.assertTrue(page["has_more"])
        self.assertEqual(page["items"][0]["seq"], 2)
        self.assertEqual(stream.snapshot(after=page["cursor"])["cursor"], 3)
