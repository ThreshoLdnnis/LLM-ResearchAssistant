"""Find topic-matched headlines in Google's public, Chinese-language RSS search."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import re
from unicodedata import normalize
from urllib.parse import urlencode, urlsplit
from xml.etree import ElementTree

import requests

from .news_sources import (
    Feed, MAX_TITLE, feed_entries, fetch_payload, field, normalized_link, plain_text, utc_timestamp,
)


SEARCH_URL = "https://news.google.com/rss/search"
DISCOVERY_SOURCE = "Google 新闻"
ARTICLE_PATH = re.compile(r"/rss/articles/[A-Za-z0-9_-]+={0,2}")


def search_feed(topic, start, end):
    if not isinstance(topic, str):
        raise ValueError("主题须为文本。")
    cleaned = " ".join(re.sub(r"[^\w\s.+/-]", " ", normalize("NFKC", topic)).split())
    if not cleaned or len(cleaned) > 120:
        raise ValueError("主题须为 1 至 120 个字符。")
    if (not isinstance(start, datetime) or not isinstance(end, datetime)
            or start.utcoffset() is None or end.utcoffset() is None or start >= end):
        raise ValueError("请选择有效的含时区时间范围。")
    # Provider bounds use dates. Search with an extra UTC day on either side,
    # then apply the caller's exact time window to each publication.
    before = (end.astimezone(timezone.utc) + timedelta(days=1)).date()
    after = (start.astimezone(timezone.utc) - timedelta(days=1)).date()
    query = urlencode(dict(q=f"{cleaned} after:{after} before:{before}", hl="zh-CN", gl="CN", ceid="CN:zh-Hans"))
    return Feed(DISCOVERY_SOURCE, f"{SEARCH_URL}?{query}", ("news.google.com",))


def parse_topic_feed(payload, feed, start, end):
    entries = feed_entries(payload)
    headlines = {}
    valid_entries = 0
    for entry in entries:
        publisher = plain_text(field(entry, ("source",))[0], 120)
        title = plain_text(field(entry, ("title",))[0], MAX_TITLE)
        published = utc_timestamp(field(entry, ("pubDate",))[0])
        try:
            url = normalized_link(entry, feed)
        except ValueError:
            continue
        if not (publisher and title and published and url and ARTICLE_PATH.fullmatch(urlsplit(url).path)):
            continue
        valid_entries += 1
        if not start <= datetime.fromisoformat(published) <= end:
            continue
        headline = title.removesuffix(f" - {publisher}").strip() or title
        identifier = sha256(url.encode("utf-8")).hexdigest()[:24]
        # Search results often include a linked cluster of headlines in the
        # description. The publisher headline is enough to cite honestly.
        headlines.setdefault(identifier, dict(
            id=identifier, title=headline, description="", url=url, source=publisher, published=published,
            description_kind="headline_only", time_basis="pubDate", link_kind="google_news",
            discovery_source=DISCOVERY_SOURCE,
        ))
    if entries and not valid_entries:
        raise ValueError("主题订阅条目缺少可核实的标题、发布机构、链接或发布时间。")
    return sorted(headlines.values(), key=lambda row: (row["published"], row["id"]), reverse=True)


def fetch_topic_news(topic, start, end):
    """Return topical public RSS headlines and source errors for a UTC-comparable window."""
    try:
        feed = search_feed(topic, start, end)
        payload = fetch_payload(feed)
        return parse_topic_feed(payload, feed, start, end), []
    except requests.RequestException:
        error = "主题订阅连接中断或超时。"
    except ElementTree.ParseError:
        error = "主题订阅返回内容无法解析。"
    except (ValueError, OverflowError) as exc:
        error = str(exc)
    return [], [dict(source=DISCOVERY_SOURCE, error=error)]
