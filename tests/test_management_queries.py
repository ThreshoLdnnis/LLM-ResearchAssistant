import unittest
from unittest.mock import patch

from finrag.library import query_library
from finrag.management import parse_management


ANNUAL = dict(id="annual", company="样例", title="2024年年度报告", year=2024, type="年报")
QUARTER = dict(id="quarter", company="样例", title="2024年第三季度报告", year=2024, type="季报")


class ManagementQueryTests(unittest.TestCase):
    def test_matches_normal_inquiries_and_leaves_amounts_to_other_routes(self):
        self.assertEqual(parse_management("样例2024年报披露了哪些经营风险？")[1], "risk")
        self.assertEqual(parse_management("样例2024年营业收入为什么下降？")[1], "cause")
        self.assertEqual(parse_management("为什么样例2024年营业收入下降？")[0]["company"], "样例")
        self.assertIsNone(parse_management("样例2024年营业收入下降了多少？"))
        self.assertIsNone(parse_management("样例2024年7至9月经营现金流净额下降的原因是什么？"))
        self.assertIsNone(parse_management("样例2024年扣非净利润下降的原因是什么？"))

    @patch("finrag.management.pages")
    @patch("finrag.library.documents", return_value=[ANNUAL, QUARTER])
    @patch("finrag.management_evidence.extract_management")
    def test_direct_answers_require_a_verbatim_excerpt_from_matching_report(self, extract, docs, pages):
        pages.return_value = [(QUARTER, 2, "经营活动产生的现金流量净额同比下降。\n主要系销售回款减少。")]
        quote = "经营活动产生的现金流量净额同比下降。主要系销售回款减少。"
        extract.return_value = [dict(page=2, quote=quote)]
        q = "样例2024年前三季度累计经营现金流净额下降的原因是什么？"
        result = query_library(q, generate=True)
        self.assertEqual(result["status"], "management_evidence")
        self.assertEqual(result["management"]["doc"], "quarter")
        self.assertEqual(extract.call_args.kwargs["period_kind"], "year_to_date")
        self.assertEqual(extract.call_args.kwargs["direction"], "down")
        self.assertIsNone(result["usage"])
        self.assertEqual(query_library(q, allowed=["annual"])["status"], "insufficient")
        extract.return_value = [dict(page=2, quote=quote.replace("减少", "增加")), dict(page=3, quote=quote)]
        self.assertEqual(query_library(q)["status"], "insufficient")
