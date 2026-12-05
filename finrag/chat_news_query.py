"""Recognize bounded current-news questions in Chinese conversation."""

from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
import re
from unicodedata import normalize
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


try:
    SHANGHAI = ZoneInfo("Asia/Shanghai")
except ZoneInfoNotFoundError:
    # Windows installations may omit tzdata. The recent windows use modern UTC+8.
    SHANGHAI = timezone(timedelta(hours=8), "Asia/Shanghai")

RECENT_HOURS = 72
MAX_LOOKBACK_DAYS = 30
ROLLING = re.compile(r"(?:最近|过去|近)\s*(?P<number>\d+|[零〇一二两三四五六七八九十百千]+)\s*(?:个\s*)?(?P<unit>天|日|周|星期)")
CALENDAR = re.compile(r"上个?星期|本星期|这个星期|上个?礼拜|本礼拜|这礼拜|上周|本周|这周|今日|今天|昨日|昨天")
RECENT = re.compile(r"这几天|最近(?!邻)|最新|近期|近日|当前")
INTERVALS = {
    "今日": ("today", "今天"), "今天": ("today", "今天"),
    "昨日": ("yesterday", "昨天"), "昨天": ("yesterday", "昨天"),
    "本周": ("week", "本周"), "这周": ("week", "本周"),
    "本星期": ("week", "本周"), "这个星期": ("week", "本周"),
    "本礼拜": ("week", "本周"), "这礼拜": ("week", "本周"),
    "上周": ("last_week", "上周"), "上星期": ("last_week", "上周"),
    "上个星期": ("last_week", "上周"),
    "上礼拜": ("last_week", "上周"), "上个礼拜": ("last_week", "上周"),
}
DIGITS = {c: i for i, c in enumerate("零一二三四五六七八九")} | {"两": 2, "〇": 0}

NOT_NEWS = re.compile(
    r"(?:怎么|怎样|如何)(?:去)?(?:学(?:习)?|安装|配置|写|做|部署|运行|使用|设置|接入|复现|下载|更新|实现|申请)"
    r"|(?:帮我|请你|给我)(?:写|撰写|编写|生成|创作|改写|翻译|安排|制作)"
    r"|(?:写|创作|改写)一(?:段|篇|首|封)|(?:安装|配置|开发|入门|学习)教程|(?:代码|小说|故事|诗歌|脚本)怎么写"
)
VERSION = re.compile(r"版本号|(?:最新|当前|稳定|可用|官方)版本|版本(?:是多少|是哪一个|是什么|到多少)")
LEAD = re.compile(
    r"^(?:(?:再帮我|再请|请问|麻烦|请|能否|可以|帮我|给我|我想要|我想|想了解|想知道|给我看看|"
    r"查(?:询|一下|(?=\s))|搜(?:索|一下|(?=\s))|找(?:找|一下|(?=\s))|看看|看一下|了解(?:一下)?|"
    r"介绍(?:一下)?|梳理(?:一下)?|总结(?:一下)?|概括(?:一下)?|汇总(?:一下)?|说说)\s*)+"
)
NEWS_WORD = r"财经新闻|金融资讯|新闻摘要|新闻要点|新闻动态|热点新闻|新闻|资讯|要闻|报道|快讯|热点|消息|动态|动向"
STATE_WORD = r"发展情况|行业情况|目前情况|行业进展|发展进展|近期进展|情况|进展|近况|行情|走势|表现|变化"
SUFFIX = re.compile(
    r"^(?P<topic>[^，,。；;！？!?\n]{0,90}?)"
    r"\s*(?:(?:行业|产业|领域|赛道|市场)\s*)?(?:的\s*)?"
    r"(?:(?:发生了?|出现了?|都有|有)(?:没(?:有)?|哪些|什么|啥)?\s*|(?:哪些|什么|啥)\s*)?"
    r"(?:(?:值得关注的|值得看的|新|重要|主要|相关|最新|最新的|财经|行业)\s*){0,3}"
    rf"(?:(?P<news>{NEWS_WORD})|(?P<state>{STATE_WORD}))"
    r"\s*(?:大概)?(?:怎么样|怎样|如何|有哪些|有什么|是啥|是什么|一览|汇总|梳理)?(?:呢|吗)?"
    r"(?:[，,]\s*(?:帮我|请)?(?:总结|概括|梳理)(?:一下)?(?:要点)?)?$"
)
WHATS_NEW = re.compile(r"^(?P<topic>[^，,。；;！？!?]{1,90}?)(?:都)?(?:发生了什么|有什么新变化|有什么新鲜事)(?:呢|吗)?$")
FRONT = re.compile(rf"^(?:{NEWS_WORD})\s*(?:[:：]\s*|.*?关于\s*)(?P<topic>[^，,。；;！？!?]{{1,90}}?)"
                   r"\s*(?:的?(?:有哪些|有什么|有吗|有些什么|的内容)|的)?(?:呢|吗)?$")
