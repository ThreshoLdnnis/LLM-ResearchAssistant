"""Repeat one prespecified company's queries in a fresh, isolated library."""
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
SOURCES = {
    "洋河股份": SOURCE,
    "泸州老窖": dict(company="泸州老窖", title="泸州老窖2024年年度报告", year=2024, type="年报",
                   published="2025-04-28", url="https://static.cninfo.com.cn/finalpage/2025-04-28/1223350383.pdf",
                   sha256="4c8ab78fac56032945e2ad789fddbc5b6e254251f497eb20c04b73016a03b4de"),
}


def predict(pdf, meta=SOURCE):
    with TemporaryDirectory() as folder:
        db = Path(folder) / "holdout.sqlite"
        source = ingest(pdf, meta, db)
        predictions = {}
        for label in METRICS:
            question = f"{meta['company']}{meta['year']}年合并{label}同比增长了多少？"
            result = query_library(question, database=db)
            predictions[label] = dict(question=question, status=result["status"], calculation=result["calculation"])
        return dict(source=meta, pages=source["pages"], predictions=predictions)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", type=Path)
    parser.add_argument("--company", choices=SOURCES, default="洋河股份")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.pdf:
        pdf = args.pdf.read_bytes()
    else:
        response = requests.get(SOURCES[args.company]["url"], timeout=(10, 90))
        response.raise_for_status()
        pdf = response.content
    output = predict(pdf, SOURCES[args.company])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
