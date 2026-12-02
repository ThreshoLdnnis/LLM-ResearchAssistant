import unittest
from unittest.mock import patch

from finrag.library import query_library
from finrag.quarterly import parse_quarterly


REPORT = dict(id="q3", company="例公司", title="2024年第三季度报告", type="季报", year=2024)


class QuarterlyQueryTests(unittest.TestCase):
    def test_parse_distinguishes_periods_and_leaves_why_questions_to_retrieval(self):
        examples = {
            "例公司2024年第三季度单季的营收是多少？": ("quarter",),
            "例公司2024年第三季度营收是多少？": ("quarter",),
            "例公司2024年前三季度累计归母净利润同比增速是多少？": ("year_to_date",),
            "例公司 2024 年 7 月至 9 月合并口径的经营现金流净额及同比是多少？": ("quarter",),
            "例公司2024年三季报的营收和同比是多少？": ("quarter", "year_to_date"),
            "例公司2024年第三季度报告的单季和前三季度累计营业收入及同比是多少？": ("quarter", "year_to_date"),
        }
        for query, expected in examples.items():
            with self.subTest(query=query):
                self.assertEqual(parse_quarterly(query)[1], expected)
        self.assertIsNone(parse_quarterly("例公司2024年第三季度营收为什么下降？"))
        self.assertIsNone(parse_quarterly("例公司2024年合并营收同比是多少？"))

    @patch("finrag.quarterly.records")
    @patch("finrag.library.documents", return_value=[REPORT])
    def test_direct_query_distinguishes_reported_missing_values_from_unknown_evidence(self, documents, records):
        base = dict(metric="operating_cash_flow", scope="集团", evidence_type="table",
                    unit="元", currency="CNY", page=3, reported_yoy_pct=None)
        single = dict(base, period_kind="quarter", period="2024年7-9月", value=None, value_status="not_disclosed")
        ytd = dict(base, period_kind="year_to_date", period="2024年1-9月", value=0, value_status="disclosed")
        records.return_value = [single, ytd]
        query = "例公司2024年第三季度单季经营现金流净额及同比是多少？"
        result = query_library(query)
        self.assertEqual(result["status"], "quarter_unavailable")
        self.assertIsNone(result["quarterly"]["rows"][0]["value"])
        cumulative_query = "例公司2024年前三季度累计经营现金流净额"
        self.assertEqual(query_library(cumulative_query)["status"], "quarter_disclosed")
        self.assertEqual(query_library(cumulative_query + "同比")["status"], "quarter_unavailable")
        self.assertEqual(query_library(query, allowed=["annual"])["status"], "insufficient")
        self.assertEqual(query_library(query.replace("2024", "2023"))["status"], "insufficient")
        records.return_value = [ytd]
        self.assertEqual(query_library(query)["status"], "insufficient")
        records.return_value = [ytd, dict(ytd, value=7)]
        self.assertEqual(query_library(cumulative_query)["status"], "insufficient")
