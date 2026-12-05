"""Reproduce the documented two-company agent and persistent feedback checks."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from finrag.agent.runner import run
from finrag.store import DB


BRIEF = "对比招商银行和美的集团2024年营收同比及分红安排，核对原表页码后生成简报并写入本地"
PROFIT = "检查美的集团2024年净利润"
FEEDBACK = "招商银行那次把集团净利润当成归母净利润了，以后未指定主体时同时列出集团净利润和归母净利润。"


def verify(database, output, memory):
    result = run(BRIEF, database=database, output_dir=output, memory_path=memory)
    assert result["status"] == "complete", result["gaps"]
    assert len(result["facts"]) == 4 and result["memo"]
    memo = Path(result["memo"])
    text = memo.read_text(encoding="utf8")
    assert all(token in text for token in ("招商银行", "美的集团", "2025-07-11", "2025-06-12", "#page="))
    metrics = {}
    for fact in result["facts"]:
        if fact["name"] == "query_financial_series":
            series = fact["result"]
            current = next(r for r in series["rows"] if str(r["year"]) == "2024")
            metrics[series["doc"]["company"]] = round(current["change"], 2)
    assert metrics == {"招商银行": -0.48, "美的集团": 9.44}, metrics
    before = run(PROFIT, database=database, memory_path=memory)
    assert before["status"] == "needs_input" and not memory.exists()
    learned = run(FEEDBACK, database=database, memory_path=memory)
    assert learned["feedback"]["accepted"] and memory.exists()
    after = run(PROFIT, database=database, memory_path=memory)
    assert after["status"] == "complete", after.get("gaps")
    assert any(rule["id"] == "profit_report_both" for rule in after["rules"])
    values = {r["metric"]: r["value"] for r in after["facts"][0]["result"]["rows"]}
    assert values == {"net_profit": 38757214.0, "parent_profit": 38537237.0}, values
    return {"memo": str(memo), "revenue_yoy_pct": metrics, "profit_before": before["status"],
            "profit_after": after["status"], "profit_values_thousand_cny": values,
            "applied_rule": "profit_report_both", "archived_facts": len(result["facts"])}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DB)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory() as temp:
        print(json.dumps(verify(args.database, args.output_dir, Path(temp) / "rules.json"), ensure_ascii=False, indent=2))
