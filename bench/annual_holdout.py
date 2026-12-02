"""Repeat the prespecified Yanghe queries in a fresh, isolated library."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import requests

from finrag.library import query_library
from finrag.store import ingest

SOURCE = dict(company="洋河股份", title="洋河股份2024年年度报告", year=2024, type="年报",
              published="2025-04-29", url="https://static.cninfo.com.cn/finalpage/2025-04-29/1223370519.PDF",
              sha256="436928c6acaac79332794412514d191c7e60451e2c093e91a954aebfbde379a2")
METRICS = ("营业收入", "归母净利润", "经营现金流净额")


def predict(pdf):
    with TemporaryDirectory() as folder:
        db = Path(folder) / "holdout.sqlite"
        source = ingest(pdf, SOURCE, db)
        predictions = {}
        for label in METRICS:
            question = f"洋河股份2024年合并{label}同比增长了多少？"
            result = query_library(question, database=db)
            predictions[label] = dict(question=question, status=result["status"], calculation=result["calculation"])
        return dict(source=SOURCE, pages=source["pages"], predictions=predictions)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.pdf:
        pdf = args.pdf.read_bytes()
    else:
        response = requests.get(SOURCE["url"], timeout=(10, 90))
        response.raise_for_status()
        pdf = response.content
    output = predict(pdf)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
