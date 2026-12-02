"""Read quarterly summary facts from explicit period columns in the source PDF."""
from functools import lru_cache
import re

import pymupdf

from .annual_summary import AMOUNT, TABLE_LOCK, compact
from .extract import LABELS, number, report_period
from .store import connection

UNIT_NAME = r"百万元|亿元|万元|千元|元"
UNIT = re.compile(r"单位[：:](人民币)?(" + UNIT_NAME + r")|人民币(" + UNIT_NAME + r")")
LABEL = re.compile(r"(营业收入|归属于(?:上市公司|母公司|本行)股东的净利润|经营活动产生的现金流量净额)"
                   r"(?:[（(](人民币)?(" + UNIT_NAME + r")[）)])?")
SUMMARY = re.compile(r"主要会计数据[和及]财务指标")
CONSOLIDATED = re.compile(
    r"合[并併](?:年初[到至]报告期末|及(?:银行|母?公司))?(?:利润表|现金流量表|资产负债表)"
)
FOREIGN_UNIT = re.compile(r"币种[：:](?!人民币)|(?:单位[：:]|币种[：:]|编报货币.{0,4})(?:[千万亿百]+)?(?:美元|港[元币]|欧元|日元|英镑|USD|HKD|EUR|JPY)")
OTHER_SCOPE = re.compile(r"母公司口径|母公司主要会计数据|本行主要会计数据")
A_SHARE = re.compile(r"(?:(?:A股)?证券代码[：:]|A股代码[：:])(?:00|30|60|68|8[347]|92)\d{4}(?!\d)")
MISSING = re.compile(r"[-—−–－]+|不适用|N/?A", re.I)
YOY_NOTE = re.compile(r"(?:上年同期为[正负零]数?|由[正负亏盈]转[正负亏盈]|不可比|无可比数据)")
YOY_QUARTER = re.compile(r"本报告期(?:比|较)上年同期(?:增减|增减变动幅度)(?:\(%\)|（%）)?")
YOY_CUMULATIVE = re.compile(r"年初至报告期末(?:比|较)上年同期(?:增减|增减变动幅度)(?:\(%\)|（%）)?")
PERCENT_SIGN = re.compile(r"[%％]")


def normalize(text):
    return compact(text).replace("–", "-").replace("—", "-").replace("％", "%")


def unit_currency(text):
    if FOREIGN_UNIT.search(text):
        return None, None
    match = UNIT.search(text)
    if not match:
        return None, None
    explicit = match[1] or match[3] or re.search(r"币种[：:]人民币", text)
    return match[2] or match[3], "CNY" if explicit else None


def period_cells(row, year, quarter):
    end = 3 * quarter
    amounts = ((f"{year}年{end - 2}-{end}月", "本报告期"), (f"{year}年1-{end}月", "年初至报告期末"))
    headings = [normalize(cell) for cell in row]
    found = [
        [i for i, text in enumerate(headings) if text in amounts[0]],
        [i for i, text in enumerate(headings) if YOY_QUARTER.fullmatch(text)],
        [i for i, text in enumerate(headings) if text in amounts[1]],
        [i for i, text in enumerate(headings) if YOY_CUMULATIVE.fullmatch(text)],
    ]
    if all(len(indices) == 1 and indices[0] > 0 for indices in found):
        chosen = tuple(indices[0] for indices in found)
        if len(set(chosen)) == 4:
            return chosen


def decimal_cell(cell):
    # PDF text may use full-width parentheses for accounting negatives.
    return cell.replace("（", "(").replace("）", ")").replace("－", "-").replace("＋", "+").replace("％", "%")


def fact(quarter, year, kind, label, unit, amount, yoy, percent_heading, source):
    val = decimal_cell(amount)
    rate = decimal_cell(yoy)
    if val and not (AMOUNT.fullmatch(val.removeprefix("+")) or MISSING.fullmatch(val)):
        return
    yoy_numeric = AMOUNT.fullmatch(rate.removeprefix("+").removesuffix("%"))
    if rate and not (
        (yoy_numeric and (percent_heading or rate.endswith("%"))) or MISSING.fullmatch(rate) or YOY_NOTE.fullmatch(rate)
    ):
        return
    value = number(val) if val and not MISSING.fullmatch(val) else None
    percentage = number(rate) if yoy_numeric else None
    note = yoy if YOY_NOTE.fullmatch(rate) else None
    # An empty extraction with no marker may mean that column extraction failed.
    if value is None and not MISSING.fullmatch(val) and not source.get("amount_note"):
        return
    if value is None and (percentage is not None or note):
        return
    return dict(source, metric=LABELS[label], label=label, period=f"{year}年{3 * quarter - 2 if kind == 'quarter' else 1}-{3 * quarter}月",
                period_kind=kind, period_label="本报告期" if kind == "quarter" else "年初至报告期末",
                value=value, unit=unit, currency="CNY", scope="集团", evidence_type="table",
                value_status="disclosed" if value is not None else "not_disclosed",
                reported_yoy_pct=percentage, reported_yoy_text=note,
                reported_yoy_status="disclosed" if percentage is not None or note else "not_disclosed",
                amount_raw=amount, yoy_raw=yoy)


