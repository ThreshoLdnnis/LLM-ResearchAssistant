import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from finrag.agent.runner import model_plan, run


class AgentRunnerTests(unittest.TestCase):
    @patch("finrag.agent.runner.requests.post")
    def test_model_tool_response_round_trip(self, post):
        session = Mock(receipts=[])
        session.call.return_value = {"status": "ok"}
        args = {"doc": "cmb-div", "year": 2024}
        tool_call = {"id": "supported-call", "type": "function", "function":
                     {"name": "query_dividend", "arguments": json.dumps(args)}}
        first = Mock()
        first.json.return_value = {"choices": [{"message": {"tool_calls": [tool_call]}}]}
        last = Mock()
        last.json.return_value = {"choices": [{"message": {"content": "模型草稿"}}]}
        post.side_effect = [first, last]
        rules = [{"id": "source_period_match", "instruction": "核对财年"}]
        self.assertEqual(model_plan(session, "查询分红", rules), "模型草稿")
        session.call.assert_called_once_with("query_dividend", args)
        transcript = post.call_args.kwargs["json"]["messages"]
        self.assertIn("核对财年", transcript[0]["content"])
        self.assertEqual(transcript[-1]["tool_call_id"], "supported-call")
        self.assertEqual(json.loads(transcript[-1]["content"]), {"status": "ok"})

    def test_unsupported_scope_does_not_run_tools_or_archive(self):
        with tempfile.TemporaryDirectory() as temp:
            db = Path(temp) / "test.sqlite"
            out = Path(temp) / "memos"
            for q in ("招商银行2024年H股分红并写入本地",
                      "美的集团2024年前三季度营收同比并写入本地",
                      "招商银行2024年度分红并写入飞书"):
                with self.subTest(q=q), patch("finrag.agent.runner.offline_plan") as plan:
                    self.assertEqual(run(q, database=db, output_dir=out)["status"], "needs_input")
                    plan.assert_not_called()
                    self.assertFalse(out.exists())
