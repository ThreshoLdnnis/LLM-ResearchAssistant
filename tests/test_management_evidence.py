import unittest

from finrag.management_evidence import extract_management


ANNUAL = dict(company="示例", type="年报", year=2024)
QUARTER = dict(ANNUAL, type="季报")


class ManagementEvidenceTests(unittest.TestCase):
    def test_annual_direction_links_compare_page_and_excludes_wrong_scope(self):
        heading = "科目      本期数      上年同期数      变动比例（%）"
        values = "营业收入         120.00        100.00       20.00"
        reason = "营业收入变动原因说明：主要是本期销量增加及销售\n价格调整。"
        report = [(ANNUAL, 8, heading + "\n" + values), (ANNUAL, 9, reason)]
        got = extract_management(report, "cause", metric="revenue", direction="up")
        self.assertEqual(got, [dict(page=9, quote=reason, direction_page=8, direction_quote=values)])
        self.assertEqual(extract_management(report, "cause", metric="revenue", direction="down"), [])
        for distractor in ("本公司某子公司营业收入同比增长20%，主要是销量增加。",
                           "2023年营业收入同比增长20%，主要是销量增加。",
                           "净利润同比增长20%，主要由于营业收入增加。",
                           "营业收入同比下降，归母净利润同比增长，主要是费用下降。"):
            report = [(ANNUAL, 9, distractor)]
            self.assertEqual(extract_management(report, "cause", metric="revenue"), [])

    def test_quarterly_table_requires_ytd_header_and_keeps_original_layout(self):
        header = ("（三）主要会计数据和财务指标发生变动的情况及原因\n\n"
                  "报表项目  本年累计数  上年同期累计数  变动幅度  变动原因\n\n")
        row = ("经营活动产生的现金                    主要是销售商品\n"
               "                    90  120    -25%\n"
               "流量净额                            收到的现金下降所致。")
        period = dict(metric="operating_cash_flow", period_kind="year_to_date")
        report = [(QUARTER, 3, header + row)]
        got = extract_management(report, "cause", direction="down", **period)
        self.assertEqual(got[0]["quote"], row)
        self.assertEqual(got[0]["heading_page"], 3)
        self.assertEqual(extract_management(report, "cause", direction="up", **period), [])
        report = [(QUARTER, 3, header.replace("同期累计数", "同期单季数") + row)]
        self.assertEqual(extract_management(report, "cause", **period), [])
        report = [(QUARTER, 3, header + "二、股东信息\n\n" + row)]
        self.assertEqual(extract_management(report, "cause", **period), [])

    def test_risk_scope_rejects_disclaimer_and_pure_measures(self):
        disclosure = "若原材料价格大幅波动，将对本公司的经营业绩产生影响。"
        content = ("重大风险提示\n公司面临风险，敬请投资者阅读全文。\n\n"
                   "（四）可能面对的风险\n√适用 □不适用\n"
                   "1.原材料价格风险\n" + disclosure + "\n\n"
                   "2.信用风险\n公司持续强化风险管理，降低违约损失。\n"
                   "（五）其他\n本公司面临的市场风险持续上升。")
        got = extract_management([(ANNUAL, 20, content)], "risk")
        self.assertEqual(got, [dict(page=20, quote=disclosure, heading="原材料价格风险", heading_page=20)])
