"""Use dated public evidence for a news question submitted through chat."""

from datetime import datetime
import sqlite3
from time import perf_counter

import requests

from .chat_news_query import SHANGHAI
from .deepseek_news_search import fetch_deepseek_news
from .news import model_summary, select_items_between
from .news_stream import NEWS_STREAM
from .news_topic_source import fetch_topic_news


def chat_news(query):
    began = perf_counter()
    fresh, failures = fetch_deepseek_news(query.topic, query.start, query.end)
    try:
        cached = NEWS_STREAM.published_between(query.start, query.end)
    except sqlite3.Error:
        cached = []
        failures = [*failures, {"source": "本地新闻流"}]
    items, _ = select_items_between(
        [*cached, *fresh], query.topic, query.start, query.end, 10,
    )
    if not items:
        extra, errors = fetch_topic_news(query.topic or "要闻", query.start, query.end)
        failures.extend(errors)
        items, _ = select_items_between(extra, query.topic, query.start, query.end, 10)
    sources = [dict(title=row["title"], url=row["url"], source=row["source"],
                    published=local_timestamp(datetime.fromisoformat(row["published"])),
                    summary=row.get("description") or "", link_kind=row.get("link_kind")) for row in items]
    context = dict(start=local_timestamp(query.start), end=local_timestamp(query.end),
                   topic=query.topic, sources=sources)
    if failures:
        unavailable = "、".join(dict.fromkeys(failure["source"] for failure in failures))
        context["error"] = f"本次未能读取以下来源：{unavailable}。"

    generation = "新闻检索"
    if not items:
        answer = ("这段时间内没有检索到能核对主题和发布时间的报道。"
                  "可补充一个公司或产品名，或在更长时间范围内重试。")
    else:
        indexes = {row["id"]: index for index, row in enumerate(items, start=1)}
        points = []
        if any(row.get("description") for row in items):
            try:
                points = model_summary(items, query.topic, date_range=[context["start"], context["end"]])
                generation = "引用摘要"
            except (requests.RequestException, KeyError, IndexError, TypeError, AttributeError, ValueError):
                pass
        if not points:
            points = [dict(text=source_excerpt(row), evidence_ids=[row["id"]]) for row in items[:4]]
            generation = "来源摘录"
        lines = []
        for point in points:
            citations = " ".join(f"[{indexes[source_id]}]" for source_id in point["evidence_ids"])
            lines.append(f"• {point['text']} {citations}")
        prefix = "根据检索到的公开报道摘要：" if generation == "引用摘要" else "以下为检索到的报道标题与可用的导语摘录："
        answer = prefix + "\n\n" + "\n\n".join(lines)

    return dict(status="chat_answered", chat_answer=answer, news_context=context, claims=[], hits=[],
                generation=generation, usage=None, api_cost_usd=None, rejected_claims=0,
                latency_ms=round((perf_counter() - began) * 1000, 2))


def local_timestamp(moment):
    return moment.astimezone(SHANGHAI).isoformat(timespec="seconds")


def source_excerpt(row):
    title = row["title"]
    description = (row.get("description") or "").lstrip("# ").removeprefix(title).strip()
    if not description:
        return title
    return f"{title}｜{description}"
