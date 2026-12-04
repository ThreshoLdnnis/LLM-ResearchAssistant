"""Route annual A-share cash distribution questions to implementation notices."""
from decimal import Decimal
import re
from unicodedata import normalize

from .store import pages


DISTRIBUTION = r"(?:分红派息|现金分红|权益分派|利润分配|分红|派息)"
NOTICE = re.compile(r"((?:19|20)\d{2})年(?:年度|度).*?" + DISTRIBUTION + r"实施公告")
QUESTION = re.compile(
    r"(?:(?:请问|请查一下|帮我查一下)[，,]?)?"
    r"(?P<company>[^\d，,。!！?？]{0,60}?)(?P<year>(?:19|20)\d{2})年(?P<annual>年度|度)?"
    r"(?:的)?(?P<scope>[AHah]股)?(?:的)?(?P<body>[^。!！?？]+)[。?？]?"
)
SUMMARY = re.compile(DISTRIBUTION + r"实施(?:公告|方案|安排)?(?:是什么|是怎样的|如何|有哪些|是什么时候)?")
GROSS = re.compile(
    r"(?:分红|派息|现金红利|现金股利)(?:方案)?(?:是多少|多少|怎么派|如何派)"
    r"|每(?P<shares>10|十|1)?股(?:的)?(?:派(?:发)?(?:多少(?:元)?(?:现金|现金红利|现金股利)?"
    r"|现金(?:红利|股利)?(?:是多少|有多少|多少))|(?:分红|派息|现金红利|现金股利)(?:是多少|有多少|多少))"
)
DATE_FIELD = {
    "股权登记日":"record_date", "登记日":"record_date",
    "除权除息日":"ex_date", "除息日":"ex_date",
    "现金红利发放日":"payment_date", "红利发放日":"payment_date", "派息日":"payment_date",
    "发放日":"payment_date",
}
DATE_TERM = "|".join(DATE_FIELD)
DATES = re.compile(
    rf"(?:{DATE_TERM})(?:(?:及|和|与|、)(?:{DATE_TERM}))*(?:分别)?(?:是|为)?(?:什么时候|哪一天|哪天|哪日|几号|什么时间)?"
)
DISPLAY_FIELDS = ("gross_cash", "per_share", "record_date", "ex_date", "payment_date")


def is_dividend_notice(doc):
    if doc.get("type") != "公告":
        return False
    title = "".join(normalize("NFKC", doc["title"]).split())
    match = NOTICE.search(title)
    return (match is not None and "中期" not in title and "半年度" not in title
            and str(doc.get("year")) == match[1])


def parse_dividend(question):
    compact = "".join(normalize("NFKC", question).split())
    match = QUESTION.fullmatch(compact)
    if not match:
        return None
    body = match["body"]
    if SUMMARY.fullmatch(body):
        return match, DISPLAY_FIELDS
    if not match["annual"]:
        return None
    if cash := GROSS.fullmatch(body):
        return match, (
            ("gross_cash", "per_ten") if cash["shares"] in ("10", "十") else ("gross_cash", "per_share")
        )
    dated = re.sub(r"^" + DISTRIBUTION + r"(?:的)?", "", body, count=1)
    if DATES.fullmatch(dated):
        return match, tuple(dict.fromkeys(DATE_FIELD[term] for term in re.findall(DATE_TERM, dated)))
    return None


def dividend_answer(parsed, documents, allowed, database):
    from .dividend_extract import extract_dividend

    match, wanted = parsed
    company, year, scope = match.group("company", "year", "scope")
    if scope and scope.upper() != "A股":
        return "insufficient", {"reason": "当前结构化问答覆盖 A 股派息。请查看该类别股份的实施公告。"}
    if not company and not allowed:
        return "insufficient", {"reason": "请写明公司名称，或选择一份 A 股年度分红实施公告。"}
    candidates = [doc for doc in documents if is_dividend_notice(doc) and str(doc["year"]) == year
                  and (not company or doc["company"] == company) and (not allowed or doc["id"] in allowed)]
    if len(candidates) != 1:
        return "insufficient", {"reason": "请选定一份公司和所属财年相符的 A 股年度分红实施公告。"}
    doc = candidates[0]
    disclosure = dict(doc=doc["id"], company=doc["company"], title=doc["title"], year=int(year), scope="A股")
    fields = {f["key"]: f for f in extract_dividend(pages(database, doc["id"]))}
    if "per_ten" in wanted and (original := fields.get("gross_cash")):
        amount = Decimal(str(original["amount"])) * 10 / original["shares"]
        text = format(amount.normalize(), "f")
        fields["per_ten"] = dict(original, key="per_ten", label="每十股现金红利",
                                 value=f"{text} 元/10股（含税）", amount=text, shares=10,
                                 source_basis="按公告原单位换算")
    if any(key not in fields for key in wanted):
        return "insufficient", dict(disclosure, reason="系统未能从实施公告确认所问字段。请打开原件核对。")
    return "dividend_disclosed", dict(disclosure, fields=[fields[key] for key in wanted])
