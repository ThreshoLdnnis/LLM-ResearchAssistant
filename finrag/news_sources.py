"""Read headlines and short excerpts from a fixed list of published HTTPS feeds."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
from html.parser import HTMLParser
import re
from time import monotonic
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit
from xml.etree import ElementTree

import requests


@dataclass(frozen=True)
class Feed:
    source: str
    url: str
    article_hosts: tuple[str, ...]


FEEDS = {
    "36kr": Feed("36氪快讯", "https://www.36kr.com/feed-newsflash", ("36kr.com", "www.36kr.com")),
    "chinanews": Feed("中新网财经", "https://www.chinanews.com.cn/rss/finance.xml", ("chinanews.com.cn", "www.chinanews.com.cn")),
    "hkex": Feed("香港交易所", "https://www.hkex.com.hk/Services/RSS-Feeds/News-Releases?sc_lang=zh-HK",
                 ("www.hkex.com.hk", "hkex.com.hk")),
    "bbc-business": Feed("BBC Business", "https://feeds.bbci.co.uk/news/business/rss.xml",
                         ("www.bbc.co.uk", "www.bbc.com", "bbc.co.uk", "bbc.com")),
    "federal-reserve": Feed("美联储", "https://www.federalreserve.gov/feeds/press_all.xml",
                            ("www.federalreserve.gov", "federalreserve.gov")),
}
MAX_BYTES = 1024 * 1024
MAX_ENTRIES = 80
MAX_TITLE = 220
MAX_EXCERPT = 220
TIMEOUT = (4, 6)
MAX_SECONDS = 12


class PlainText(HTMLParser):
    skip_tags = {"script", "style", "template"}
    blocks = {"p", "li", "br", "div", "h1", "h2", "h3", "h4"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = []

    def handle_starttag(self, tag, attrs):
        if tag in self.skip_tags:
            self.hidden.append(tag)
        elif tag in self.blocks and not self.hidden:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if self.hidden and self.hidden[-1] == tag:
            self.hidden.pop()
        elif tag in self.blocks and not self.hidden:
            self.parts.append(" ")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def plain_text(value, limit):
    parser = PlainText()
    parser.feed(value or "")
    parser.close()
    text = " ".join("".join(parser.parts).split())
    if len(text) > limit:
        return text[:limit - 1].rstrip() + "…"
    return text


def tag_name(tag):
    return tag.rsplit("}", 1)[-1]


def field(element, names):
    for name in names:
        selected = next((child for child in element if tag_name(child.tag) == name), None)
        if selected is not None:
            value = selected.text or ""
            value += "".join(ElementTree.tostring(child, encoding="unicode") for child in selected)
            if value.strip():
                return value, name
    return "", None


def utc_timestamp(text):
    supplied = text.strip()
    if not supplied or len(supplied) > 100:
        return None
    try:
        parsed = parsedate_to_datetime(supplied)
    except (ValueError, TypeError):
        # Some RSS providers use ISO offsets with spaces before the offset.
        source = re.sub(r"\s+(?=[+-]\d{2}:?\d{2}$)", "", supplied)
        try:
            parsed = datetime.fromisoformat(source)
        except ValueError:
            return None
    if parsed.tzinfo is None:
        return None
    try:
        return parsed.astimezone(timezone.utc).isoformat(timespec="seconds")
    except (OverflowError, ValueError):
        return None


def normalized_link(entry, feed):
    for child in entry:
        if tag_name(child.tag) != "link" or child.get("rel", "alternate") != "alternate":
            continue
        value = (child.get("href") or child.text or "").strip()
        if not value:
            continue
        if len(value) > 1400 or any(char.isspace() for char in value):
            continue
        url = urlsplit(urljoin(feed.url, value))
        if url.scheme != "https" or url.netloc not in feed.article_hosts or not url.path:
            continue
        query = [(k, v) for k, v in parse_qsl(url.query, keep_blank_values=True)
                 if not k.lower().startswith(("utm_", "at_")) and (k.lower(), v.lower()) != ("f", "rss")]
        return urlunsplit((url.scheme, url.netloc, url.path, urlencode(query), ""))
    return None


def feed_entries(payload):
    if len(payload) > MAX_BYTES:
        raise ValueError("订阅响应超过大小上限。")
    declarations = payload.replace(b"\x00", b"").upper()
    if b"<!DOCTYPE" in declarations or b"<!ENTITY" in declarations:
        raise ValueError("订阅含有不支持的 XML 声明。")
    root = ElementTree.fromstring(payload)
    root_tag = tag_name(root.tag)
    if root_tag not in ("rss", "RDF", "feed"):
        raise ValueError("订阅未返回 RSS 或 Atom。")
    if root_tag == "rss" and not any(tag_name(child.tag) == "channel" for child in root):
        raise ValueError("RSS 缺少频道信息。")
    entry_type = "entry" if root_tag == "feed" else "item"
    return [entry for entry in root.iter() if tag_name(entry.tag) == entry_type][:MAX_ENTRIES]


def parse_feed(payload, feed):
    entries = feed_entries(payload)
    items = []
    for entry in entries:
        title = plain_text(field(entry, ("title",))[0], MAX_TITLE)
        raw_time, time_basis = field(entry, ("pubDate", "published", "date", "updated"))
        published = utc_timestamp(raw_time)
        try:
            url = normalized_link(entry, feed)
        except ValueError:
            continue
        if not (title and url and published):
            continue
        description = plain_text(field(entry, ("summary", "description"))[0], MAX_EXCERPT)
        items.append(dict(id=sha256(url.encode("utf-8")).hexdigest()[:24], title=title, description=description,
                          url=url, source=feed.source, published=published,
                          description_kind="feed_excerpt", time_basis=time_basis))
    if entries and not items:
        raise ValueError("订阅条目缺少可核实的标题、链接或发布时间。")
    return items


def fetch_payload(feed):
    start = monotonic()
    with requests.get(feed.url, stream=True, timeout=TIMEOUT, allow_redirects=False,
                      headers={"Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml"}) as response:
        if response.status_code != 200:
            raise ValueError(f"订阅返回 HTTP {response.status_code}。")
        payload = bytearray()
        for block in response.iter_content(32768):
            payload.extend(block)
            if len(payload) > MAX_BYTES:
                raise ValueError("订阅响应超过大小上限。")
            if monotonic() - start > MAX_SECONDS:
                raise ValueError("订阅读取超时。")
    return bytes(payload)


def fetch_one(feed):
    return parse_feed(fetch_payload(feed), feed)


def fetch_news(feeds=None):
    """Fetch configured feeds in parallel and return usable entries plus source failures."""
    keys = tuple(FEEDS) if feeds is None else ((feeds,) if isinstance(feeds, str) else tuple(feeds))
    selected, errors = {}, []
    for key in keys:
        if isinstance(key, str) and key in FEEDS:
            selected[key] = FEEDS[key]
        else:
            errors.append(dict(source="订阅配置", error="请求的订阅不在来源清单。"))
    if not selected:
        return [], errors
    articles = {}
    with ThreadPoolExecutor(max_workers=len(selected)) as executor:
        pending = [(feed, executor.submit(fetch_one, feed)) for feed in selected.values()]
        for feed, work in pending:
            try:
                for article in work.result():
                    articles.setdefault(article["id"], article)
            except requests.RequestException:
                errors.append(dict(source=feed.source, error="订阅连接中断或超时。"))
            except ElementTree.ParseError:
                errors.append(dict(source=feed.source, error="订阅返回内容无法解析。"))
            except ValueError as exc:
                errors.append(dict(source=feed.source, error=str(exc)))
    return sorted(articles.values(), key=lambda item: (item["published"], item["id"]), reverse=True), errors
