"""Bounded local evidence tools for the research agent."""

from collections import defaultdict
from hashlib import sha256
import json
import re
from urllib.parse import urlsplit

import requests

from ..dividend_extract import extract_dividend
from ..dividends import is_dividend_notice
from ..extract import LABELS
from ..library import records
from ..management import management_answer, parse_management
from ..management_evidence import extract_management
from ..news import news_digest
from ..search import MODES, Search, chunks
from ..series import panel
from ..store import DB, MANIFEST, ROOT, connection, documents, ingest, pages


DOC_FIELDS = ("id", "company", "title", "year", "type", "published", "archive_date", "url", "sha256", "pages")
REPORT_TYPES = ("年报", "年报摘要", "季报", "公告", "分红实施公告", "半年报", "券商研报")
FETCH_TYPES = REPORT_TYPES[:5]
FINANCIAL_METRICS = tuple(sorted(set(LABELS.values())))
ANNUAL_TYPES = {"年报", "年报摘要"}
PUBLIC_HOST = "static.cninfo.com.cn"
PDF_PATH = re.compile(r"/finalpage/\d{4}-\d{2}-\d{2}/\d+\.pdf", re.I)
MAX_PDF_BYTES = 64 * 1024 * 1024
RISK_REQUEST = re.compile(r"(?:披露(?:了)?(?:的)?(?:哪些|什么)?(?:主要|经营)?风险|(?:主要|经营)风险"
                          r"|风险(?:因素|披露|有哪些|是什么)|^风险$)")


def spec(name, description, required, **properties):
    return dict(type="function", function=dict(name=name, description=description,
                parameters=dict(type="object", properties=properties, required=required,
                                additionalProperties=False)))


YEAR = {"type": "integer", "minimum": 1900, "maximum": 2200}
DOC = {"type": "string", "description": "由 list_documents 或 fetch_announcement 返回的资料 ID"}
COMPANY = {"type": "string", "description": "知识库或资料清单中的完整公司简称"}
REPORT_TYPE = {"type": "string", "enum": list(REPORT_TYPES)}
TOOL_SPECS = [
    spec("list_documents", "按公司、报告财年、文件类型查找已入库文档。返回出处和版本。",
         [], company=COMPANY, year=YEAR, report_type=REPORT_TYPE),
    spec("query_financial_series", "读取年报同口径金额、同比及引用页。提供财年时返回该年及同份年报的上年比较数。",
         ["doc", "metrics"], doc=DOC, metrics={"type": "array", "minItems": 1, "maxItems": 8, "uniqueItems": True,
          "items": {"type": "string", "enum": list(FINANCIAL_METRICS)},
          "description": "净利润用 net_profit，归母净利润用 parent_profit。"},
         year=YEAR, scope={"type": "string", "enum": ["集团", "母公司"]}),
    spec("search_attribution", "查管理层的明确指标归因或风险披露。一般相关段落标作 retrieval_only。",
         ["doc", "query"], doc=DOC, query={"type": "string", "maxLength": 1200},
         mode={"type": "string", "enum": list(MODES)}),
    spec("query_dividend", "提取同一财年 A 股分红实施公告的含税现金红利、登记日、除息日和发放日。",
         ["doc", "year"], doc=DOC, year=YEAR),
    spec("fetch_announcement", "仅从项目固定清单下载并校验公开 PDF。按公司、财年和资料类别选择唯一来源。",
         ["company", "year", "report_type"], company=COMPANY, year=YEAR,
         report_type={"type": "string", "enum": list(FETCH_TYPES)}),
    spec("fetch_web_news", "按主题和时间从公开新闻订阅抓取标题与导语，返回带来源的摘要。",
         [], topic={"type": "string", "maxLength": 120}, hours={"type": "integer", "enum": [24, 72, 168]},
         limit={"type": "integer", "minimum": 1, "maximum": 12}),
]


def document_ref(doc):
    return {key: doc.get(key) for key in DOC_FIELDS}


def report_matches(doc, report_type):
    if report_type == "分红实施公告":
        return is_dividend_notice(doc)
    return not report_type or doc.get("type") == report_type


def valid_year(year):
    if type(year) is not int or not 1900 <= year <= 2200:
        raise ValueError("财年须为四位整数。")


def valid_company(company):
    if not isinstance(company, str) or not company.strip() or len(company) > 60:
        raise ValueError("请使用资料库中的公司名称。")


def public_sources():
    local_catalog = json.loads((ROOT / "data/upload-catalog.json").read_text(encoding="utf8"))
    sample_catalog = json.loads(MANIFEST.read_text(encoding="utf8"))
    # Preserve the stable IDs of samples also listed in the upload registry.
    by_hash = {source["sha256"]: source for source in local_catalog}
    for source in sample_catalog:
        by_hash[source["sha256"]] = {**by_hash.get(source["sha256"], {}), **source}
    return tuple(by_hash.values())


