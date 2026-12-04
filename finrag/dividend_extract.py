"""Extract A-share cash entitlement and dates from implementation notices."""

from collections import defaultdict
from datetime import date
from decimal import Decimal
import re
from unicodedata import normalize


DISTRIBUTIONS = r"(?:权益分派|利润分配|分红派息|现金分红|分红|派息)"
IMPLEMENTATION_TITLE = re.compile(r"(?:.*?公司)?(?P<year>(?:19|20)\d{2})年(?:度|年度)?(?:A股)?"
                                  + DISTRIBUTIONS + r"实施公告")
A_SHARE_CODE = re.compile(r"(?:A股|证券|股票)代码:(?:00|30|60|68|8[347]|92)\d{4}(?!\d)")
PERIOD = r"(?P<shares>10|1|十)?"
AMOUNT = r"\d+(?:\.\d+)?"
GROSS = re.compile(
    r"每" + PERIOD + r"股(?:派(?:发)?)?"
    rf"(?:现金(?:红利|股利)?(?:为)?(?:人民币)?(?P<before>{AMOUNT})元"
    rf"|(?:人民币)?(?P<after>{AMOUNT})元(?:人民币)?现金(?:红利|股利)?)"
    r"\(含税(?=[);,，；])"
)
REFERENCE = re.compile(r"按(?:公司)?总股本折算(?:的)?每(?P<shares>10|1|十)?股现金分红(?:比例)?(?:为|=)"
                       rf"(?P<amount>{AMOUNT})元")
REFERENCE_EQUATION = re.compile(rf"≈(?P<amount>{AMOUNT})元/股")
SECTION = re.compile(r"^[一二三四五六七八九十]+[、.](?P<name>[^\d=。,:;]{2,36})[:：]?$")
APPLIED = re.compile(r"实施的(?:19|20)\d{2}年(?:度|年度)?(?:A股)?(?:权益分派|利润分配)方案"
                     r"|本次(?:利润)?分配以方案实施前|维持分红总额不变的原则")
TAX_OR_FORMULA_SECTION = re.compile(r"扣税|税收|发放办法|实施办法|分派方法|分配办法|权益分派方法|除[权息].*(?:价格|计算)|[除权息].*参考价")
DATE_FORMAT = r"((?:19|20)\d{2}(?:年\d{1,2}月\d{1,2}日|(?:/\d{1,2}/\d{1,2}|-\d{1,2}-\d{1,2})(?![\d/-])))"
EX_LABEL = r"(?:除权除息日|除权\(息\)日|除息日)"
PAY_LABEL = r"(?:现金红利发放日|红利发放日|派息日)"
TABLE_LABELS = {
    "股权登记日": "record_date",
    "除权除息日": "ex_date",
    "除权(息)日": "ex_date",
    "除息日": "ex_date",
    "现金红利发放日": "payment_date",
    "红利发放日": "payment_date",
    "派息日": "payment_date",
}
LABELS = {
    "gross_cash": "原表现金红利",
    "per_share": "每股现金红利",
    "record_date": "股权登记日",
    "ex_date": "除息日",
    "payment_date": "现金红利发放日",
    "reference_cash": "除权除息参考折算",
}
DATE_CLAUSES = (
    (("record_date",), re.compile(r"股权登记日(?:为|是)?:?" + DATE_FORMAT)),
    (("ex_date", "payment_date"), re.compile(EX_LABEL + r"(?:及|和|与)" + PAY_LABEL + r"(?:为|是)?:?" + DATE_FORMAT)),
    (("ex_date",), re.compile(EX_LABEL + r"(?:为|是)?:?" + DATE_FORMAT)),
    (("payment_date",), re.compile(PAY_LABEL + r"(?:为|是)?:?" + DATE_FORMAT)),
    (("payment_date",), re.compile(r"现金红利将于" + DATE_FORMAT + r"通过股东托管证券公司[^。]{0,40}直接划入其资金账户")),
)


def compact(text):
    return "".join(normalize("NFKC", text).split())


