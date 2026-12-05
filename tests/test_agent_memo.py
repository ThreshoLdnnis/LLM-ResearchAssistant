import concurrent.futures
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import UUID

from finrag.agent.memo import render_research_memo, write_research_memo


SOURCE = dict(id="sample-fy24", company="样例公司", title="2024 年年度报告", year=2024, pages=32,
              published="2025-04-22", sha256="a" * 64,
              url="https://static.cninfo.com.cn/finalpage/research.pdf")


def receipt(name, doc=SOURCE, **values):
    return dict(name=name, args={}, result=dict(doc=doc, **values))


class ResearchMemoTests(unittest.TestCase):
    def test_uses_disclosed_values_source_pages_and_explicit_scope(self):
        row = dict(metric="net_profit", label="合并净利润", year=2024, scope="集团", unit="百万元",
                   currency="CNY", value=300321.05, pages=[9, 9], change=-3.02, change_unit="%")
        parent = dict(row, metric="parent_profit", label="归母净利润", value=290321.05, comparison_basis="调整后")
        dividend = dict(key="per_share", label="每股派息", value="1.25 元/股（含税）", page=2, quote="每10股派12.50元",
                        heading_page=1, source_basis="按公告原单位换算")
        citation = dict(page=5, quote="公司提高电子元件产量。", heading="管理层讨论", heading_page=4,
                        direction_page=7, direction_quote="营业收入同比增长")
        records = [receipt("list_documents", documents=[SOURCE]),
                   receipt("query_financial_series", rows=[row, parent]),
                   receipt("query_dividend", doc=dict(SOURCE, id="sample-dividend", title="分红实施公告"), fields=[dividend]),
                   receipt("search_attribution", quotes=[citation])]
        content = render_research_memo("核对样例公司的财务披露。", records, gaps=["暂无其他期间披露"])
        for item in ("人民币", "百万元", "300,321.05", "-3.02%", "合并净利润包含少数股东损益", "2024 年度（调整后）",
                     "/pdf/sample-fy24#page=9", "research.pdf#page=9", "样例公司 · 2024 年年度报告",
                     "分红实施公告", "1.25 元/股（含税）", "按公告原单位换算", "/pdf/sample-dividend#page=1",
                     "每10股派12.50元", "/pdf/sample-fy24#page=4", "公司提高电子元件产量。",
                     "变动方向依据", "research.pdf#page=7", "暂无其他期间披露"):
            self.assertIn(item, content)
        self.assertEqual(content.count("/pdf/sample-fy24#page=9"), 2)

    def test_disables_question_links_and_unsafe_source_urls(self):
        citation = dict(page=5, quote="<img src=example>")
        doc = dict(SOURCE, url="https://public.example.org@redirect.invalid/loan.pdf")
        content = render_research_memo("![任意图片](https://example.org/x.txt)", [receipt("search_attribution",doc,quotes=[citation])])
        self.assertIn("&lt;img src=example&gt;", content)
        self.assertNotIn("](https://", content)
        self.assertNotIn("redirect.invalid", content)
        self.assertIn("/pdf/sample-fy24#page=5", content)
        with self.assertRaises(ValueError):
            render_research_memo("样例", [receipt("search_attribution",dict(SOURCE, id="../unexpected"),quotes=[citation])])

    def test_concurrent_writes_and_existing_filename_preserve_prior_memo(self):
        with TemporaryDirectory() as folder:
            values = [f"测试 {number}" for number in range(4)]
            def write(value):
                return write_research_memo(value, [], folder)
            with concurrent.futures.ThreadPoolExecutor() as pool:
                paths = list(pool.map(write, values))
            self.assertEqual(len(set(paths)), len(values))
            for path, question in zip(paths, values):
                self.assertEqual(path.read_text(encoding="utf-8"), render_research_memo(question, []))
            existing = Path(folder) / f"research-{UUID(int=1).hex}.md"
            existing.write_text("已有历史", encoding="utf-8")
            with patch("finrag.agent.memo.uuid4", side_effect=[UUID(int=1), UUID(int=2)]):
                new = write("另一次研究")
            self.assertNotEqual(new, existing)
            self.assertEqual(existing.read_text(encoding="utf-8"), "已有历史")
            self.assertEqual(list(Path(folder).glob("*.tmp")), [])
