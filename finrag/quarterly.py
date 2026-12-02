"""Route supported quarterly questions to evidence from the selected report."""
import re

from .extract import report_period
from .library import records
from .series import YOY_METRICS


METRICS = {
    **YOY_METRICS,
    "归属于上市公司股东的净利润": "parent_profit",
    "归属于本行股东的净利润": "parent_profit",
    "经营活动现金流量净额": "operating_cash_flow",
}
QUARTER_CONTEXT = r"(?:第三季度报告|第三季度|三季度报告|三季度|三季报|第?3季度(?:报告)?|[Qq]3)"
MONTH_DASH = r"[-—–至到]"
YEAR_TO_DATE = rf"(?:前三个季度|前三季度|年初至(?:本)?报告期末|(?:1{MONTH_DASH}9|1月{MONTH_DASH}9)月)"
SINGLE = rf"(?:单季(?:度)?|本报告期|(?:7{MONTH_DASH}9|7月{MONTH_DASH}9)月)"
PERIOD = (
    rf"(?P<ytd>{YEAR_TO_DATE})(?:累计)?"
    rf"|(?P<context>{QUARTER_CONTEXT})(?:的)?(?:(?P<both>单季(?:度)?(?:和|与|及|、)(?:前三季度)?累计)|(?P<single>{SINGLE})|(?P<cumulative>累计|{YEAR_TO_DATE}))?"
    rf"|(?P<months>{SINGLE})"
)
YOY = r"同比(?:增速|增幅|降幅|增长(?:率)?|下降|变动率|变化|增减)?(?:了)?"
QUESTION = re.compile(
    r"(?:(?:请问|请查一下|帮我查一下)[，,]?)?"
    r"(?P<company>[^\d，,。！？?]{0,60}?)(?P<year>(?:19|20)\d{2})年"
    rf"(?:的)?(?:{PERIOD})(?:的)?(?:(?P<scope>合并|集团|母公司)(?:口径)?(?:的)?)?"
    rf"(?P<label>{'|'.join(METRICS)})(?:的)?[，,]?"
    rf"(?:(?P<mixed>(?:及|和|与|、){YOY})|(?P<yoy>{YOY}))?"
    r"(?:分别)?(?:是|为|有)?(?:多少|百分之几|是多少)?[？?。]?"
)


def parse_quarterly(question):
    match = QUESTION.fullmatch("".join(question.split()))
    if not match:
        return None
    periods = ("quarter", "year_to_date")
    if match["ytd"] or match["cumulative"]:
        periods = ("year_to_date",)
    elif (match["single"] or match["months"] or
          (match["context"] and not match["both"] and "报" not in match["context"])):
        periods = ("quarter",)
    return match, periods


def quarterly_answer(parsed, documents, allowed, database):
    match, periods = parsed
    company, year, scope, label = match.group("company", "year", "scope", "label")
    if not company and not allowed:
        return "insufficient", {"reason": "请写明公司名称，或在文档范围中选择一份三季报。"}
    if scope == "母公司":
        return "insufficient", {"reason": "当前问答使用三季报的集团指标摘要。请在母公司财务报表中查阅对应项目。"}
    candidates = [d for d in documents if d["type"] == "季报" and report_period(d) == (int(year), 3)
                  and (not company or d["company"] == company) and (not allowed or d["id"] in allowed)]
    if len(candidates) != 1:
        return "insufficient", {"reason": "请选定与公司和年份相符的一份三季报全文。"}
    doc = candidates[0]
    result = dict(company=doc["company"], title=doc["title"], doc=doc["id"], scope="集团", label=label)
    evidence = [r for r in records(doc["id"], database=database)
                if r.get("period_kind") in periods and r.get("metric") == METRICS[label]
                and r["scope"] == "集团" and r["period"].startswith(year + "年")
                and r["evidence_type"] == "table" and r.get("value_status") in {"disclosed", "not_disclosed"}
                and ((r["value_status"] == "disclosed" and r["value"] is not None and r["currency"] and r["unit"]) or
                     (r["value_status"] == "not_disclosed" and r["value"] is None))]
    rows = []
    for period in periods:
        options = [r for r in evidence if r["period_kind"] == period]
        values = {(r["value"], r["unit"], r["currency"], r["reported_yoy_pct"], r.get("reported_yoy_text"))
                  for r in options}
        if len(values) != 1:
            return "insufficient", dict(result, reason="系统未能从原表确认所问期间的唯一金额、单位及同比列。请打开三季报核对。")
        rows.append(min(options, key=lambda row: row["page"]))
    if match["yoy"]:
        available = any(r["reported_yoy_pct"] is not None or r.get("reported_yoy_text") for r in rows)
    else:
        available = any(r["value"] is not None for r in rows)
    return ("quarter_disclosed" if available else "quarter_unavailable"), dict(result, rows=rows)
