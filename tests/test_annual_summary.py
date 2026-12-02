import unittest

from finrag.annual_summary import currency_evidence, summary_rows


class AnnualSummaryTests(unittest.TestCase):
    def test_adjusted_column_follows_merged_year_header(self):
        for order, amounts in ((["调整后", "调整前"], ["100", "80"]), (["调整前", "调整后"], ["80", "100"])):
            with self.subTest(order=order):
                cells = [["", "2024年", "2023年", None, "同比增减"], [None, None, *order, "调整后"],
                         ["归属于上市公司股东的净利润（元）", "120", *amounts, "20%"]]
                rows = list(summary_rows(cells, 2024, 6, "人民币元", None))
                self.assertEqual([(r["period"], r["value"]) for r in rows], [("2024",120), ("2023",100)])
                self.assertEqual(rows[1]["comparison_basis"], "调整后")
                cells[1][2:4] = ["调整前", ""]
                self.assertEqual(list(summary_rows(cells, 2024, 6, "人民币元", None)), [])

    def test_note_preserves_signed_values_and_conflicting_currency_is_rejected(self):
        cells = [["项目", "2024年", "2023年", "本年比上年增减(%)"],
                 ["归属于母公司股东的净利润", "12", "10", "20"],
                 ["经营活动产生的现金流量净额", "15", "(30)", "上年同期为负"]]
        rows = list(summary_rows(cells, 2024, 9, "人民币百万元", None))
        self.assertEqual(rows[-2]["reported_change_note"], "上年同期为负")
        self.assertEqual(rows[-1]["value"], -30)
        self.assertEqual(list(summary_rows(cells, 2024, 9, "单位：百万元", None)), [])
        self.assertEqual(list(summary_rows(cells, 2024, 9, "单位：百万美元", ("人民币", [80]))), [])
        cells[-1][-1] = "上年同期为正数"
        self.assertFalse(any(r["metric"] == "operating_cash_flow" for r in summary_rows(cells, 2024, 9, "人民币元", None)))

    def test_conflicting_report_currency_overrides_functional_currency(self):
        audit = (68, "后附的财务报表在所有重大方面按照企业会计准则的规定编制")
        heading = "四、记账本位币\n"
        self.assertEqual(currency_evidence([audit, (95, heading + "公司以人民币为记账本位币。")])[1], [68, 95])
        self.assertEqual(currency_evidence([audit, (95, heading + "以人民币为记账本位币。")])[1], [68, 95])
        self.assertIsNone(currency_evidence([audit, (95, "以人民币为记账本位币。")]))
        self.assertIsNone(currency_evidence([audit, (95, heading + "子公司以人民币为记账本位币。")]))
        self.assertIsNone(currency_evidence([(4, "本公司采用人民币作为记账本位币。")]))
        self.assertIsNone(currency_evidence([(4, "以人民币作为记账本位币和报告货币。"),
                                             (9, "本财务报表以美元列报。")]))
