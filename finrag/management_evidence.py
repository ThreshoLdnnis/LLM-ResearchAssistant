"""Conservative selection of management disclosures with original PDF quotations."""

from decimal import Decimal
import re


METRICS = {
    "revenue": ("营业收入", "营收"),
    "parent_profit": ("归属于上市公司股东的净利润", "归属于母公司股东的净利润",
                      "归属于本行股东的净利润", "归母净利润"),
    "operating_cash_flow": ("经营活动产生的现金流量净额", "经营活动现金流量净额", "经营现金流净额"),
}
METRIC_PATTERNS = {key: "(?:" + "|".join(labels) + ")" for key, labels in METRICS.items()}
PERIOD = r"(?:20\d{2}年)?(?:1[-－—–至]9月|前?三季度累计|年初至报告期末)"
SUBJECT = re.compile(
    r"^(?:[（(]\d+[）)]|\d+[、.]|[一二三四五六七八九十]+、)?"
    r"(?:(?:报告期内?|本报告期|本期|本年度|本年|全年|年内|"
    + PERIOD + r"|20\d{2}年度?)[，、,:：]?)?"
    r"(?:(?:本集团|本公司|公司|集团)[，、,:：]?)?(?:实现|取得|本期)?"
)
CAUSE = re.compile(r"主要(?:系|是|为|由于|因为|受|得益于|原因(?:是|为|系|[:：]))|得益于|原因(?:说明)?[:：]|这主要是")
NEXT_METRIC = re.compile(r"(?:营业(?:总)?收入|营业成本|归属于.{1,12}的净利润|归母净利润|"
                         r"[经营投资筹资]{2}活动产生的现金流量净额|净利息收入|非利息净收入)")
DIRECTION = re.compile(r"(?:同比|较上年同期|比上年同期|较上年|较上期)(?:变动|变化|有所)?"
                       r"(?P<direction>增长|增加|上升|提升|多增|下降|下滑|减少|降低|下行|少增|下跌)")
RATE = re.compile(r"(?:同比|较上年|较上期)(?:增减|变动|变化)?([+＋−－-]?\d+(?:\.\d+)?)[%％]")
NUMBER = r"(?:[+＋−－-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|[（(]\d[\d,]*(?:\.\d+)?[）)])"
ROW = re.compile(r"(?P<current>" + NUMBER + r")[ \t]+(?P<prior>" + NUMBER + r")[ \t]+"
                 r"(?:" + NUMBER + r"[ \t]+)?(?P<rate>" + NUMBER + r")[%％]")
ANNUAL_ROW = re.compile(r"\s{2,}(" + NUMBER + r")\s{2,}(" + NUMBER + r")\s{2,}(" + NUMBER + r")[%％]?\s*$")
YTD_TABLE = re.compile(r"(?:上年同期累计数|上年同期.{0,28}年初至报告期末|年初至报告期末.{0,24}上年同期)")
CAUSE_HEADING = re.compile(r"(?:主要会计数据和财务指标发生变动的情况及原因|财务报表相关科目变动分析)")
BOILERPLATE = re.compile(r"敬请投资者|前瞻性陈述|不构成.{0,15}承诺|详见|请参阅|风险自担|"
                         r"未发生重大.{0,12}风险|不适用|无重大风险|无需特别|不会对.{0,25}产生重大影响")
RISK_HEADING = re.compile(r"(?:可能面对的风险|可能面临的风险|(?:公司)?未来发展面临的主要风险|"
                          r"公司面临的风险(?:和应对措施)?|风险因素|风险管理)")
RISK_ITEM = re.compile(r"[\u3400-\u9fff]{2,26}风险(?:管理)?")
HEADING = re.compile(r"^(?:(?P<dotted>\d+(?:\.\d+)+)\s+|(?:\d+[、.]\s*|[一二三四五六七八九十]+、\s*|"
                     r"[（(][一二三四五六七八九十0-9]+[）)]\s*))?(?P<title>[^。；，：:％%=]{2,55})$")
