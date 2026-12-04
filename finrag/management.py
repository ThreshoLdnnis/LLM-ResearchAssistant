"""Select the disclosure that can answer management commentary questions."""
import re
from unicodedata import normalize

from .extract import report_period
from .series import YOY_METRICS
from .store import pages


METRICS = dict(YOY_METRICS, 归属于上市公司股东的净利润="parent_profit",
               归属于本行股东的净利润="parent_profit")
PREFIX = r"(?:(?:请问|请查一下|帮我查一下)[，,]?)?(?P<company>[^\d，,。!！?？]{0,60}?)(?P<year>(?:19|20)\d{2})年"
YTD = r"前三(?:个)?季度(?:累计)?|(?:1月?[-–—至到]9月)(?:累计)?"
REPORT = r"(?:度报告|度年报|年度报告|年度|年报|财报|度|报)"
MOVE = r"(?P<move>增长|上升|增加|提高|上涨|下降|下滑|减少|降低|下跌|变动|变化|波动)"
CAUSE = re.compile(
    r"(?:为什么|为何)?" + PREFIX + rf"(?:(?P<ytd>{YTD})|{REPORT})?(?:中|的)?"
    rf"(?:(?P<scope>合并|集团|母公司)(?:口径)?(?:的)?)?(?P<label>{'|'.join(METRICS)})(?:的)?"
    rf"(?:同比)?(?:为什么|为何)?{MOVE}(?:了)?(?:的)?"
    r"(?:主要)?(?:原因(?:是什么|有哪些|何在)?|为什么|是为什么|是因为什么)?[。?？]?"
)
RISK = re.compile(
    PREFIX + rf"(?:{REPORT})?(?:中|里|的)?(?:公司|本公司|管理层)?"
    r"(?:披露|提及|提示|列示|面临|有)(?:了)?(?:的)?(?:哪些|什么)(?:主要|重大|潜在)?(?:经营)?风险(?:因素)?[。?？]?"
)


def parse_management(question):
    text = "".join(normalize("NFKC", question).split())
    if risk := RISK.fullmatch(text):
        return risk, "risk"
    # The cause branch requires a causal request, even when a direction appears.
    if any(word in text for word in ("原因", "为什么", "为何")) and (cause := CAUSE.fullmatch(text)):
        return cause, "cause"
    return None


def management_answer(parsed, documents, allowed, database, limit):
    from .management_evidence import extract_management

    question, intent = parsed
    company, year = question.group("company", "year")
    if not company and not allowed:
        return "insufficient", {"reason": "请写明公司名称，或在文档范围中指定相应报告。"}
    quarter = intent == "cause" and bool(question["ytd"])
    label = question["label"] if intent == "cause" else "经营风险"
    if intent == "cause" and question["scope"] == "母公司":
        return "insufficient", {"reason": "当前原因查询使用公司披露的集团指标，请查阅母公司报表的相关说明。"}
    candidates = [doc for doc in documents
                  if str(doc.get("year")) == year and (not company or doc["company"] == company)
                  and (not allowed or doc["id"] in allowed)
                  and (doc["type"] == "季报" and report_period(doc) == (int(year), 3) if quarter else doc["type"] == "年报")]
    if len(candidates) != 1:
        kind = "三季报" if quarter else "年报全文"
        return "insufficient", {"reason": f"请选定一份公司和财年相符的{kind}。"}
    doc = candidates[0]
    result = dict(doc=doc["id"], company=doc["company"], year=int(year), title=doc["title"], label=label, intent=intent)
    kwargs = {}
    if intent == "cause":
        move = question["move"]
        direction = ("up" if move in {"增长", "上升", "增加", "提高", "上涨"} else
                     "down" if move in {"下降", "下滑", "减少", "降低", "下跌"} else None)
        kwargs = dict(metric=METRICS[label], direction=direction, period_kind="year_to_date" if quarter else None)
        result["period_label"] = f"{year} 年前三季度累计" if quarter else f"{year} 年度"
    layouts = pages(database, doc["id"])
    originals = {page: "".join(text.split()) for _, page, text in layouts}
    extracts = []
    excerpt_limit = min(limit, 3 if intent == "cause" else 5)
    for item in extract_management(layouts, intent, limit=excerpt_limit, **kwargs):
        snippet = "".join(item["quote"].split())
        if not snippet or snippet not in originals.get(item["page"], ""):
            continue
        if "heading_page" in item:
            heading = "".join(item.get("heading", "").split())
            if not heading or heading not in originals.get(item["heading_page"], ""):
                continue
        if "direction_quote" in item:
            direction_quote = "".join(item["direction_quote"].split())
            if not direction_quote or direction_quote not in originals.get(item.get("direction_page"), ""):
                continue
        extracts.append(item)
    if not extracts:
        reason = ("未找到同时支持所问期间、指标和变动方向的明确归因。"
                  if intent == "cause" else "未找到可确认的经营风险披露段落。")
        return "insufficient", dict(result, reason=reason)
    return "management_evidence", dict(result, quotes=extracts)