def scoped_text(layout):
    """Compact across PDF line breaks while retaining positions for original quotes."""
    chars = []
    positions = []
    for i, char in enumerate(layout):
        chunk = "".join(normalize("NFKC", char).split())
        chars.append(chunk)
        positions.extend([i] * len(chunk))
    return "".join(chars), positions


def excerpt(layout, positions, start, end):
    quote = layout[positions[start]:positions[end - 1] + 1]
    return "\n".join(line.strip() for line in quote.splitlines() if line.strip())


def eligible_context(text, i):
    """Avoid matches scoped to H shares or a post-tax investor group."""
    lead = re.split(r"[。;]|(?:^|(?<=\)))\d+[、.]", text[max(0, i - 160):i])[-1]
    outside_a = re.search(r"[HB]股(?:股东|股票)?(?:的)?(?:现金红利|股息)?$", lead)
    post_tax = re.search(r"(?:扣税后|税后实际|补缴税款)", lead)
    return not (outside_a or post_tax)


def notice_rows(report_pages):
    """Yield one page with the preceding top-level section, including across page breaks."""
    section = ""
    for _, page, layout in report_pages:
        text, positions = scoped_text(layout)
        # Map section titles to their offsets in the spaced original.
        markers = []
        offset = 0
        for line in layout.splitlines(keepends=True):
            heading = SECTION.fullmatch(compact(line))
            if heading:
                markers.append((offset, heading["name"]))
            offset += len(line)
        yield page, layout, text, positions, section, markers
        if markers:
            section = markers[-1][1]


def amount_facts(report_pages):
    choices = []
    references = []
    for page, layout, text, positions, section, markers in notice_rows(report_pages):
        for match in GROSS.finditer(text):
            heading = next((h for offset, h in reversed(markers) if offset < positions[match.start()]), section)
            lead = text[max(0, match.start() - 205):match.start()]
            explicit_a = lead.endswith("A股")
            summary = explicit_a and not heading and "每股分配比例" in lead and page == report_pages[0][1]
            applied = APPLIED.search(lead) or "本次实施的利润分配方案" in heading
            scheme = heading in {"分配方案", "利润分配方案"} and "股东大会审议" not in lead
            if TAX_OR_FORMULA_SECTION.search(heading) or not eligible_context(text, match.start()):
                continue
            if not (summary or applied or scheme):
                continue
            shares = 10 if match["shares"] in {"10", "十"} else 1
            amount = match["before"] or match["after"]
            if Decimal(amount) <= 0:
                continue
            # Keep the printed tax marker including its original closing punctuation when present.
            end = match.end() + (text[match.end():match.end() + 1] == ")")
            start = match.start() - (2 if explicit_a else 0)
            quote = excerpt(layout, positions, start, end)
            rank = 2 if summary or applied else 1
            choices.append((rank, page, amount, shares, quote))
        for match in REFERENCE.finditer(text):
            references.append((page, match["amount"], 10 if match["shares"] in {"10", "十"} else 1,
                               excerpt(layout, positions, match.start(), match.end())))
        for match in REFERENCE_EQUATION.finditer(text):
            lead = text[max(0, match.start() - 180):match.start()]
            if "实际分派的每股现金红利" in lead and "总股本摊薄调整" in lead:
                start = max(0, match.start() - len(lead) + lead.rfind("计算公式如下"))
                references.append((page, match["amount"], 1, excerpt(layout, positions, start, match.end())))
    if not choices:
        return
    best = max(row[0] for row in choices)
    options = [row[1:] for row in choices if row[0] == best]
    if len({Decimal(value) / shares for _, value, shares, _ in options}) != 1:
        return
    page, amount, shares, quote = options[0]
    scope = "每股" if shares == 1 else "每10股"
    common = dict(page=page, quote=quote, currency="CNY", tax_basis="含税")
    yield dict(common, key="gross_cash", label=LABELS["gross_cash"], value=f"{scope}派{amount}元（含税）",
               amount=amount, shares=shares, source_basis="实施公告实际派发")
    per_share = format((Decimal(amount) / shares).normalize(), "f")
    yield dict(common, key="per_share", label=LABELS["per_share"], value=f"{per_share} 元/股（含税）",
               amount=per_share, shares=1, source_basis="公告每股原值" if shares == 1 else "按公告原单位换算")
    if references and len({Decimal(value) / n for _, value, n, _ in references}) == 1:
        ref_page, reference, denominator, ref_quote = references[0]
        if Decimal(reference) / denominator != Decimal(per_share):
            yield dict(key="reference_cash", label=LABELS["reference_cash"], page=ref_page, quote=ref_quote,
                       amount=reference, shares=denominator, currency="CNY",
                       value=f"{reference} 元/{'' if denominator == 1 else denominator}股",
                       source_basis="按总股本折算的除权除息参考")


