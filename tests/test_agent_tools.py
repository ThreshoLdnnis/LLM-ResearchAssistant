from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

import pymupdf

from finrag.agent.tools import ResearchTools, download_public_pdf, verified_series


class ResearchToolsTests(unittest.TestCase):
    def test_fetch_is_hash_pinned_and_idempotent(self):
        with pymupdf.open() as pdf:
            pdf.new_page().insert_text((25, 42), "Published annual financial report for fixture company.")
            blob = pdf.tobytes()
        source = dict(id="public-fixture", company="样例", type="年报", year=2024, title="2024 年度报告",
                      published="2025-03-20", url="https://static.cninfo.com.cn/finalpage/2025-03-20/12345.PDF",
                      sha256=sha256(blob).hexdigest())
        response = MagicMock(status_code=200)
        response.__enter__.return_value = response
        response.iter_content.return_value = iter((blob[:20], blob[20:]))
        with TemporaryDirectory() as directory, patch("finrag.agent.tools.public_sources", return_value=[source]), patch(
            "finrag.agent.tools.requests.get", return_value=response
        ) as request:
            registry = ResearchTools(Path(directory) / "library.sqlite")
            args = dict(company="样例", year=2024, report_type="年报")
            self.assertEqual(registry.invoke("fetch_announcement", dict(args, url="https://example.com"))["status"], "error")
            request.assert_not_called()
            added = registry.invoke("fetch_announcement", args)
            self.assertTrue(added["imported"])
            self.assertEqual(added["doc"]["sha256"], source["sha256"])
            self.assertFalse(registry.invoke("fetch_announcement", args)["imported"])
            self.assertEqual(len(registry.invoke("list_documents", {})["documents"]), 1)
            request.assert_called_once_with(source["url"], timeout=(8, 45), stream=True, allow_redirects=False)
        with patch("finrag.agent.tools.requests.get") as request:
            with self.assertRaises(ValueError):
                download_public_pdf(dict(source, url="https://static.cninfo.com.cn.evil.example/finalpage/2025-03-20/12345.PDF"))
            request.assert_not_called()

    def test_series_requires_exact_metric_and_compatible_periods(self):
        base = dict(label="净利润", metric="net_profit", scope="集团", unit="千元", status="ok", pages=[2])
        rows = [
            dict(base, year="2024", value=120, change=20, change_unit="%", currency="CNY"),
            dict(base, year="2023", value=100, currency="CNY"),
            dict(base, year="2023", value=100, currency="USD"),
        ]
        records = [dict(metric="net_profit", period="2024", scope="集团", unit="千元", currency="CNY",
                        value=120, page=2, quote="净利润 120 100")]
        verified, conflicts = verified_series(rows, records, "集团", 2024)
        self.assertEqual([(r["year"], r["value"], r["change"]) for r in verified], [("2024", 120, None)])
        self.assertEqual([r["year"] for r in conflicts], ["2023"])
        self.assertEqual(verified[0]["metric"], "net_profit")
