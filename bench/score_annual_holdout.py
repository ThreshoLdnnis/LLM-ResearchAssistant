"""Score saved predictions without exposing the reference to the query engine."""
import argparse
import csv
from decimal import Decimal, ROUND_HALF_UP
import json
from pathlib import Path


def score(bundle, reference):
    predictions = bundle["predictions"]
    cases = {}
    for ref in reference:
        label = ref["指标"]
        result = predictions[label]
        calc = result["calculation"]
        if result["status"] != "calculated":
            cases[label] = result["status"]
            continue
        correct = (calc["company"] == bundle["source"]["company"] and calc["scope"] == ref["主体"]
                   and Decimal(str(calc["change"])).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
                   == Decimal(ref["年度同比百分比"]))
        for key, year in (("current", "2024"), ("previous", "2023")):
            row = calc[key]
            correct = correct and (row["year"] == year and Decimal(str(row["value"])) == Decimal(ref[year + "年金额"])
                                   and (row["scope"], row["currency"], row["unit"]) == (ref["主体"], ref["币种"], ref["单位"])
                                   and int(ref["PDF物理页"]) in row["pages"])
        cases[label] = "matched" if correct else "mismatch"
    if not cases or set(cases) != set(predictions):
        raise ValueError("Reference and predictions must cover the same metrics")
    return dict(correct=sum(v == "matched" for v in cases.values()), total=len(cases), cases=cases)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("predictions", type=Path)
    parser.add_argument("reference", type=Path)
    args = parser.parse_args()
    bundle = json.loads(args.predictions.read_text(encoding="utf8"))
    with args.reference.open(encoding="utf-8-sig", newline="") as f:
        print(json.dumps(score(bundle, csv.DictReader(f)), ensure_ascii=False))
