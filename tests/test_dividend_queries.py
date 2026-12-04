import unittest
from unittest.mock import patch

from finrag.dividends import is_dividend_notice, parse_dividend
from finrag.library import query_library


NOTICE = dict(id="event", company="例公司", type="公告", year=2024,
              title="2024年年度A股权益分派实施公告", published="2025-07-04")


class DividendQueryTests(unittest.TestCase):
    def test_titles_and_questions_are_specific_to_the_annual_implementation(self):
        self.assertTrue(is_dividend_notice(NOTICE))
        self.assertFalse(is_dividend_notice(dict(NOTICE, title="2024年度中期分红实施公告")))
        self.assertFalse(is_dividend_notice(dict(NOTICE, title="2024年度权益分派预案")))
        self.assertFalse(is_dividend_notice(dict(NOTICE, year=2025)))
        self.assertEqual(parse_dividend("例公司2024年度A股除息日及现金红利发放日是哪天？")[1],
                         ("ex_date", "payment_date"))
        self.assertIsNone(parse_dividend("例公司2025年分红了多少？"))
        self.assertIsNone(parse_dividend("例公司2024年度H股每股税后红利多少？"))
        self.assertIsNone(parse_dividend("例公司2024年度A股分红实施后股价为什么变了？"))

    @patch("finrag.dividends.pages")
    @patch("finrag.library.documents", return_value=[NOTICE])
    @patch("finrag.dividend_extract.extract_dividend")
    def test_query_selects_matching_report_and_normalizes_share_denominator(self, extract, documents, pages):
        gross = dict(key="gross_cash", amount="2.173", shares=1, page=2, quote="每股派发2.173元（含税）")
        extract.return_value = [gross]
        question = "例公司2024年度A股每十股派多少现金？"
        result = query_library(question)
        self.assertEqual(result["status"], "dividend_disclosed")
        self.assertEqual(result["dividend"]["year"], 2024)
        amount = result["dividend"]["fields"][1]
        self.assertEqual((amount["shares"], amount["amount"], amount["page"]), (10, "21.73", 2))
        self.assertEqual(query_library(question, allowed=["other"])["status"], "insufficient")
        self.assertEqual(query_library(question.replace("2024", "2025"))["status"], "insufficient")
        self.assertEqual(query_library(question.replace("A股", "H股"))["status"], "insufficient")
        self.assertEqual(query_library("例公司2024年度A股现金红利发放日是哪天？")["status"], "insufficient")
        documents.return_value = [NOTICE, dict(NOTICE, id="second")]
        self.assertEqual(query_library(question)["status"], "insufficient")
