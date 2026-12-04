from functools import lru_cache
from itertools import groupby
from .extract import financial, narratives, fields
from .search import Search, chunks
from .store import documents, pages, DB


@lru_cache(maxsize=2)
def _engine(database, signature, strategy):
    return Search(chunks(pages(database),strategy))


def engine(database=DB, strategy="structure"):
    # Metadata edits, including titles, change the signature used by lexical and vector search.
    state = tuple((d["id"],d["sha256"],d["title"]) for d in documents(database))
    return _engine(database,state,strategy)


def query_library(question, mode="bm25", generate=False, allowed=None, k=5, strategy="structure", database=DB):
    from time import perf_counter
    from .answer import ask
    from .dividends import parse_dividend, dividend_answer
    from .management import parse_management, management_answer
    from .quarterly import parse_quarterly, quarterly_answer
    from .series import annual_yoy
    started = perf_counter()
    dividend_query = parse_dividend(question)
    if dividend_query:
        status, dividend = dividend_answer(dividend_query, documents(database), allowed, database)
        return dict(status=status, dividend=dividend, claims=[], hits=[], usage=None, api_cost_usd=0,
                    rejected_claims=0, generation="公告取数", latency_ms=round((perf_counter()-started)*1000, 2))
    quarter_query = parse_quarterly(question)
    if quarter_query:
        status, quarterly = quarterly_answer(quarter_query, documents(database), allowed, database)
        return dict(status=status, quarterly=quarterly, claims=[], hits=[], usage=None, api_cost_usd=0,
                    rejected_claims=0, generation="原表取数", latency_ms=round((perf_counter()-started)*1000, 2))
    management_query = parse_management(question)
    if management_query:
        status, management = management_answer(management_query, documents(database), allowed, database, k)
        return dict(status=status, management=management, claims=[], hits=[], usage=None, api_cost_usd=0,
                    rejected_claims=0, generation="报告原文", latency_ms=round((perf_counter()-started)*1000, 2))
    if any(term in question for term in ("同比", "去年", "上年", "上一年")):
        calculation = annual_yoy(question, documents(database), allowed, database)
        if calculation is not None:
            status = "insufficient" if "reason" in calculation else ("disclosed" if calculation.get("reported_note") else "calculated")
            return dict(status=status,
                        calculation=calculation, claims=[], hits=[], usage=None, api_cost_usd=0,
                        rejected_claims=0, generation="本地计算", latency_ms=round((perf_counter()-started)*1000, 2))
    return ask(engine(database, strategy), question, mode, generate, allowed, k)


def records(doc=None, kind="financial", database=DB):
    layouts = pages(database, doc)
    if kind == "financial":
        from .annual_summary import annual_summary
        from .quarter_extract import quarter_pdf_records
        for _, report in groupby(layouts, key=lambda row: row[0]["id"]):
            report_pages = list(report)
            meta = report_pages[0][0]
            if meta["type"] == "年报":
                for row in annual_summary(database, meta["id"], meta["sha256"], meta.get("year")):
                    yield dict(row, doc=meta["id"], company=meta["company"], source_type=meta["type"],
                               report_year=meta["year"], published=meta["published"])
            quarterly = quarter_pdf_records(database, meta, report_pages) if meta["type"] == "季报" else ()
            yield from quarterly
            verified = {(r["metric"], r["period"]) for r in quarterly}
            statement = {}
            for _, page, layout in report_pages:
                for row in financial(meta, page, layout, statement=statement):
                    if not row.get("period_kind") or (row["metric"], row["period"]) not in verified:
                        yield row
        return
    for meta,page,layout in layouts:
        if kind == "narrative":
            yield from narratives(meta,page,layout)
        elif kind == "rows":
            for line in layout.splitlines():
                cells = fields(line)
                if len(cells)>=2 and any(any(c.isdigit() for c in s) for s in cells):
                    yield dict(doc=meta["id"],page=page,cells=cells,quote=line.strip(),
                               status="版面候选行，需核对表头")
        else:
            raise ValueError("unknown record type")