RISK_PAYLOAD = re.compile(r"(?:不确定|加剧|不利|影响|受损|损失|无法|波动|放缓|承担|风险上升|"
                          r"风险攀升|不及预期|风险主要来自|风险来自|风险敞口|成本压力|形成.{0,10}风险)")
RISK_SUBJECT = re.compile(r"公司|集团|本行|公司产品|我国|家用电器")
PURE_MEASURES = re.compile(
    r"^(?:(?:报告期内?|针对[^，。,]{2,38})[，,])?(?:本?公司|本?集团|本行)?"
    r"(?:将|持续|加强|强化|建立|制定|提升|推进|积极采取|完善|落实|坚持|通过)"
    r"|^(?:本?公司|本?集团|本行)[^。；，]{0,26}风险管理(?:的)?目标"
    r"|^[\u3400-\u9fff]{2,26}风险管理(?:作为|遵循|目标|政策|机制|组织|架构|以)"
    r"|^针对[^，。]{2,38}，(?:本?公司|本?集团|本行)[^，。]{0,22}风险管理"
    r"|^一是(?:搭建|加强|改进|建立|完善|推进|持续|继续|坚持|落实|强化|提升|积极)"
)
RISK_LIST = re.compile(r"^一是[^；]{2,58}风险；二是[^；]{2,60}；三是.{2,100}")
SECTION_AFTER_TABLE = re.compile(r"(?m)^[ \t]*(?:[二三四五六七八九十]+[、.]|[（(][四五六七八九十][）)])")
PAGE_FOOTER = re.compile(r"[-–—]?\s*\d+\s*(?:/\s*\d+)?\s*[-–—]?")
PAGE_RUNNING = re.compile(r"^(?:(?:\d+\s*)?\S{2,24}股份有限公司|(?:20\d{2}\s*)?年度报告)(?:\s*全文|\s*\(A股\))?"
                          r"(?:\s*(?:第[一二三四五六七八九十]+章)?\s*管理层讨论与分析)?\s*\d*\s*$")
EXCLUDED_RISK_LINE = re.compile(r"^[☑√□\uf052\s]*(?:适用|不适用)(?:[☑√□\uf052\s]*(?:适用|不适用))*$")


def compact(text):
    return "".join(text.split())


def lines_with_offsets(layout):
    offset = 0
    for line in layout.splitlines(keepends=True):
        yield offset, line.rstrip()
        offset += len(line)


def clause(layout, start, limit=420, stops="。！？；"):
    # Include a complete source clause only, stopping at a real sentence boundary.
    block = layout[start:start + limit]
    end = re.search("[" + stops + "]", block)
    if end:
        return block[:end.end()].strip()
    return ""


def decimal_amount(value):
    cleaned = value.translate(str.maketrans("−－＋（）", "--+()")).replace(",", "")
    return Decimal("-" + cleaned[1:-1] if cleaned.startswith("(") else cleaned)


def sign(value):
    return "up" if value > 0 else "down" if value < 0 else None


def change_direction(text):
    directions = {
        "up" if x in {"增长", "增加", "上升", "提升", "多增"} else "down"
        for x in DIRECTION.findall(text)
    }
    directions.update(d for raw in RATE.findall(text) if (d := sign(decimal_amount(raw))))
    return next(iter(directions)) if len(directions) == 1 else None


def compared_annual_row(report_pages, index, metric):
    name = METRIC_PATTERNS[metric]
    for _, page, layout in reversed(report_pages[max(0, index - 1):index + 1]):
        if report_pages[index][1] - page > 1 or "本期数" not in layout or "上年同期数" not in layout or "变动比例" not in compact(layout):
            continue
        lines = [line.strip() for line in layout.splitlines() if line.strip()]
        for line in lines:
            head = re.match(name, line)
            if not head:
                continue
            row = ANNUAL_ROW.fullmatch(line[head.end():])
            if row:
                direction = sign(decimal_amount(row[1]) - decimal_amount(row[2]))
                if direction and direction == sign(decimal_amount(row[3])):
                    return direction, page, line
    return None


