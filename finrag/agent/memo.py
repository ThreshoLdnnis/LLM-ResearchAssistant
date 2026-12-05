"""Format checked research receipts and archive them as local Markdown."""

from decimal import Decimal, InvalidOperation
import html
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.parse import quote, urlsplit, urlunsplit
from uuid import uuid4


DOC_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")
HASH = re.compile(r"[a-fA-F0-9]{64}")
SOURCE_HOST = re.compile(r"(?:[a-zA-Z0-9-]+\.)+[a-zA-Z][a-zA-Z0-9-]*")


def text(value):
    """Keep source and question text inert in both prose and tables."""
    value = html.escape(str(value if value is not None else "—"), quote=False)
    value = re.sub(r"([\\`*_\[\]#~+!|{}])", r"\\\1", value)
    value = re.sub(r"^-(?=\s)", r"\\-", value)
    value = re.sub(r"(?i)\b((?:https?|file|mailto)):", r"\1&#58;", value)
    return re.sub(r"(?i)\bwww\.", "www&#46;", value).replace("@", "&#64;")


def cell(value):
    return text(" ".join(str(value if value is not None else "—").split()))


def original_pdf(url, page=None):
    if not isinstance(url, str) or any(ch.isspace() or ord(ch) < 32 for ch in url):
        return None
    try:
        source = urlsplit(url)
        if (source.scheme != "https" or not SOURCE_HOST.fullmatch(source.netloc)
                or not source.hostname or not source.path):
            return None
        path = quote(source.path, safe="/-_.~%")
        query = quote(source.query, safe="=&-_.~%")
        fragment = f"page={page}" if page else ""
        return urlunsplit((source.scheme, source.netloc, path, query, fragment))
    except ValueError:
        return None


def valid_page(doc, page):
    return type(page) is int and 0 < page <= doc["pages"]


def source_ref(doc, page):
    identifier = doc["id"]
    local = f"`/pdf/{identifier}#page={page}`"
    url = original_pdf(doc.get("url"), page)
    return f"{local} · [公开 PDF](<{url}>)" if url else local


def page_refs(doc, pages):
    return "、".join(source_ref(doc, page) for page in sorted({p for p in pages if valid_page(doc, p)}))


def formatted_number(value, *, signed=False):
    try:
        amount = Decimal(str(value))
        if amount.is_finite():
            return format(amount, "+,f" if signed else ",f")
    except InvalidOperation:
        pass
    return "—"


def financial_table(group):
    lines = [
        "## 年度财务指标",
        "",
        "| 公司 | 指标 | 期间 | 主体 | 币种 | 原单位 | 金额 | 同比 | 原文页 |",
        "| --- | --- | --- | --- | --- | --- | ---: | ---: | --- |",
    ]
    meanings = set()
    for doc, result in group:
        for row in result["rows"]:
            meanings.add(row.get("metric"))
            period = row.get("period") or f'{row["year"]} 年度'
            if row.get("comparison_basis"):
                period += f'（{row["comparison_basis"]}）'
            change = row.get("reported_note")
            if row.get("change") is not None and row.get("change_unit"):
                change = f'{formatted_number(row["change"], signed=True)}{row["change_unit"]}'
            currency = "人民币" if row.get("currency") == "CNY" else row.get("currency")
            refs = page_refs(doc, row["pages"])
            values = [doc["company"], row["label"], period, row.get("scope"), currency, row["unit"],
                      formatted_number(row["value"]), change]
            lines.append("| " + " | ".join([*(cell(value) for value in values), refs or "—"]) + " |")
    if {"net_profit", "parent_profit"} <= meanings:
        lines.extend(["", "合并净利润包含少数股东损益，归母净利润为归属于母公司股东的部分。"])
    return lines


def divergence_notes(group):
    scopes_units = {}
    for doc, result in group:
        for row in result["rows"]:
            key = row.get("metric"), row.get("period") or str(row["year"])
            scopes_units.setdefault(key, {})[doc["id"]] = (
                row.get("scope"), row.get("currency"), row.get("unit"),
                row.get("comparison_basis"),
            )
    if any(len(set(observations.values())) > 1 for observations in scopes_units.values()):
        return ["跨公司记录保留各报告的主体、币种、原单位和比较基准，表中金额按原单位列示。"]
    return []


def quotation(value):
    return [f"> {text(line)}" for line in value.splitlines()]


