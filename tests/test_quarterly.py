import unittest

from finrag.extract import financial, report_period
from finrag.quarter_extract import currency_proof, fact, group_layout_records, period_cells


META = dict(id="quarter", company="样例", type="季报", title="2024年第三季度报告",
            year=2024, published="2024-10-31")
WRAPPED = ("2024年第三季度报告\n"
           "                 本报告期比上年同          年初至报告期末比上年\n"
           "       本报告期                 年初至报告期末\n"
           "                 期增减                    同期增减\n")


class QuarterlySummaryTests(unittest.TestCase):
    def test_staggered_headers_wrapped_units_and_missing_cells(self):
        layout = (WRAPPED + "营业收入（千元）   15   -4%   80   8%\n"
                  "经营活动产生的现金流量净额（千\n——   ——   0   0%\n元）\n"
                  "本报告期末     上年度末\n营业收入（千元）   2   1%   3   2%")
        rows = financial(META, 8, layout)
        self.assertEqual([(r["period"], r["value"], r["reported_yoy_pct"]) for r in rows], [
            ("2024年7-9月",15,-4), ("2024年1-9月",80,8),
            ("2024年7-9月",None,None), ("2024年1-9月",0,0)])
        self.assertEqual(rows[2]["value_status"], "not_disclosed")
        self.assertEqual(rows[3]["value_status"], "disclosed")
        self.assertTrue(all(r["page"] == 8 and r["unit"] == "千元" for r in rows))
        self.assertIn("——", rows[2]["quote"])
        self.assertIn("年初至报告期末", rows[2]["header"])
        self.assertEqual(financial(META, 8, layout, tables=False), [])

    def test_column_reordering_and_ambiguous_periods(self):
        head = "年初至报告期末  本报告期  本报告期比上年同期增减  年初至报告期末比上年同期增减"
        layout = head + "\n营业收入（元）   80   15   4%   8%"
        rows = financial(META, 1, layout)
        self.assertEqual([(r["value"],r["reported_yoy_pct"]) for r in rows], [(15,4),(80,8)])
        self.assertEqual(financial(META, 1, layout.replace("4%", "4")), [])
        self.assertEqual(financial(META, 1, layout.replace("本报告期比上年同期增减", "同比")), [])
        self.assertEqual(financial(dict(META,year=2023), 1, layout), [])
        self.assertEqual(financial(dict(META,title="报告"), 1, layout), [])
        self.assertEqual(financial(dict(META,type="年报"), 1, layout), [])

    def test_statement_period_and_raw_indicators(self):
        head = ["项目", "2024 年7–9 月", "本报告期较上年同期\n增减(%)",
                "2024年1-9月", "年初至报告期末较上年同期增减(%)"]
        self.assertEqual(period_cells(head, 2024, 3), (1, 2, 3, 4))
        self.assertIsNone(period_cells(head, 2023, 3))
        self.assertEqual(report_period(META), (2024, 3))
        self.assertIsNone(report_period(META, "\n2024年第一季度报告"))
        evidence = dict(page=2, header_page=1)
        label = "经营活动产生的现金流量净额"
        amount = fact(3, 2024, "year_to_date", label, "百万元", "(265,054)", "(210.78)", True, evidence)
        self.assertEqual((amount["value"], amount["reported_yoy_pct"]), (-265054, -210.78))
        self.assertEqual((amount["page"], amount["header_page"]), (2, 1))
        self.assertEqual((amount["amount_raw"], amount["yoy_raw"]), ("(265,054)", "(210.78)"))
        missing = fact(3, 2024, "quarter", label, "百万元", "不适用", "不适用", True, evidence)
        self.assertEqual((missing["value_status"], missing["reported_yoy_status"]), ("not_disclosed", "not_disclosed"))
        self.assertIsNone(fact(3, 2024, "quarter", label, "百万元", "", "", True, evidence))

    def test_currency_requires_consolidated_financial_unit(self):
        cover = (META, 1, "2024年第三季度报告\n证券代码：000651")
        domestic = (META, 4, "合并年初到报告期末现金流量表\n单位：元")
        self.assertEqual(currency_proof([cover, domestic], "元"), ("A股合并报表单位", [1, 4]))
        self.assertIsNone(currency_proof([cover, domestic], "千元"))
        foreign = (META, 5, "合并利润表\n单位：元 币种：美元")
        self.assertIsNone(currency_proof([cover, domestic, foreign], "元"))

    def test_group_summary_preserves_cumulative_cash_comparative(self):
        text = ("本集团主要会计数据及财务指标\n"
                "（人民币百万元，特别注明除外）  2024年1-9月  2023年1-9月  同比增减(%)\n"
                "经营活动产生的现金流量净额  287,233  53,648  435.40")
        rows = list(group_layout_records([(META, 3, text)], 2024, 3))
        self.assertEqual((rows[0]["value"], rows[0]["previous_value"]), (287233, 53648))
        self.assertEqual((rows[0]["reported_yoy_pct"], rows[1]["value_status"]), (435.4, "not_disclosed"))
        self.assertNotIn("previous_value", rows[1])
        self.assertIn("只列示1–9月累计", rows[1]["amount_note"])