def narrative_causes(report_pages, metric, direction, is_quarter):
    matcher = re.compile(SUBJECT.pattern + r"(?P<label>" + METRIC_PATTERNS[metric] + ")")
    for i, (meta, page, layout) in enumerate(report_pages):
        for start, line in lines_with_offsets(layout):
            stripped = line.lstrip()
            match = matcher.match(compact(stripped))
            if not match:
                continue
            quote = clause(layout, start)
            flat = compact(quote)
            if not quote or not flat.startswith(compact(stripped)[:3]) or BOILERPLATE.search(flat):
                continue
            prefix = flat[:match.start("label")]
            stated_year = re.search(r"(20\d{2})年", prefix)
            if stated_year and str(meta.get("year")) != stated_year[1]:
                continue
            if is_quarter and not re.search(PERIOD + r"[，,:：]?(?:本集团|本公司|公司|集团)?(?:实现)?$", prefix):
                continue
            reason = CAUSE.search(flat, match.end())
            if not reason:
                continue
            between = flat[match.end():reason.start()]
            if NEXT_METRIC.search(between) or re.search(r"^[占比及和]|百分点|预测|预计|有望", between):
                continue
            explanation = flat[reason.end():].strip("，,:：。；")
            if len(explanation) < 5:
                continue
            direct = change_direction(between)
            result = dict(page=page, quote=quote)
            if not direct and not is_quarter and re.match(r"(?:变动|变化)原因说明", between + reason[0]):
                evidence = compared_annual_row(report_pages, i, metric)
                if evidence:
                    direct, proof_page, proof_quote = evidence
                    result.update(direction_page=proof_page, direction_quote=proof_quote)
            if direct and (not direction or direction == direct):
                yield result


def quarter_table_causes(report_pages, metric, direction):
    # Compare only table rows under a YTD/last-year-YTD header. Keep the whole
    # visual row including left-side label and right-side wrapped explanation.
    labels = METRICS[metric]
    for i, (_, page, layout) in enumerate(report_pages):
        heading_page, title = None, None
        for _, p, previous in reversed(report_pages[max(0, i - 1):i + 1]):
            if page - p > 1:
                continue
            flat = compact(previous)
            interleaved = all(word in flat for word in ("或本年累", "或上年同", "期累计数", "变动原因说明"))
            if (YTD_TABLE.search(flat) or interleaved) and (h := CAUSE_HEADING.search(flat)):
                heading_page, title = p, h[0]
                break
        if heading_page is None:
            continue
        content = layout
        if heading_page == page and (section := CAUSE_HEADING.search(layout)):
            content = layout[section.end():]
        if boundary := SECTION_AFTER_TABLE.search(content):
            content = content[:boundary.start()]
        for block in re.split(r"\n[ \t]*\n", content):
            rows = block.splitlines()
            if not 1 <= len(rows) <= 6:
                continue
            marks = list(ROW.finditer(block))
            why = CAUSE.search(compact(block))
            if len(marks) != 1 or not why:
                continue
            head = "".join(
                piece for row in rows
                if (piece := compact(re.split(r"[ \t]{2,}", row.strip(), maxsplit=1)[0]))
                and any(piece in label for label in labels)
            )
            if head not in labels:
                continue
            explanation = compact(block)[why.end():].strip("。；：")
            if len(explanation) < 6 or BOILERPLATE.search(explanation):
                continue
            data = marks[0]
            actual = sign(decimal_amount(data["current"]) - decimal_amount(data["prior"]))
            if actual and actual == sign(decimal_amount(data["rate"])) and (not direction or direction == actual):
                yield dict(page=page, quote=block.strip(), heading=title, heading_page=heading_page)