TOPIC_NOISE = re.compile(r"^(?:我|我的|我们|我们的|安排|天气|作业|课程|时间|今天|本周|本项目|项目|工作进度)$")
TRIM = " \t,，。；;!?！？:："


@dataclass(frozen=True)
class NewsQuery:
    topic: str
    start: datetime
    end: datetime
    period_label: str


def duration(text):
    if text.isdecimal():
        return int(text) if len(text) <= 2 else None
    if text in DIGITS:
        return DIGITS[text]
    if re.fullmatch(r"[一二两三]?十[一二三四五六七八九]?", text):
        prefix, suffix = text.split("十")
        return DIGITS.get(prefix, 1) * 10 + DIGITS.get(suffix, 0)
    return None


def remove_spans(text, spans):
    for match in sorted(spans, key=lambda match: match.start(), reverse=True):
        text = text[:match.start()] + " " + text[match.end():]
    return " ".join(text.split()).strip(TRIM)


def parse_news_query(question, now=None):
    """Get a topic and an inclusive Shanghai-relative publication window in UTC."""
    if not isinstance(question, str) or not question.strip() or len(question) > 260:
        return None
    text = normalize("NFKC", question).strip(TRIM)
    compact = "".join(text.split())
    if NOT_NEWS.search(compact) or re.search(r"(?:最近|过去|近)\d+\.\d+(?:天|日|周)", compact):
        return None
    durations = list(ROLLING.finditer(text))
    periods = list(CALENDAR.finditer(text))
    # A comparison between two windows needs a different response.
    if len(durations) + len(periods) > 1:
        return None
    exact = durations or periods
    vague = [m for m in RECENT.finditer(text)
             if all(m.start() >= bound.end() or m.end() <= bound.start() for bound in exact)]
    source = remove_spans(text, [*exact, *vague])
    source = LEAD.sub("", source).strip(TRIM)
    if exact or vague:
        source = re.sub(r"^的(?!士|确)\s*", "", source)
    if version := VERSION.search(compact):
        if not re.search(NEWS_WORD, compact[:version.start()] + compact[version.end():]):
            return None

    candidate = SUFFIX.fullmatch(source)
    if candidate:
        explicit = bool(candidate["news"])
    else:
        candidate = FRONT.fullmatch(source)
        explicit = bool(candidate)
    has_time = bool(exact or vague or candidate and candidate.groupdict().get("state") == "近况")
    if not candidate and has_time:
        candidate = WHATS_NEW.fullmatch(source)
    if not candidate or not (explicit or has_time):
        return None
    topic = re.sub(r"^(?:关于|有关|围绕)\s*", "", candidate["topic"].strip(TRIM)).removesuffix("的").rstrip()
    if (not explicit and not topic) or TOPIC_NOISE.fullmatch(topic):
        return None
    if not explicit and re.search(r"天气(?:预报|情况)?$|航班(?:班次)?$|课表$|假期安排$", topic):
        return None
    if not any(char.isalnum() for char in topic):
        topic = ""

    local_now = now if now is not None else datetime.now(timezone.utc)
    if local_now.tzinfo is None:
        local_now = local_now.replace(tzinfo=SHANGHAI)
    local_now = local_now.astimezone(SHANGHAI)
    midnight = datetime.combine(local_now.date(), time.min, SHANGHAI)
    start, end, label = local_now - timedelta(hours=RECENT_HOURS), local_now, f"最近 {RECENT_HOURS} 小时"
    if durations:
        match = durations[0]
        amount = duration(match["number"])
        unit = "周" if match["unit"] in ("周", "星期") else "天"
        days = amount * (7 if unit == "周" else 1) if amount else 0
        if not 1 <= days <= MAX_LOOKBACK_DAYS:
            return None
        start, label = local_now - timedelta(days=days), f"最近 {amount} {unit}"
    elif periods:
        kind, label = INTERVALS[periods[0][0]]
        monday = midnight - timedelta(days=midnight.weekday())
        if kind == "today":
            start = midnight
        elif kind == "yesterday":
            start, end = midnight - timedelta(days=1), midnight - timedelta(microseconds=1)
        elif kind == "week":
            start = monday
        else:
            start, end = monday - timedelta(days=7), monday - timedelta(microseconds=1)

    return NewsQuery(topic, start.astimezone(timezone.utc), end.astimezone(timezone.utc), label)
