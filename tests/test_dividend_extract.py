import unittest

from finrag.dividend_extract import extract_dividend


META = dict(type="公告", year=2024, title="2024年度权益分派实施公告")
OPEN = "证券代码：000001 证券简称：示例公司\n2024年度权益分派实施公告\n"


def facts(*layouts):
    return {fact["key"]: fact for fact in extract_dividend([(META, i, layout) for i, layout in enumerate(layouts, 1)])}


class DividendExtractionTests(unittest.TestCase):
    def test_differential_adjustment_previous_proposal_and_net_payout_are_distinct(self):
        previous = ("一、股东大会审议通过利润分配方案情况\n"
                    "向全体股东每10股派发现金32.20元（含税）。\n"
                    "按总股本折算的每10股现金分红为31.60元。")
        implemented = ("二、本次实施的利润分配方案\n公司以享有分配权的总股本为基数，向全体股东每10\n"
                       "股派31.69元人民币现金（含税；扣税后，投资者每10股派28.521元）。")
        got = facts(OPEN + previous, implemented)
        self.assertEqual((got["gross_cash"]["amount"], got["gross_cash"]["shares"], got["gross_cash"]["page"]),
                         ("31.69", 10, 2))
        self.assertEqual(got["per_share"]["amount"], "3.169")
        self.assertEqual(got["reference_cash"]["amount"], "31.60")
        self.assertIn("31.69元人民币", got["gross_cash"]["quote"])

    def test_a_share_dates_follow_header_order_and_ex_date_is_not_payment_date(self):
        dates = ("股份类别 除权（息）日 股权登记日 现金红利发放日 最后交易日\n"
                 "H 股 2025/8/12 2025/8/09 2025/8/15 －\n"
                 "Ａ股 2025/7/18 2025/7/17 2025/7/21 －")
        got = facts(OPEN + dates)
        self.assertEqual([got[key]["value"] for key in ("record_date", "ex_date", "payment_date")],
                         ["2025-07-17", "2025-07-18", "2025-07-21"])
        self.assertIn("现金红利发放日", got["payment_date"]["quote"])
        self.assertNotIn("2025/8/15", got["payment_date"]["quote"])
        got = facts(OPEN + "股权登记日为：2025年7月17日，除息日为：2025年7月\n18日。")
        self.assertEqual(got["ex_date"]["value"], "2025-07-18")
        self.assertNotIn("payment_date", got)

    def test_conflicting_implementation_amount_and_foreign_title_are_rejected(self):
        report = (
            "每股分配比例\nA 股每股现金红利人民币2.00元（含税）\n"
            "二、本次实施的利润分配方案\n每股派发现金红利2.20元（含税）。"
        )
        self.assertNotIn("gross_cash", facts(OPEN + report))
        self.assertEqual(facts(OPEN.replace("实施公告", "预案") + report), {})
        self.assertEqual(facts(OPEN.replace("年度权益", "年度H股权益") + report), {})
