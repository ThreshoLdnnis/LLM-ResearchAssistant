"""Check A-share annual distributions against independently transcribed notices."""
import argparse
from collections import Counter
import csv
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import re
from unicodedata import normalize

from finrag.library import query_library
from finrag.store import DB, ROOT, connection, documents


REFERENCE = ROOT / "results/dividend-reference.csv"
DATE_TERMS = {
    "record_date": r"股权登记日",
    "ex_date": r"(?:除权\(息\)日|除权除息日|除息日)",
    "payment_date": r"(?:现金红利发放日|现金红利(?:将)?于.*?(?:划入|派发))",
}
BASE_FIELDS = ("gross_cash", "per_share", *DATE_TERMS)


def compact(text):
    return "".join(normalize("NFKC", text or "").split())


def load_reference():
    with REFERENCE.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def verified_sources(database, reference):
    by_hash = {doc["sha256"]: doc for doc in documents(database)}
    verified = {}
    with connection(database) as db:
        for ref in reference:
            doc = by_hash.get(ref["sha256"])
            if not doc or (doc["company"], str(doc["year"]), doc["type"]) != (ref["company"], ref["year"], "公告"):
                raise ValueError(f"库内缺少匹配的年度派息实施公告：{ref['company']}")
            original = db.execute("SELECT pdf FROM documents WHERE id=?", (doc["id"],)).fetchone()[0]
            if sha256(original).hexdigest() != ref["sha256"]:
                raise ValueError(f"PDF 哈希不符：{ref['company']}")
            layouts = {p: compact(t) for p, t in db.execute("SELECT page, layout FROM pages WHERE doc=?", (doc["id"],))}
            verified[ref["company"]] = doc, layouts
    return verified


def amount_matches(text, expected_amount, shares):
    share_label = r"(?:1)?" if shares == 1 else r"(?:10|十)"
    # Accept both "每股派发现金红利2元" and "每股现金红利人民币2元".
    pattern = rf"每{share_label}股[^\d、，,。；;]{{0,22}}?(\d+(?:\.\d+)?)元"
    return any(Decimal(amount) == Decimal(expected_amount) for amount in re.findall(pattern, text))


def date_matches(text, date):
    year, month, day = map(int, date.split("-"))
    date_pattern = rf"{year}(?:年0?{month}月0?{day}日|/0?{month}/0?{day}(?!\d)|-0?{month}-0?{day}(?!\d))"
    return bool(re.search(date_pattern, text))


def check_field(ref, key, field, layouts):
    if not field:
        return {"present": False}
    quote = compact(field.get("quote"))
    heading = compact(field.get("header"))
    page = field.get("page")
    on_page = layouts.get(page, "")
    if key in DATE_TERMS:
        expected = ref[key]
        allowed_pages = ref[{"record_date": "record_pages", "ex_date": "ex_pages", "payment_date": "payment_pages"}[key]]
        return {
            "date": field.get("value") == expected,
            "citation_page": page in {int(p) for p in allowed_pages.split("|")},
            "citation_support": date_matches(quote, expected) and date_matches(on_page, expected)
                                and bool(re.search(DATE_TERMS[key], quote + heading)),
        }
    src_amount = ref["gross_amount"]
    src_shares = int(ref["gross_shares"])
    expected_shares = {"gross_cash": src_shares, "per_share": 1, "per_ten": 10}[key]
    expected = Decimal(ref["per_share"]) * expected_shares
    amount = field.get("amount")
    return {
        "tax_basis_currency_unit": (field.get("tax_basis"), field.get("currency"), field.get("shares")) ==
                                    (ref["tax_basis"], ref["currency"], expected_shares),
        "amount": amount is not None and Decimal(str(amount)) == expected,
        "citation_page": page in {int(p) for p in ref["gross_pages"].split("|")},
        "citation_support": amount_matches(quote, src_amount, src_shares) and amount_matches(on_page, src_amount, src_shares),
    }


def assess(database, ref, source, question, expected_fields):
    doc, layouts = source
    result = query_library(question, database=database)
    payload = result.get("dividend") or {}
    fields = payload.get("fields", [])
    found = {f["key"]: f for f in fields}
    checks = {
        "status": result["status"] == "dividend_disclosed",
        "source_and_scope": (payload.get("doc"), payload.get("company"), payload.get("year"), payload.get("scope")) ==
                            (doc["id"], ref["company"], int(ref["year"]), ref["scope"]),
        "field_set": len(found) == len(fields) and set(found) == set(expected_fields),
        "no_llm_call": result.get("usage") is None and result.get("api_cost_usd") == 0,
    }
    field_checks = {key: check_field(ref, key, found.get(key), layouts) for key in expected_fields}
    return {"question": question, "query_status": result["status"],
            "correct": all(checks.values()) and all(all(c.values()) for c in field_checks.values()),
            "checks": checks, "field_checks": field_checks, "actual": fields,
            **({"reason": payload["reason"]} if payload.get("reason") else {})}


def evaluate(database):
    reference = load_reference()
    sources = verified_sources(database, reference)
    cases = []
    targeted = []
    counts = Counter()
    for ref in reference:
        th = f"{ref['company']}{ref['year']}年度A股"
        src = sources[ref["company"]]
        outcome = assess(database, ref, src, th + "分红实施方案是什么？", BASE_FIELDS)
        cases.append({"expected": ref, **outcome})
        for key in BASE_FIELDS:
            counts[f"{key}_total"] += 1
            counts[f"{key}_correct"] += int(outcome["checks"]["source_and_scope"]
                                           and all(outcome["field_checks"][key].values()))
        for phrase, fields in (
            ("每10股派多少？", ("gross_cash", "per_ten")),
            ("现金红利发放日是哪天？", ("payment_date",)),
        ):
            targeted.append(assess(database, ref, src, th + phrase, fields))
    negatives = []
    for q in ("招商银行2024年度H股分红实施方案是什么？", "贵州茅台2023年度A股分红实施方案是什么？"):
        result = query_library(q, database=database)
        payload = result.get("dividend") or {}
        negatives.append({"question": q, "status": result["status"],
                          "correct": result["status"] == "insufficient" and bool(payload.get("reason")) and not payload.get("fields")})
    return {"documents": len(reference), "complete_correct": sum(case["correct"] for case in cases),
            "core_fields_total": len(reference) * len(BASE_FIELDS),
            "core_fields_correct": sum(counts[f"{key}_correct"] for key in BASE_FIELDS),
            "core_counts": dict(counts), "targeted_total": len(targeted),
            "targeted_correct": sum(case["correct"] for case in targeted),
            "rejection_total": len(negatives), "rejection_correct": sum(case["correct"] for case in negatives),
            "cases": cases, "targeted_cases": targeted, "rejection_cases": negatives}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DB)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = evaluate(args.database)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print({key: value for key, value in report.items() if key not in {"cases", "targeted_cases", "rejection_cases"}})
