"""Check management evidence and abstention against reviewed annual and Q3 disclosures."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from unicodedata import normalize

from finrag.library import engine, query_library
from finrag.store import DB, ROOT, connection, documents


REFERENCE = ROOT / "results/management-reference.json"


def compact(text):
    return "".join(normalize("NFKC", text or "").split())


def references(database):
    cases = json.loads(REFERENCE.read_text(encoding="utf-8"))
    known = {doc["sha256"]: doc for doc in documents(database)}
    digests = {case["source"]["sha256"] for case in cases} | {case["allowed_sha256"] for case in cases if "allowed_sha256" in case}
    with connection(database) as db:
        for digest in digests:
            if digest not in known:
                raise ValueError(f"缺少公告原件：{digest}")
            payload = db.execute("SELECT pdf FROM documents WHERE id=?", (known[digest]["id"],)).fetchone()[0]
            if sha256(payload).hexdigest() != digest:
                raise ValueError(f"PDF 哈希不符：{known[digest]['title']}")
    return cases, known


def anchor_matches(support, extracts):
    matches = []
    for claim in support:
        for phrase in claim["contains"]:
            origins = sorted({e["via"] for e in extracts
                              if e["page"] == claim["page"] and compact(phrase) in compact(e["quote"])})
            matches.append({"page": claim["page"], "phrase": phrase, "matched": bool(origins), "via": origins})
    return matches


def assess(case, doc, layouts, result):
    disclosure = result.get("management") or {}
    quotes = disclosure.get("quotes", [])
    checks = {
        "status": case["expected"] == result["status"],
        "no_llm_call": result.get("usage") is None and result.get("api_cost_usd") == 0,
    }
    exact = []
    if case["expected"] == "management_evidence":
        checks["source_scope"] = (disclosure.get("company"), disclosure.get("year"), disclosure.get("doc"),
                                  disclosure.get("intent")) == (case["company"], case["year"], doc["id"], case["intent"])
        exact = [dict(e, via="quote") for e in quotes
                 if compact(e["quote"]) and compact(e["quote"]) in layouts.get(e["page"], "")]
        headings = [dict(page=e["heading_page"], quote=e["heading"], via="heading") for e in exact
                    if e.get("heading_page") and compact(e.get("heading"))
                    and compact(e["heading"]) in layouts.get(e["heading_page"], "")]
        checks["exact_citations"] = bool(exact) and len(exact) == len(quotes)
        checks["exact_headings"] = len(headings) == sum(bool(e.get("heading")) for e in quotes)
        coverage = anchor_matches(case["support"], exact + headings)
        checks["reviewed_evidence"] = bool(coverage) and all(a["matched"] for a in coverage)
    else:
        checks["no_unsupported_quote"] = bool(disclosure.get("reason")) and not quotes
        coverage = []
    return {"status": result["status"], "correct": all(checks.values()), "checks": checks, "anchor_checks": coverage,
            "quotes": quotes, **({"reason": disclosure["reason"]} if disclosure.get("reason") else {})}


def evaluate(database, compare_bm25=False):
    cases, known = references(database)
    layouts = {}
    results = []
    sent = Counter()
    baseline = engine(database) if compare_bm25 else None
    for case in cases:
        doc = known[case["source"]["sha256"]]
        if doc["id"] not in layouts:
            with connection(database) as db:
                layouts[doc["id"]] = {p: compact(t) for p, t in db.execute(
                    "SELECT page,layout FROM pages WHERE doc=?", (doc["id"],))}
        allowed = [known[case["allowed_sha256"]]["id"]] if "allowed_sha256" in case else None
        result = query_library(case["question"], database=database, allowed=allowed)
        outcome = assess(case, doc, layouts[doc["id"]], result)
        results.append({"expected": case, **outcome})
        category = case["intent"] if case["support"] else "abstention"
        sent[f"{category}_total"] += 1
        sent[f"{category}_correct"] += int(outcome["correct"])
        if case["support"]:
            anchors = outcome["anchor_checks"]
            sent["anchors_total"] += len(anchors)
            sent["anchors_matched"] += sum(a["matched"] for a in anchors)
            if outcome["checks"]["source_scope"] and outcome["checks"]["exact_citations"]:
                sent["exact_evidence_cases"] += 1
            if outcome["checks"]["source_scope"] and outcome["checks"]["exact_citations"] and outcome["checks"]["exact_headings"]:
                sent["exact_evidence_and_heading_cases"] += 1
            if baseline:
                k = 5 if case["intent"] == "risk" else 3
                hits = baseline.rank(case["question"], "bm25", k=k, allowed=[doc["id"]])
                baseline_match = anchor_matches(case["support"], [
                    {"page": h.page, "quote": h.text, "via": "chunk"} for h in hits])
                results[-1]["bm25"] = {"k": k, "pages": [h.page for h in hits], "anchor_checks": baseline_match}
                sent["bm25_anchors_matched"] += sum(a["matched"] for a in baseline_match)
                sent["bm25_full_coverage_cases"] += int(all(a["matched"] for a in baseline_match))
    return {"cases_total": len(cases), "cases_correct": sum(r["correct"] for r in results), "counts": dict(sent),
            "cases": results}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DB)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--compare-bm25", action="store_true")
    args = parser.parse_args()
    report = evaluate(args.database, args.compare_bm25)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print({key: value for key, value in report.items() if key != "cases"})
