"""Annual key figures from the ruled cells of the source PDF."""
from decimal import Decimal, ROUND_HALF_UP
from functools import lru_cache
import re
from threading import Lock

import pymupdf

from .extract import LABELS, number
from .store import connection

LABEL = re.compile(r"(营业收入|归属于(?:上市公司|本行|母公司)股东的净利润|经营活动产生的现金流量净额)"
                   r"(?:[（(](人民币)?(百万元|亿元|万元|千元|元)[）)])?")
YEAR = re.compile(r"((?:19|20)\d{2})年度?")
AMOUNT = re.compile(r"(?:[-−]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\))")
UNIT = re.compile(r"人民币(百万元|亿元|万元|千元|元)|单位[：:](百万元|亿元|万元|千元|元)")
FOREIGN = re.compile(r"美元|港[元币]|欧元|日元|英镑|美金|USD|HKD|EUR|JPY")
NOTE = re.compile(r"上年同期为(正|负)数?")
HEADING = re.compile(r"主要会计数据|主要财务指标")
TABLE_LOCK = Lock()


def compact(text):
    return "".join((text or "").split())


def currency_evidence(layouts):
    """Only accept a reporting-currency statement, or audited PRC GAAP plus RMB base."""
    basis, audit = None, None
    for page, layout in layouts:
        text = compact(layout)
        if re.search(r"(?:报告货币|列报货币)(?:为|是|采用)(?:美元|港元|港币|欧元|日元|英镑)"
                     r"|(?:本财务报表|合并财务报表)以(?:美元|港元|港币|欧元|日元|英镑)(?:列报|列示|呈列)"
                     r"|以(?:美元|港元|港币|欧元|日元|英镑)作为记账本位币和报告货币", text):
            return None
        if re.search(r"以人民币作为记账本位币和报告货币|货币单位以人民币列示|编制财务报表采用的币种为人民币", text):
            basis = (page, "年报列明报告币种")
        issuer_section = re.search(r"记账本位币(?:本公司|公司|本集团)?(?:采用|以)人民币(?:作为|为)记账本位币[。；]", text)
        if issuer_section or re.search(r"本公司(?:采用|以)人民币(?:作为|为)记账本位币|本公司的记账本位币为人民币", text):
            functional = (page, "人民币记账本位币")
            if basis is None:
                basis = functional
        if "财务报表在所有重大方面按照企业会计准则的规定编制" in text:
            audit = page
    if basis and basis[1] == "年报列明报告币种":
        return basis[1], [basis[0]]
    if basis and audit:
        return "人民币记账本位币及经审计的中国企业会计准则财务报表", sorted({basis[0], audit})


def period_header(rows, year):
    # Find the bounds of each merged year heading, then its adjusted subcolumn.
    for i, row in enumerate(rows[:3]):
        starts = [j for j, cell in enumerate(row) if YEAR.fullmatch(cell)]
        changes = [j for j, cell in enumerate(row) if "增减" in cell or "同比" in cell]
        if len(changes) != 1 or len(starts) < 2 or i + 1 >= len(rows):
            continue
        years = [YEAR.fullmatch(row[j])[1] for j in starts]
        if len(set(years)) != len(years) or not {str(year), str(year - 1)} <= set(years):
            continue
        bounds = sorted(starts + changes + [len(row)])
        sub = rows[i + 1]
        adjusted = any(cell in {"调整前", "调整后"} for cell in sub)
        chosen = {}
        for j, period in zip(starts, years):
            end = bounds[bounds.index(j) + 1]
            if end == j + 1 and (not adjusted or sub[j] in {"", "调整后"}):
                chosen[period] = j
            elif adjusted and sorted(sub[j:end]) == ["调整前", "调整后"]:
                chosen[period] = j + sub[j:end].index("调整后")
        prior = str(year - 1)
        if str(year) in chosen and prior in chosen and (not adjusted or sub[chosen[prior]] == "调整后"):
            return chosen[str(year)], chosen[prior], changes[0], i + 1 + adjusted, adjusted
    return None