def download_public_pdf(source):
    url = source["url"]
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or parsed.netloc != PUBLIC_HOST or not PDF_PATH.fullmatch(parsed.path)
            or parsed.query or parsed.fragment or not re.fullmatch(r"[0-9a-f]{64}", source["sha256"])):
        raise ValueError("来源清单未提供可直接核验的官方 PDF。")
    with requests.get(url, timeout=(8, 45), stream=True, allow_redirects=False) as response:
        if response.status_code != 200:
            raise ValueError("官方 PDF 未返回可读取的原件。")
        body = bytearray()
        for chunk in response.iter_content(128 * 1024):
            body.extend(chunk)
            if len(body) > MAX_PDF_BYTES:
                raise ValueError("官方 PDF 超过本机导入大小上限。")
    if not body.startswith(b"%PDF-") or sha256(body).hexdigest() != source["sha256"]:
        raise ValueError("官方 PDF 文件指纹与固定清单不符。")
    return bytes(body)


def verified_series(rows, raw_records, scope, fiscal_year):
    grouped = defaultdict(list)
    for row in rows:
        if row["scope"] != scope:
            continue
        if fiscal_year is None or str(row["year"]) in {str(fiscal_year), str(fiscal_year - 1)}:
            grouped[row["metric"], row["year"]].append(row)
    returned, conflicts = [], []
    for (metric, year), items in sorted(grouped.items()):
        trusted = [r for r in items if r["status"] == "ok" and r["value"] is not None
                   and (r["currency"] or r["unit"] == "%")]
        if len(trusted) != 1:
            conflicts.append(dict(metric=metric, year=year, reason="金额、口径或币种待确认"))
            continue
        row = trusted[0]
        if any(item["currency"] not in (None, row["currency"]) or item["unit"] != row["unit"]
               or item["value"] != row["value"] for item in items):
            conflicts.append(dict(metric=metric, year=year, reason="同一指标存在不同原值或单位"))
            continue
        excerpts = {}
        for record in raw_records:
            if (record["metric"], record["period"], record["scope"], record["unit"],
                    record["currency"], record["value"]) != (
                    metric, year, scope, row["unit"], row["currency"], row["value"]):
                continue
            quote = record.get("quote")
            if quote:
                excerpts.setdefault((record["page"], quote),
                                    dict(page=record["page"], quote=quote, header=record.get("header")))
        if not excerpts:
            conflicts.append(dict(metric=metric, year=year, reason="金额缺少可定位的原表引文"))
            continue
        returned.append(dict(row, quotes=list(excerpts.values())[:3]))
    known = {(r["metric"], r["unit"], r["currency"], int(r["year"])) for r in returned}
    for row in returned:
        if (row["metric"], row["unit"], row["currency"], int(row["year"]) - 1) not in known:
            row.update(change=None, change_unit=None, reported_note=None)
    return returned, conflicts