def iso_date(text):
    parts = re.findall(r"\d+", text)
    if len(parts) == 3:
        try:
            return date(*map(int, parts)).isoformat()
        except ValueError:
            return None
    return None


def date_table(layout):
    """Read explicitly labelled date columns from an A-share row only."""
    lines = [line.strip() for line in layout.splitlines() if line.strip()]
    # Layout spacing separates the column labels and dates. A shareholder
    # class written as two glyph groups is still a single table value.
    for i, line in enumerate(lines):
        tokens = normalize("NFKC", line).split()
        if len(tokens) < 4 or len(tokens) > 6 or tokens[0] != "股份类别":
            continue
        headers = [TABLE_LABELS.get(token, token) for token in tokens[1:]]
        if not {"record_date", "ex_date", "payment_date"} <= set(headers) or len(set(headers)) != len(headers):
            continue
        for row in lines[i + 1:i + 5]:
            match = re.match(r"^A\s*股\s+", normalize("NFKC", row))
            if not match:
                continue
            values = normalize("NFKC", row)[match.end():].split()
            if len(values) != len(headers):
                continue
            for key, raw in zip(headers, values):
                if key in LABELS and re.fullmatch(DATE_FORMAT, raw):
                    yield key, raw, line + "\n" + row


def schedule_facts(report_pages, year):
    values = defaultdict(list)
    for page, layout, text, positions, _, _ in notice_rows(report_pages):
        for key, raw, quote in date_table(layout):
            value = iso_date(raw)
            if value and int(value[:4]) >= year:
                values[key].append((value, page, quote, "A股日期表"))
        for keys, pattern in DATE_CLAUSES:
            for match in pattern.finditer(text):
                if not eligible_context(text, match.start()):
                    continue
                value = iso_date(match[1])
                quote = excerpt(layout, positions, match.start(), match.end())
                if value and int(value[:4]) >= year:
                    for key in keys:
                        values[key].append((value, page, quote, "公告实施日期"))
    result = {}
    for key, options in values.items():
        if len({row[0] for row in options}) == 1:
            value, page, quote, basis = options[0]
            result[key] = dict(key=key, label=LABELS[key], value=value, page=page, quote=quote, source_basis=basis)
    record = result.get("record_date")
    if record and any(result[k]["value"] < record["value"] for k in result if k != "record_date"):
        return
    for key in ("record_date", "ex_date", "payment_date"):
        if key in result:
            yield result[key]


def extract_dividend(report_pages):
    if not report_pages:
        return []
    meta, _, opening = report_pages[0]
    if meta.get("type") != "公告" or not meta.get("year"):
        return []
    lines = [compact(line) for line in opening.splitlines() if line.strip()][:18]
    title = compact(meta.get("title", ""))
    heading = next((m for line in lines if (m := IMPLEMENTATION_TITLE.fullmatch(line))), None)
    if not heading or not any(A_SHARE_CODE.search(line) for line in lines) or heading["year"] != str(meta["year"]):
        return []
    if any(term in title for term in ("半年度", "中期")):
        return []
    return [*amount_facts(report_pages), *schedule_facts(report_pages, int(meta["year"]))]