def summary_rows(raw, year, page, unit_line, doc_currency):
    rows = [[compact(c) for c in row] for row in raw]
    hdr = period_header(rows, year)
    if not hdr:
        return
    current, prior, change, offset, adjusted = hdr
    # This is the issuer's group summary only when it identifies an attributable profit row.
    if not any((m := LABEL.fullmatch(r[0])) and "股东" in m[1] for r in rows[offset:]):
        return
    header = unit_line + " " + " / ".join(" | ".join(row) for row in rows[:offset])
    if FOREIGN.search(header) or "母公司口径" in header:
        return
    global_unit = UNIT.search(header)
    for row in rows[offset:]:
        if row[0] in {"项目", "主要会计数据"} or any("年末" in c for c in row):
            break
        m = LABEL.fullmatch(row[0])
        if not m or not all(AMOUNT.fullmatch(row[k]) for k in (current, prior)):
            continue
        unit = m[3] or (next((u for u in global_unit.groups() if u), None) if global_unit else None)
        evidence = ("表内币种", [page]) if m[2] or "人民币" in header else doc_currency
        if not unit or not evidence:
            continue
        raw_change = re.sub(r"[（(]注[）)]$", "", row[change])
        note = NOTE.fullmatch(raw_change)
        values = [Decimal(str_value.replace(",", "").replace("−", "-").replace("(", "-").replace(")", ""))
                  for str_value in (row[current], row[prior])]
        if note:
            if (note[1] == "正" and values[1] <= 0) or (note[1] == "负" and values[1] >= 0):
                continue
        else:
            percent = raw_change.rstrip("%")
            if not AMOUNT.fullmatch(percent) or values[1] <= 0 or not ("%" in raw_change or "%" in header or "％" in header):
                continue
            reported = Decimal(percent.replace("(", "-").replace(")", "").replace("−", "-").replace(",", ""))
            actual = 100 * (values[0] - values[1]) / values[1]
            if actual.quantize(Decimal(1).scaleb(reported.as_tuple().exponent), rounding=ROUND_HALF_UP) != reported:
                continue
        for period, col in ((year, current), (year - 1, prior)):
            yield dict(page=page, scope="集团", metric=LABELS[m[1]], label=m[1], period=str(period),
                       value=number(row[col]), unit=unit, currency="CNY", header=header.strip(),
                       quote=" | ".join(row), evidence_type="table", annual_summary=True,
                       comparison_basis="调整后" if adjusted and col == prior else None,
                       currency_basis=evidence[0], currency_pages=evidence[1],
                       reported_change_note=raw_change if note and col == current else None)


@lru_cache(maxsize=48)
def annual_summary(database, doc, digest, year):
    if not year:
        return ()
    year = int(year)
    with connection(database) as db:
        layouts = db.execute("SELECT page,layout FROM pages WHERE doc=? ORDER BY page", (doc,)).fetchall()
        candidates = [p for p, t in layouts if HEADING.search(t) and "营业收入" in compact(t)
                      and "母公司口径" not in compact(t) and str(year - 1) in t and "增减" in t]
        if not candidates:
            return ()
        blob = db.execute("SELECT pdf FROM documents WHERE id=?", (doc,)).fetchone()[0]
    currency = currency_evidence(layouts)
    output = []
    # The PDF table finder shares geometry state across calls in this process.
    with TABLE_LOCK, pymupdf.open(stream=blob, filetype="pdf") as pdf:
        for p in candidates:
            pg = pdf[p - 1]
            tables = pg.find_tables(strategy="lines_strict").tables
            if not tables:
                tables = pg.find_tables(strategy="lines").tables
            for table in tables:
                raw = table.extract()
                if not raw or len(raw[0]) < 4:
                    continue
                # Read the unit immediately above this particular table, within its width.
                x0, y0, x1, _ = table.bbox
                preceding = compact(pg.get_textbox(pymupdf.Rect(x0-3, max(0, y0-24), x1+3, y0+1)))
                output.extend(summary_rows(raw, year, p, preceding, currency))
    return tuple(output)