def currency_proof(layouts, unit):
    # A monetary unit is read from the row or table. Only use report-level
    # evidence when this specific type of financial statement uses that unit.
    identified = next((p for _, p, layout in layouts[:2] if A_SHARE.search(compact(layout))), None)
    explicit, consolidated = [], []
    for _, p, layout in layouts:
        lines = [compact(line) for line in layout.splitlines() if line.strip()]
        for i, line in enumerate(lines):
            if not CONSOLIDATED.search(line) or len(line) > 42:
                continue
            header = "".join(lines[i:i + 5])
            if FOREIGN_UNIT.search(header):
                return None
            if unit_currency(header) == (unit, "CNY"):
                explicit.append(p)
            if unit_currency(header) == (unit, None):
                consolidated.append(p)
    if explicit:
        return "合并报表明示", [explicit[0]]
    if consolidated and identified:
        # CAS 19 Article 4 requires mainland financial statements to be
        # reported in RMB. Link the issuer code and statement unit as evidence.
        return "A股合并报表单位", sorted({identified, consolidated[0]})


def table_units(page, table):
    x0, y0, x1, _ = table.bbox
    return compact(page.get_textbox(pymupdf.Rect(x0 - 4, max(0, y0 - 26), x1 + 4, y0 + 1)))


def column_edges(table, row_index):
    return tuple(None if cell is None else (cell[0], cell[2]) for cell in table.rows[row_index].cells)


def same_columns(cells, other):
    return len(cells) == len(other) and all(
        a is b if a is None or b is None else abs(a[0] - b[0]) < 1 and abs(a[1] - b[1]) < 1
        for a, b in zip(cells, other)
    )


def geometry_records(pdf, layouts, year, quarter):
    continuation = None
    currency_by_unit = {}
    _, first, _ = layouts[0]
    merged = "".join(compact(layout) for _, _, layout in layouts)
    supports_group = CONSOLIDATED.search(merged) or "本集团主要会计数据" in merged
    if not supports_group:
        return
    for _, p, layout in layouts:
        if p > first + 4:
            break
        is_summary = SUMMARY.search(compact(layout)) and not OTHER_SCOPE.search(compact(layout))
        if not is_summary and (continuation is None or continuation["page"] + 1 != p):
            continue
        pg = pdf[p - 1]
        carry = continuation
        continuation = None
        for table_i, table in enumerate(pg.find_tables(strategy="lines_strict").tables):
            rows = table.extract()
            first_row = next(((i, cols) for i, row in enumerate(rows[:3]) if (cols := period_cells(row, year, quarter))), None)
            if first_row and is_summary:
                row_i, cols = first_row
                header = " | ".join(compact(cell) for cell in rows[row_i])
                unit_line = table_units(pg, table)
                if FOREIGN_UNIT.search(unit_line + header):
                    continue
                context = dict(cols=cols, header=header, unit_line=unit_line, page=p)
                edges = column_edges(table, row_i)
                # A table ending near the footer may continue at the top of the next page.
                if table.bbox[3] >= 0.86 * pg.rect.height:
                    continuation = dict(context, edges=edges)
                data = rows[row_i + 1:]
            elif carry and carry["page"] + 1 == p and table_i == 0 and table.bbox[1] <= 0.18 * pg.rect.height and same_columns(
                carry["edges"], column_edges(table, 0)
            ):
                context = carry
                data = rows
            else:
                continue
            col_q, col_qy, col_y, col_yy = context["cols"]
            default_unit, explicit = unit_currency(context["unit_line"] + context["header"])
            for cells in data:
                row = [compact(cell) for cell in cells]
                if any(cell in {"本报告期末", "上年度末", "报告期末"} for cell in row):
                    break
                match = LABEL.fullmatch(row[0])
                if not match:
                    continue
                label, row_currency, row_unit = match.groups()
                unit = row_unit or default_unit
                if not unit:
                    continue
                if row_currency or (explicit and (unit == default_unit or row_unit is None)):
                    proof = ("表内明示", [context["page"]])
                else:
                    if unit not in currency_by_unit:
                        currency_by_unit[unit] = currency_proof(layouts, unit)
                    proof = currency_by_unit[unit]
                if not proof:
                    continue
                source = dict(page=p, header_page=context["page"], currency_basis=proof[0], currency_pages=proof[1],
                              header=context["header"], quote=" | ".join(row))
                for kind, amount_col, yoy_col in (("quarter", col_q, col_qy), ("year_to_date", col_y, col_yy)):
                    found = fact(quarter, year, kind, label, unit, row[amount_col], row[yoy_col],
                                 bool(PERCENT_SIGN.search(context["header"].split(" | ")[yoy_col])), source)
                    if found:
                        yield found


