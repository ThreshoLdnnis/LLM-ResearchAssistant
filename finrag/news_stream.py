"""Persistent, cursor-based polling for the local news stream."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
from math import isfinite
from pathlib import Path
import re
import sqlite3
from threading import Event, Lock, Thread
from urllib.parse import urlsplit
from uuid import uuid4

from .news import TOPICS, clean, iso
from .news_sources import FEEDS, fetch_news
from .store import LOCAL


NEWS_DB = LOCAL / "news-stream.sqlite"
MAX_ITEMS = 1800
RECENT = timedelta(hours=72)
RETENTION = timedelta(days=7)
CLOCK_SKEW = timedelta(minutes=10)

SCHEMA = """
CREATE TABLE IF NOT EXISTS news_items (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE, url TEXT NOT NULL UNIQUE,
    headline_key TEXT NOT NULL UNIQUE, title TEXT NOT NULL, description TEXT NOT NULL,
    source TEXT NOT NULL, published TEXT NOT NULL, fetched_at TEXT NOT NULL,
    summary TEXT NOT NULL, summary_kind TEXT NOT NULL, category TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS news_date ON news_items(published, seq);
CREATE TABLE IF NOT EXISTS news_poll (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
    lease TEXT, lease_until REAL NOT NULL DEFAULT 0, next_poll REAL NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'idle', last_fetch TEXT,
    sources_failed TEXT NOT NULL DEFAULT '[]', pruned_seq INTEGER NOT NULL DEFAULT 0
);
INSERT INTO news_poll(singleton) VALUES(1) ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS news_source_state (
    source TEXT PRIMARY KEY, status TEXT NOT NULL, error TEXT,
    last_poll TEXT NOT NULL, last_success TEXT
);
"""
ITEM_COLUMNS = "seq, id, title, description, url, source, published, summary, summary_kind, category, fetched_at"
NEWS_INSERT = """
INSERT INTO news_items(id,url,headline_key,title,description,source,published,fetched_at,summary,summary_kind,category)
SELECT :id,:url,:headline_key,:title,:description,:source,:published,:fetched_at,:summary,:summary_kind,:category
WHERE NOT EXISTS(SELECT 1 FROM news_items WHERE id=:id OR url=:url OR headline_key=:headline_key)
"""


def article_item(item, now):
    if not isinstance(item, dict):
        return None
    try:
        published = datetime.fromisoformat(item["published"])
        url = urlsplit(item["url"])
    except (KeyError, TypeError, ValueError):
        return None
    if (published.tzinfo is None or not now - RECENT <= published <= now + CLOCK_SKEW
            or url.scheme != "https" or not url.hostname or url.username is not None):
        return None
    if not all(isinstance(item.get(key), str) and item[key].strip() for key in ("id", "title", "url", "source")):
        return None
    title = " ".join(item["title"].split())[:220]
    headline_key = re.sub(r"[\W_]", "", clean(title))
    if not headline_key:
        return None
    lead = item.get("description")
    description = " ".join(lead.split())[:220] if isinstance(lead, str) else ""
    combined = clean(title + " " + description)
    category = next((label for label, pattern in TOPICS.items() if re.search(pattern, combined)), "其他要闻")
    summary = re.split(r"(?<=[。！？!?])\s*|(?<=\.)\s+(?=[A-Z])", description, maxsplit=1)[0][:160].strip()
    return dict(id=item["id"], title=title, headline_key=headline_key, description=description,
                url=item["url"], source=item["source"], category=category, published=iso(published),
                fetched_at=iso(now), summary=summary or title, summary_kind="feed_excerpt" if summary else "headline")


def poll_errors(errors):
    return [dict(source=row["source"], error=row["error"]) for row in errors
            if isinstance(row, dict) and isinstance(row.get("source"), str) and isinstance(row.get("error"), str)]


class NewsStream:
    """Poll the publisher feeds independently of browser connections."""

    def __init__(self, database=NEWS_DB, interval=120, fetcher=None, *, clock=None):
        if type(interval) not in (int, float) or not isfinite(interval) or interval <= 0:
            raise ValueError("刷新间隔须为正数。")
        self.database = Path(database)
        self.interval = interval
        self.fetcher = fetcher or fetch_news
        self.use_provider = fetcher is None
        self.expected_sources = {feed.source for feed in FEEDS.values()} if fetcher is None else set()
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self._stop = Event()
        self._thread = None
        self._lifecycle = Lock()
        self._schema_lock = Lock()
        self._initialized = False

    @contextmanager
    def _connection(self):
        self.database.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.database, timeout=8, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            with self._schema_lock:
                if not self._initialized:
                    db.executescript("BEGIN IMMEDIATE;\n" + SCHEMA + "\nCOMMIT;")
                    self._initialized = True
            yield db
        finally:
            db.close()

    def _claim(self, force):
        began = self.clock().timestamp()
        with self._connection() as db, db:
            db.execute("BEGIN IMMEDIATE")
            state = db.execute("SELECT lease_until,next_poll FROM news_poll").fetchone()
            if state["lease_until"] > began or not force and state["next_poll"] > began:
                return None
            token = uuid4().hex
            due = began + self.interval
            db.execute("UPDATE news_poll SET lease=?,lease_until=?,next_poll=?,status='fetching'",
                       (token, began + max(45, self.interval), due))
            return token

    def _store_poll(self, token, raw, errors, *, fetch_failed):
        now = self.clock()
        staged = [record for item in raw if (record := article_item(item, now))]
        if self.use_provider and staged:
            from .news_deepseek import BATCH_LIMIT, enrich_news
            candidates = []
            with self._connection() as db:
                for row in sorted(staged, key=lambda item: item["published"], reverse=True):
                    if not db.execute(
                        "SELECT 1 FROM news_items WHERE id=:id OR url=:url OR headline_key=:headline_key", row
                    ).fetchone() and not any(r["headline_key"] == row["headline_key"] for r in candidates):
                        candidates.append(row)
                    if len(candidates) == BATCH_LIMIT:
                        break
            enrich_news(candidates)
        staged.sort(key=lambda row: (row["published"], row["id"]))
        with self._connection() as db, db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT lease FROM news_poll").fetchone()[0] != token:
                return
            prior_sources = {row[0] for row in db.execute("SELECT source FROM news_source_state")}
            observed = {row["source"] for row in raw if isinstance(row, dict) and isinstance(row.get("source"), str)}
            if fetch_failed:
                errors = [dict(source=source, error="订阅读取失败，将在下个周期重试。")
                          for source in sorted(self.expected_sources or prior_sources or {"公开订阅"})]
            error_by_source = {row["source"]: row["error"] for row in errors}
            sources = self.expected_sources | observed | error_by_source.keys()
            timestamp = iso(now)
            for source in sorted(sources):
                error = error_by_source.get(source)
                db.execute(
                    """INSERT INTO news_source_state(source,status,error,last_poll,last_success) VALUES(?,?,?,?,?)
                    ON CONFLICT(source) DO UPDATE SET status=excluded.status,error=excluded.error,
                    last_poll=excluded.last_poll,last_success=COALESCE(excluded.last_success,news_source_state.last_success)""",
                    (source, "error" if error else "ok", error, timestamp, None if error else timestamp),
                )
            db.executemany(NEWS_INSERT, staged)
            removed = db.execute(
                """DELETE FROM news_items WHERE published < ? OR seq IN
                (SELECT seq FROM news_items ORDER BY seq DESC LIMIT -1 OFFSET ?) RETURNING seq""",
                (iso(now - RETENTION), MAX_ITEMS),
            ).fetchall()
            pruned = max((row["seq"] for row in removed), default=0)
            status = "partial" if errors and observed else "error" if errors else "ok"
            db.execute(
                """UPDATE news_poll SET lease=NULL,lease_until=0,status=?,last_fetch=?,sources_failed=?,
                   pruned_seq=MAX(pruned_seq,?)""",
                (status, timestamp, json.dumps(errors, ensure_ascii=False), pruned),
            )

    def poll_once(self, force=True):
        token = self._claim(force)
        if token is not None:
            try:
                raw, errors = self.fetcher()
                raw = list(raw)
                errors = poll_errors(errors)
                failed = False
            except Exception:
                # A broken publisher or transport is recorded and retried on schedule.
                raw, errors, failed = [], [], True
            self._store_poll(token, raw, errors, fetch_failed=failed)
        return self.snapshot()

    def published_between(self, start, end):
        with self._connection() as db:
            return [dict(row) for row in db.execute(
                f"SELECT {ITEM_COLUMNS} FROM news_items WHERE published BETWEEN ? AND ? "
                "ORDER BY published DESC, seq DESC", (iso(start), iso(end)))]

    def snapshot(self, after=None, limit=30):
        if after is not None and (type(after) is not int or not 0 <= after <= 2**63 - 1):
            raise ValueError("新闻游标须为非负整数。")
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("新闻条数须为 1 到 100。")
        now = self.clock()
        with self._connection() as db, db:
            db.execute("BEGIN")
            state = db.execute("SELECT * FROM news_poll").fetchone()
            counter = db.execute("SELECT seq FROM sqlite_sequence WHERE name='news_items'").fetchone()
            highwater = counter["seq"] if counter else 0
            rows = []
            if after is None:
                rows = db.execute(
                    f"SELECT {ITEM_COLUMNS} FROM news_items WHERE published >= ? ORDER BY published DESC,seq DESC LIMIT ?",
                    (iso(now - RECENT), limit),
                ).fetchall()
            elif after <= highwater:
                rows = db.execute(
                    f"SELECT {ITEM_COLUMNS} FROM news_items WHERE seq>? ORDER BY seq LIMIT ?",
                    (after, limit + 1),
                ).fetchall()
            source_status = db.execute("SELECT * FROM news_source_state ORDER BY source").fetchall()
        has_more = len(rows) > limit
        rows = rows[:limit]
        cursor = rows[-1]["seq"] if has_more else highwater
        pending = state["next_poll"]
        status = state["status"]
        if status == "fetching" and state["lease_until"] <= now.timestamp():
            status = "error"
        return dict(items=[dict(row) for row in rows], cursor=cursor, status=status,
                    last_fetch=state["last_fetch"], sources_failed=json.loads(state["sources_failed"]),
                    next_poll=iso(datetime.fromtimestamp(pending, timezone.utc)) if pending else None,
                    source_status=[dict(row) for row in source_status], has_more=has_more,
                    retention_gap=after is not None and (after < state["pruned_seq"] or after > highwater))

    def _run(self):
        while not self._stop.is_set():
            try:
                state = self.poll_once(force=False)
                pending = state["next_poll"]
                if state["status"] == "fetching" or not pending:
                    delay = min(3, self.interval)
                else:
                    # Use the internal schedule precision even when an API timestamp displays seconds.
                    with self._connection() as db:
                        due = db.execute("SELECT next_poll FROM news_poll").fetchone()[0]
                    delay = max(0.05, due - self.clock().timestamp())
            except sqlite3.Error:
                delay = min(3, self.interval)
            self._stop.wait(delay)

    def start(self):
        with self._lifecycle:
            if not self._thread or not self._thread.is_alive():
                self._stop.clear()
                self._thread = Thread(target=self._run, name="finrag-news", daemon=True)
                self._thread.start()
        return self

    def stop(self, timeout=3):
        with self._lifecycle:
            self._stop.set()
            if self._thread:
                self._thread.join(timeout)


NEWS_STREAM = NewsStream()
