"""Exercise the local news polling worker without any HTTP or browser requests."""

import argparse
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
from xml.etree import ElementTree

from finrag.news_sources import Feed, parse_feed
from finrag.news_stream import NewsStream


ORIGIN = datetime(2030, 1, 2, 8, tzinfo=timezone.utc)
POLL_SECONDS = 0.2
WAIT_SECONDS = 8
HEALTHY = Feed("模拟财经源", "https://finance.example.org/feed.xml", ("finance.example.org",))
OFFLINE = Feed("模拟故障源", "https://market.example.org/feed.xml", ("market.example.org",))


def fixture_entries(feed, items):
    rss = ElementTree.Element("rss", version="2.0")
    channel = ElementTree.SubElement(rss, "channel")
    for path, title, age_minutes in items:
        entry = ElementTree.SubElement(channel, "item")
        fields = {
            "title": title,
            "link": f"https://{feed.article_hosts[0]}/{path}",
            "pubDate": format_datetime(ORIGIN - timedelta(minutes=age_minutes), usegmt=True),
            "description": "本条属于隔离验收的模拟数据。",
        }
        for name, value in fields.items():
            ElementTree.SubElement(entry, name).text = value
    return parse_feed(ElementTree.tostring(rss, encoding="utf-8"), feed)


def verify():
    start = monotonic()

    def clock():
        return ORIGIN + timedelta(seconds=monotonic() - start)

    initial = fixture_entries(HEALTHY, [("first", "模拟首条财经资讯", 6)])
    healthy_update = fixture_entries(HEALTHY, [("next", "模拟后续财经资讯", 2)])
    second_source = fixture_entries(OFFLINE, [("initial", "模拟另一来源资讯", 4)])
    first_poll, second_poll = Event(), Event()
    poll_times = []

    def fetcher():
        poll_times.append(monotonic())
        if len(poll_times) == 1:
            first_poll.set()
            return initial + second_source, []
        second_poll.set()
        return healthy_update + initial, [{"source": OFFLINE.source, "error": "模拟来源暂不可达"}]

    def must(condition, message):
        if not condition:
            raise AssertionError(message)

    with TemporaryDirectory(prefix="finrag-news-stream-") as folder:
        db = Path(folder) / "news.sqlite"
        stream = NewsStream(database=db, interval=POLL_SECONDS, fetcher=fetcher, clock=clock)
        stream.start()
        try:
            must(first_poll.wait(WAIT_SECONDS), "启动后未在浏览器请求前采集")
            must(second_poll.wait(WAIT_SECONDS), "无浏览器请求时没有自动续采")
        finally:
            stream.stop(timeout=WAIT_SECONDS)

        first_page = stream.snapshot(after=0, limit=2)
        must(first_page["has_more"], "首次增量页漏报后续消息")
        second_page = stream.snapshot(after=first_page["cursor"], limit=2)
        must(not second_page["has_more"], "续页异常")
        news = first_page["items"] + second_page["items"]
        sequences = [row["seq"] for row in news]
        expected_urls = {row["url"] for row in initial + healthy_update + second_source}
        must(len(news) == 3 and {row["url"] for row in news} == expected_urls,
             "重复条目、最新消息或故障前数据未正确保留")
        must(sequences == sorted(set(sequences)) and second_page["cursor"] == sequences[-1],
             "增量序号必须递增，游标指向已返回的最后一条")
        must(not stream.snapshot(after=second_page["cursor"], limit=2)["items"], "已读消息重复出现")
        must(second_page["status"] == "partial"
             and [err["source"] for err in second_page["sources_failed"]] == [OFFLINE.source],
             "部分故障状态未记录")

        def unexpected_fetch():
            raise AssertionError("读取历史数据时不应触发采集")

        reopened = NewsStream(database=db, interval=POLL_SECONDS, fetcher=unexpected_fetch, clock=clock)
        persisted = reopened.snapshot()
        must([row["url"] for row in persisted["items"]] ==
             [row["url"] for row in healthy_update + second_source + initial], "重开后记录缺失或排序异常")
        must(persisted["last_fetch"] == second_page["last_fetch"] and persisted["cursor"] == second_page["cursor"],
             "重开后采集时间或游标未保留")

    return {
        "source_input": "synthetic_rss",
        "browser_requests_before_polling": 0,
        "background_polls_observed": len(poll_times),
        "poll_interval_seconds": POLL_SECONDS,
        "unique_items": len(news),
        "persisted_items": len(persisted["items"]),
        "incremental_sequences": sequences,
        "one_source_failure_retained": True,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = json.dumps(verify(), ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(report + "\n", encoding="utf-8")
    print(report)