def group_layout_records(layouts, year, quarter):
    # Some bank tables have visual columns but only horizontal rules. Require
    # the exact paired split heading and a stated group scope in the same block.
    start, end = 3 * quarter - 2, 3 * quarter
    unit_cell = r"[（(]人民币(" + UNIT_NAME + r")(?:[，,]特别注明除外)?[）)]"
    split_amounts = re.compile(unit_cell + rf"{start}-{end}月增减\(%\)1-{end}月增减\(%\)")
    cash_head = re.compile(unit_cell + rf"{year}年1-{end}月{year-1}年1-{end}月同比增减\(%\)")
    for _, p, layout in layouts[:5]:
        if "本集团主要会计数据及财务指标" not in compact(layout):
            continue
        lines = [line.strip() for line in layout.splitlines() if line.strip()]
        for i, line in enumerate(lines):
            key = normalize(line)
            current = split_amounts.fullmatch(key)
            cash = cash_head.fullmatch(key)
            if current:
                if i < 2 or normalize(lines[i - 1]) != f"{year}年比上年同期{year}年比上年同期" or normalize(
                    lines[i - 2]
                ) != f"报告期{year}年{start}-{end}月{year}年1-{end}月":
                    continue
                header = "\n".join(lines[i - 2:i + 1])
                for row in lines[i + 1:i + 4]:
                    label, *cells = row.split()
                    if LABEL.fullmatch(label) and len(cells) == 4:
                        source = dict(page=p, header_page=p, header=header, quote=row,
                                      currency_basis="表内明示", currency_pages=[p])
                        for k, a, y in (("quarter", 0, 1), ("year_to_date", 2, 3)):
                            rec = fact(quarter, year, k, label, current[1], cells[a], cells[y], True, source)
                            if rec:
                                yield rec
            elif cash and i + 1 < len(lines):
                label, *cells = lines[i + 1].split()
                if label != "经营活动产生的现金流量净额" or len(cells) != 3:
                    continue
                source = dict(page=p, header_page=p, header=line, quote=lines[i + 1], currency_basis="表内明示",
                              currency_pages=[p])
                if AMOUNT.fullmatch(cells[1]):
                    source.update(previous_value=number(cells[1]), previous_raw=cells[1])
                rec = fact(quarter, year, "year_to_date", label, cash[1], cells[0], cells[2], True, source)
                if rec:
                    yield rec
                    # This section shows only a cumulative cash flow amount.
                    if quarter > 1:
                        scoped = {k: v for k, v in source.items() if k not in {"previous_value", "previous_raw"}}
                        scoped["amount_note"] = f"主要会计数据只列示1–{end}月累计"
                        yield fact(quarter, year, "quarter", label, cash[1], "", "", True, scoped)


@lru_cache(maxsize=32)
def cached_quarter_records(database, key, digest, year, quarter, layouts):
    with connection(database) as db:
        blob = db.execute("SELECT pdf FROM documents WHERE id=?", (key,)).fetchone()
    if blob is None:
        return ()
    with TABLE_LOCK, pymupdf.open(stream=blob[0], filetype="pdf") as pdf:
        rows = tuple(geometry_records(pdf, layouts, year, quarter))
    if rows:
        return rows
    return tuple(group_layout_records(layouts, year, quarter))


def quarter_pdf_records(database, meta, report_pages):
    if not report_pages or meta["type"] != "季报":
        return ()
    period = report_period(meta, report_pages[0][2])
    if not period:
        return ()
    # Cache keys exclude mutable metadata. The layouts are text pages extracted from this PDF.
    layouts = tuple((None, page, layout) for _, page, layout in report_pages)
    rows = cached_quarter_records(database, meta["id"], meta.get("sha256"), *period, layouts)
    return tuple(dict(row, doc=meta["id"], company=meta["company"], source_type=meta["type"],
                      report_year=period[0], published=meta.get("published")) for row in rows)