def dividend_section(group):
    lines = ["## A 股年度分红实施"]
    for doc, result in group:
        lines.extend(["", f'### {cell(doc["company"])} · 所属财年 {cell(doc.get("year"))}'])
        for field in result["fields"]:
            refs = page_refs(doc, [field["page"], field.get("heading_page")])
            basis = f'（{cell(field["source_basis"])}）' if field.get("source_basis") else ""
            lines.append(f'- **{cell(field["label"])}**　{cell(field["value"])}{basis}　{refs}')
            if field.get("quote"):
                lines.extend(f"  {line}" for line in quotation(field["quote"]))
    return lines


def attribution_section(group):
    lines = ["## 公司披露原文"]
    for doc, result in group:
        lines.extend(["", f'### {cell(doc["company"])} · {cell(doc["title"])}'])
        for citation in result["quotes"]:
            main_page = citation["page"]
            caption = cell(citation.get("heading") or "报告原文")
            lines.extend(["", f'**{caption}**　{source_ref(doc, main_page)}', "",
                          *quotation(citation["quote"])])
            heading_page = citation.get("heading_page")
            if valid_page(doc, heading_page) and heading_page != main_page:
                lines.extend(["", f"章节标题页　{source_ref(doc, heading_page)}"])
            direction = citation.get("direction_quote")
            if direction and direction != citation["quote"]:
                direction_page = citation.get("direction_page")
                caption = "变动方向依据"
                if valid_page(doc, direction_page):
                    if direction_page in (main_page, heading_page):
                        caption += f" · PDF 第 {direction_page} 页"
                    else:
                        caption += f"　{source_ref(doc, direction_page)}"
                lines.extend(["", caption, "", *quotation(direction)])
    return lines


def render_research_memo(question, receipts, *, gaps=()):
    groups = {"query_financial_series": [], "query_dividend": [], "search_attribution": []}
    sources = {}
    for receipt in receipts:
        name = receipt["name"]
        if name not in groups:
            continue
        result = receipt["result"]
        doc = result.get("doc")
        if (not doc or not DOC_ID.fullmatch(doc.get("id", "")) or type(doc.get("pages")) is not int
                or doc["pages"] < 1):
            raise ValueError("研究记录缺少有效的文档标识或页数")
        identifier = doc["id"]
        if identifier in sources and sources[identifier].get("sha256") != doc.get("sha256"):
            raise ValueError("同一文档标识对应多份原件")
        sources[identifier] = doc
        groups[name].append((doc, result))

    lines = ["# 研究备忘录", "", "## 研究问题", "", *quotation(question)]
    if financial := groups["query_financial_series"]:
        lines.extend(["", *financial_table(financial)])
        if warnings := divergence_notes(financial):
            lines.extend(["", *warnings])
    if dividend := groups["query_dividend"]:
        lines.extend(["", *dividend_section(dividend)])
    if attribution := groups["search_attribution"]:
        lines.extend(["", *attribution_section(attribution)])
    if gaps:
        lines.extend(["", "## 证据缺口", "", *(f"- {cell(gap)}" for gap in gaps)])
    if sources:
        lines.extend(["", "## 原始报告", ""])
        for identifier, doc in sorted(sources.items()):
            source = f'- **{cell(doc["company"])} · {cell(doc["title"])}**　`{identifier}`'
            if doc.get("published"):
                source += f' · 披露日 {cell(doc["published"])}'
            if link := original_pdf(doc.get("url")):
                source += f" · [公开 PDF 原件](<{link}>)"
            if HASH.fullmatch(doc.get("sha256") or ""):
                source += f' · SHA-256 `{doc["sha256"]}`'
            lines.append(source)
    return "\n".join(lines) + "\n"


def write_research_memo(question, receipts, directory, *, gaps=()) -> Path:
    """Publish a new, fully written file without replacing any prior archive."""
    content = render_research_memo(question, receipts, gaps=gaps)
    folder = Path(os.path.abspath(directory))
    if folder.resolve() != folder:
        raise ValueError("备忘录目录不得指向其他目录")
    folder.mkdir(parents=True, exist_ok=True)

    temp_path = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=folder,
                                prefix=".memo-", suffix=".tmp", delete=False) as stream:
            temp_path = Path(stream.name)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        for _ in range(3):
            target = folder / f"research-{uuid4().hex}.md"
            try:
                os.link(temp_path, target)
                return target
            except FileExistsError:
                continue
        raise FileExistsError("备忘录文件名冲突")
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