class ResearchTools:
    """Dispatch only the explicitly registered research tools."""

    def __init__(self, database=DB, output_dir=None):
        self.database = database

    def invoke(self, name, args):
        methods = {
            "list_documents": self.list_documents,
            "query_financial_series": self.query_financial_series,
            "search_attribution": self.search_attribution,
            "query_dividend": self.query_dividend,
            "fetch_announcement": self.fetch_announcement,
            "fetch_web_news": news_digest,
        }
        if not isinstance(name, str) or name not in methods or not isinstance(args, dict):
            return dict(status="error", error="未知工具或工具参数须为 JSON 对象。")
        try:
            return methods[name](**args)
        except TypeError:
            return dict(status="error", error="工具参数格式无效。")
        except ValueError as exc:
            return dict(status="error", error=str(exc))
        except requests.RequestException:
            return dict(status="error", error="无法连接公开披露来源。")

    def _document(self, key):
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", key):
            raise ValueError("请使用资料库返回的文档 ID。")
        doc = next((d for d in documents(self.database) if d["id"] == key), None)
        if doc is None:
            raise ValueError("资料库没有该文档。")
        return doc

    def list_documents(self, company=None, year=None, report_type=None):
        if company is not None:
            valid_company(company)
        if year is not None:
            valid_year(year)
        if report_type is not None and report_type not in REPORT_TYPES:
            raise ValueError("文件类型不在支持范围内。")
        found = [document_ref(d) for d in documents(self.database)
                 if (company is None or d.get("company") == company)
                 and (year is None or str(d.get("year")) == str(year))
                 and report_matches(d, report_type)]
        return dict(status="ok" if found else "no_evidence", documents=found)

    def query_financial_series(self, doc, metrics, year=None, scope="集团"):
        if (not isinstance(metrics, list) or not 1 <= len(metrics) <= 8
                or any(not isinstance(metric, str) or metric not in FINANCIAL_METRICS for metric in metrics)):
            raise ValueError("请提供 1 到 8 个受支持的指标。")
        if year is not None:
            valid_year(year)
        if scope not in ("集团", "母公司"):
            raise ValueError("请选择集团或母公司口径。")
        source = self._document(doc)
        result = dict(doc=document_ref(source), scope=scope)
        if source["type"] not in ANNUAL_TYPES or (year is not None and str(source["year"]) != str(year)):
            return dict(result, status="no_evidence", rows=[], reason="请选用与所问财年一致的年报。")
        raw = [r for r in records(doc, database=self.database) if r["evidence_type"] == "table"
               and r["metric"] in metrics and r["period"] and len(r["period"]) == 4]
        rows, conflicts = verified_series(panel(doc, metrics, self.database), raw, scope, year)
        missing_metrics = sorted(set(metrics) - {r["metric"] for r in rows
                                                if year is None or str(r["year"]) == str(year)})
        return dict(result, status="ok" if rows else "no_evidence", rows=rows, conflicts=conflicts,
                    missing_metrics=missing_metrics)

    def search_attribution(self, doc, query, mode="bm25"):
        if not isinstance(query, str) or not query.strip() or len(query) > 1200 or mode not in MODES:
            raise ValueError("请使用不超过 1200 字的检索问题及支持的模式。")
        source = self._document(doc)
        layouts = pages(self.database, doc)
        result = dict(doc=document_ref(source), mode=mode)
        parsed = parse_management(query)
        requested_years = set(re.findall(r"(?<!\d)((?:19|20)\d{2})年", query))
        if not parsed and not requested_years and source["year"] and source["company"]:
            parsed = parse_management(f"{source['company']}{source['year']}年{query.strip()}")
        if parsed:
            status, answer = management_answer(parsed, [source], [doc], self.database, 3)
            if status == "management_evidence":
                return dict(result, status="ok", evidence_status="confirmed_attribution",
                            intent=parsed[1], quotes=answer["quotes"])
            return dict(result, status="no_evidence", evidence_status="insufficient",
                        quotes=[], reason=answer["reason"])
        if (RISK_REQUEST.search("".join(query.split())) and source["type"] == "年报"
                and requested_years <= {str(source["year"])}):
            quotes = extract_management(layouts, "risk")
            original = {page: "".join(text.split()) for _, page, text in layouts}
            quotes = [q for q in quotes if "".join(q["quote"].split()) in original.get(q["page"], "")]
            if quotes:
                return dict(result, status="ok", evidence_status="confirmed_attribution", intent="risk", quotes=quotes)
        ranked = Search(chunks(layouts, strategy="fixed", tables=False)).rank(query, mode, k=3)
        quotes = [dict(page=hit.page, quote=hit.text, chunk=hit.key) for hit in ranked]
        return dict(result, status="ok" if quotes else "no_evidence", evidence_status="retrieval_only", quotes=quotes)

    def query_dividend(self, doc, year):
        valid_year(year)
        source = self._document(doc)
        result = dict(doc=document_ref(source), scope="A股")
        if not is_dividend_notice(source) or str(source["year"]) != str(year):
            return dict(result, status="no_evidence", fields=[], reason="请选择所问财年的 A 股分红实施公告。")
        fields = extract_dividend(pages(self.database, doc))
        return dict(result, status="ok" if fields else "no_evidence", fields=fields)

    def fetch_announcement(self, company, year, report_type):
        valid_company(company)
        valid_year(year)
        if report_type not in FETCH_TYPES:
            raise ValueError("仅可补全来源清单支持的正式披露。")
        matches = [row for row in public_sources() if row["company"] == company and row["year"] == year
                   and report_matches(row, report_type)]
        if len(matches) != 1:
            return dict(status="no_evidence", reason="固定来源清单未给出唯一的公司、财年及资料类型。")
        source = matches[0]
        existing = documents(self.database)
        saved = next((d for d in existing if d["sha256"] == source["sha256"]), None)
        if saved:
            if (saved["company"], str(saved["year"]), saved["type"]) != (company, str(year), source["type"]):
                raise ValueError("已入库版本的公司、财年或类型与正式披露清单有冲突。")
            with connection(self.database) as db:
                blob = db.execute("SELECT pdf FROM documents WHERE id=?", (saved["id"],)).fetchone()
            if blob and sha256(blob[0]).hexdigest() == source["sha256"]:
                return dict(status="ok", doc=document_ref(dict(saved, url=source["url"])), imported=False)
            raise ValueError("本地 PDF 文件指纹与清单不符。")
        target_id = source.get("id") or source["sha256"][:20]
        if any(d["id"] == target_id for d in existing):
            raise ValueError("文档 ID 已用于另一份资料。")
        pdf = download_public_pdf(source)
        ingested = ingest(pdf, dict(source, id=target_id), self.database)
        return dict(status="ok", doc=document_ref(ingested), imported=True)
