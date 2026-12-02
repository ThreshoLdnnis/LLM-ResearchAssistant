"""Compare third-quarter answers to independently read PDF table cells."""
import argparse
from collections import Counter
import csv
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

from finrag.library import query_library
from finrag.store import DB, ROOT, connection, documents


LABELS = {
    "revenue": "营业收入",
    "parent_profit": "归母净利润",
    "operating_cash_flow": "经营现金流净额",
}
PERIOD_PHRASES = {
    "quarter": "第三季度单季",
    "year_to_date": "前三季度累计",
}
STATUSES = {"disclosed": "quarter_disclosed", "not_disclosed": "quarter_unavailable"}
REFERENCE = ROOT / "results/quarter-reference.csv"


def load_reference():
    with REFERENCE.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def decimal(value):
    return Decimal(str(value)) if value not in ("", None) else None


def source_documents(reference, database):
    sources = {doc["sha256"]: doc for doc in documents(database)}
    required = {row["sha256"]: row for row in reference}
    with connection(database) as db:
        for digest, expected in required.items():
            doc = sources.get(digest)
            if not doc or (doc["company"], str(doc["year"]), doc["type"]) != (expected["company"], expected["year"], "季报"):
                raise ValueError(f"库内缺少匹配的三季报：{expected['company']}")
            original = db.execute("SELECT pdf FROM documents WHERE id=?", (doc["id"],)).fetchone()[0]
            if sha256(original).hexdigest() != digest:
                raise ValueError(f"PDF 哈希不符：{expected['company']}")
    return sources


def assess(ref, result, expected_doc):
    payload = result.get("quarterly") or {}
    rows = payload.get("rows", [])
    row = rows[0] if len(rows) == 1 else {}
    marker = ref["disclosure_note"]
    missing_values = (row.get("amount_raw"), row.get("yoy_raw"))
    missing_evidence = {
        "不适用": lambda: missing_values == ("不适用", "不适用"),
        "破折号": lambda: all(value and set(value) <= set("-—–−－") for value in missing_values),
        "现金流量净额表仅列本年及上年1至9月累计": lambda: bool(row.get("amount_note") and row.get("header")),
    }
    checks = {
        "status": result["status"] == STATUSES[ref["value_status"]],
        "source": bool(row and payload["doc"] == expected_doc == row.get("doc")
                       and payload["company"] == ref["company"] == row.get("company")),
        "period_and_metric": (row.get("period_kind"), row.get("period"), row.get("metric")) ==
                             (ref["period_kind"], ref["period"], ref["metric"]),
        "scope_currency_unit": (row.get("scope"), row.get("currency"), row.get("unit")) ==
                               (ref["scope"], ref["currency"], ref["unit"]),
        "amount": row.get("value_status") == ref["value_status"] and decimal(row.get("value")) == decimal(ref["value"]),
        "reported_yoy": bool(row) and decimal(row.get("reported_yoy_pct")) == decimal(ref["reported_yoy_pct"])
                        and not row.get("reported_yoy_text"),
        "reported_prior_amount": decimal(row.get("previous_value")) == decimal(ref["previous_value"]),
        "absence_evidence": ref["value_status"] != "not_disclosed" or missing_evidence[marker](),
        "page_evidence": row.get("page") == int(ref["page"]) and row.get("header_page") == int(ref["header_page"])
                         and bool(row.get("quote") and row.get("header")),
        "no_llm_call": result.get("usage") is None and result.get("api_cost_usd") == 0,
    }
    fields = ("period", "period_kind", "metric", "value_status", "value", "reported_yoy_pct", "reported_yoy_text",
              "previous_value", "amount_raw", "yoy_raw", "amount_note", "scope", "currency", "unit",
              "page", "header_page", "currency_pages")
    return {"query_status": result["status"], "correct": all(checks.values()), "checks": checks,
            "actual": {field: row[field] for field in fields if field in row},
            **({"reason": payload["reason"]} if payload.get("reason") else {})}


def evaluate(database):
    reference = load_reference()
    sources = source_documents(reference, database)
    counts = Counter()
    cases = []
    for ref in reference:
        q = f"{ref['company']}{ref['year']}年{PERIOD_PHRASES[ref['period_kind']]}{LABELS[ref['metric']]}及同比是多少？"
        result = query_library(q, database=database)
        outcome = assess(ref, result, sources[ref["sha256"]]["id"])
        cases.append({"question": q, "expected": ref, **outcome})
        counts[f"{ref['value_status']}_total"] += 1
        counts[f"{ref['value_status']}_correct"] += int(outcome["correct"])
    return {"documents": len({ref["sha256"] for ref in reference}), "cases_total": len(cases),
            "cases_correct": sum(c["correct"] for c in cases), "counts": dict(counts), "cases": cases}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DB)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = evaluate(args.database)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print({key: value for key, value in report.items() if key != "cases"})