def risk_statements(layout, start, end, page, section, topic, heading_page):
    raw = layout[start:end]
    first = 0
    for offset, line in lines_with_offsets(raw):
        if line.strip() and not (PAGE_FOOTER.fullmatch(line.strip()) or PAGE_RUNNING.fullmatch(line.strip())
                                 or EXCLUDED_RISK_LINE.fullmatch(line.strip())):
            first = offset
            break
    for found in re.finditer(r"[^。！？]+[。！？]", raw[first:]):
        quote = found[0].strip()
        text = compact(quote)
        if not 22 <= len(text) <= 420 or BOILERPLATE.search(text):
            continue
        if RISK_LIST.search(text):
            weight = 100
        elif (not PURE_MEASURES.search(text) or re.search(r"承担的[^。；]{0,65}风险", text)) and RISK_PAYLOAD.search(text):
            subject = RISK_SUBJECT.search(text) or (topic is None and "风险" in text)
            if not subject:
                continue
            generic = re.match(r"[\u3400-\u9fff]{2,21}风险(?:是)?指", text)
            if generic and not re.search(r"本公司|本集团|本行", text):
                continue
            weight = 80 if topic else 70
            if re.search(r"风险(?:主要)?来自|所面临的主要.{0,6}风险", text):
                weight = 93
            elif text.count("风险") >= 3:
                weight = 90
            if generic:
                weight -= 12
        else:
            continue
        yield weight, topic or section, dict(page=page, quote=quote, heading=topic or section,
                                            heading_page=heading_page)


def risk_excerpts(report_pages):
    section, number, topic = None, None, None
    heading_page = None
    for _, page, layout in report_pages:
        if page < 4 or "目录" in compact(layout[:200]):
            continue
        block_start = 0
        for start, line in lines_with_offsets(layout):
            title = HEADING.fullmatch(line.strip())
            root = title and RISK_HEADING.fullmatch(compact(title["title"]))
            if root and compact(title["title"]) == "风险管理" and not title["dotted"]:
                root = False
            descendant = title and number and (title["dotted"] or "").startswith(number + ".")
            item = title and RISK_ITEM.fullmatch(compact(title["title"])) and (not number or descendant)
            boundary = title and (title["dotted"] or re.match(r"[（(]?[一二三四五六七八九十]+[）、)]", line.strip()))
            boundary = boundary or re.match(r"\s*第[一二三四五六七八九十]+(?:章|节)", line)
            if not (root or section and (item or boundary)):
                continue
            if section:
                yield from risk_statements(layout, block_start, start, page, section, topic, heading_page)
            block_start = start + len(line)
            heading_page = page
            if root:
                section, number, topic = title["title"], title["dotted"], None
            elif item or descendant:
                topic = title["title"]
            else:
                section, number, topic = None, None, None
        if section:
            yield from risk_statements(layout, block_start, len(layout), page, section, topic, heading_page)


def extract_management(report_pages, intent, *, metric=None, direction=None, limit=3, period_kind=None):
    """Return relevant verbatim excerpts with physical PDF page numbers."""
    if not report_pages or limit < 1 or direction not in (None, "up", "down"):
        return []
    report_type = report_pages[0][0]["type"]
    if intent == "risk" and report_type == "年报" and period_kind is None:
        unique, topics = [], set()
        for _, topic, row in sorted(risk_excerpts(report_pages), key=lambda item: -item[0]):
            if topic not in topics:
                unique.append(row)
                topics.add(topic)
        return unique[:limit]
    if intent != "cause" or metric not in METRICS or report_type not in ("年报", "季报"):
        return []
    quarter = report_type == "季报"
    if period_kind != ("year_to_date" if quarter else None):
        return []
    rows = list(narrative_causes(report_pages, metric, direction, quarter))
    if quarter:
        rows.extend(quarter_table_causes(report_pages, metric, direction))
    return list({(r["page"], compact(r["quote"])): r for r in rows}.values())[:limit]
