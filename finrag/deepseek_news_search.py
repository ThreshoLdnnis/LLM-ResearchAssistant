"""Retrieve dated public results using DeepSeek's structured Search API."""

from datetime import timedelta
from hashlib import sha256
from urllib.parse import urlsplit

import requests

from .chat_news_query import SHANGHAI
from .news_sources import MAX_EXCERPT, MAX_TITLE, plain_text, utc_timestamp
from .provider import DEEPSEEK_URL, resolve_provider


def fetch_deepseek_news(topic, start, end):
    try:
        provider = resolve_provider()
    except ValueError:
        return [], []
    if provider.kind != "deepseek" or not provider.api_key:
        return [], []

    first = start.astimezone(SHANGHAI).date() - timedelta(days=1)
    last = end.astimezone(SHANGHAI).date() + timedelta(days=1)
    query = f"{(topic or '要闻')[:88]} after:{first} before:{last}"
    try:
        response = requests.post(f"{DEEPSEEK_URL}/v1/tools/search", **provider.request_options,
                                 timeout=(4, 10), json={"query": query, "count": 15})
        if response.status_code != 200:
            return [], [{"source": "DeepSeek 搜索", "error": f"HTTP {response.status_code}"}]
        raw = response.json()["results"]
        if not isinstance(raw, list):
            raise ValueError("缺少搜索结果列表")
    except (requests.RequestException, KeyError, TypeError, ValueError):
        return [], [{"source": "DeepSeek 搜索", "error": "无法读取搜索结果"}]

    results = []
    for row in raw[:15]:
        if not isinstance(row, dict):
            continue
        url, date = row.get("url"), row.get("date")
        if not isinstance(url, str) or not 1 <= len(url) <= 1400 or any(c.isspace() for c in url):
            continue
        try:
            target = urlsplit(url)
        except ValueError:
            continue
        if target.scheme != "https" or not target.hostname or target.username is not None:
            continue
        published = utc_timestamp(date) if isinstance(date, str) else None
        title = plain_text(row["title"], MAX_TITLE) if isinstance(row.get("title"), str) else ""
        if not (published and title):
            continue
        name = row.get("site_name")
        description = row.get("snippet")
        results.append(dict(id=sha256(url.encode()).hexdigest()[:24], url=url, published=published,
                            title=title, source=plain_text(name, 80) if isinstance(name, str) and name.strip()
                            else target.hostname, description=plain_text(description, MAX_EXCERPT)
                            if isinstance(description, str) else "", time_basis="search_date"))
    return results, []
