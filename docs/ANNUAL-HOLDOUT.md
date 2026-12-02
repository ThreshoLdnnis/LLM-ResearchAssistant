# 年度同比阶段验收约定

开发和回归使用既有六家公司。新公司固定为洋河股份（002304），文件固定为 2024 年年度报告全文，查询固定为集团营业收入、归母净利润、经营活动产生的现金流量净额各一项。此次选择同属白酒行业的另一家发行人，以检验已修正的表格读取能力对同行的适用程度。

先提交并冻结程序，再取得该报告，在单独的空数据库导入 PDF，调用与桌面端相同的未指定文档问答入口。保存第一轮输出后，再从原件独立抄录两期金额、同比和 PDF 物理页并核对。按三项分别记录能否回答、两期金额、币种、单位、主体、百分比和引用是否正确。遇到未回答或错误保留原成绩。该次测试覆盖一家公司、一个报告年度。

洋河首次运行冻结于 `bd2217e`，三项均拒答。原表第 7 页列出三项，币种依据在第 68、95 页。核查发现程序遗漏了“记账本位币”标题下以“公司”作主语的完整会计政策。修正后洋河转为回归样本。第二次独立验证预先固定为泸州老窖（000568）2024 年报全文，沿用相同的三项指标、空库、先保存输出后核对原表的程序，两个版本的首次成绩分别保留。

## 实测结果

| 发行人 | 首次冻结版本 | 首次正确 / 查询数 | 修复后回归 | 原件与独立核对值 |
|---|---|---:|---:|---|
| 洋河股份 | [bd2217e](https://github.com/ThreshoLdnnis/LLM-ResearchAssistant/commit/bd2217e) | [0/3](../results/annual-holdout-first.json) | [3/3](../results/annual-yanghe-regression.json) | [年报第 7 页](https://static.cninfo.com.cn/finalpage/2025-04-29/1223370519.PDF#page=7) · [核对值](../results/annual-holdout-reference.csv) |
| 泸州老窖 | [237f988](https://github.com/ThreshoLdnnis/LLM-ResearchAssistant/commit/237f988) | [0/3](../results/annual-luzhou-first.json) | [3/3](../results/annual-luzhou-regression.json) | [年报第 8 页](https://static.cninfo.com.cn/finalpage/2025-04-28/1223350383.pdf#page=8) · [核对值](../results/annual-luzhou-reference.csv) |

两次首次运行均返回证据不足。泸州老窖省略了主语，第 110 页在“记账本位币”标题下直接写“以人民币为记账本位币”，第 84 页载有审计意见。最终版在这一节读取发行人的会计政策，并核对审计意见中适用的准则。遇到明示的外币列报或证据不足会停止这条币种推定。识别依据和单位来自报告，工作台保留可点击的币种依据页。[财政部《企业会计准则第 19 号》第四条](https://kjs.mof.gov.cn/zt/kjzzss/kuaijizhunzeshishi/200806/t20080618_46229.htm)

最终版在洋河三项得到 −12.83%、−33.37%、−24.49%，在泸州老窖得到 +3.19%、+1.71%、+80.14%，顺序为营业收入、归母净利润、经营现金流净额。每项还按独立底表核对了主体、年份、两期原币金额、单位和 PDF 页码。两次首次成绩各自属于对应的冻结版本。最终版在两家公司上均经过针对失败的修正，其对下一家公司的成功率仍未知。

## 复现当前版本

```powershell
python -m bench.annual_holdout --company 洋河股份 --output data/local/yanghe.json
python -m bench.score_annual_holdout data/local/yanghe.json results/annual-holdout-reference.csv
python -m bench.annual_holdout --company 泸州老窖 --output data/local/luzhou.json
python -m bench.score_annual_holdout data/local/luzhou.json results/annual-luzhou-reference.csv
```

取数命令逐次创建独立的空数据库，并核对下载文件的 SHA-256。首次输出也可直接传给评分命令，与同一底表重算首次成绩。
