# 杀猪台｜LLM 财报与研报智能投研助手

## 项目概述

杀猪台是一个本地运行的中文投研工作台。导入带文字层的金融 PDF 后，可以用自然语言查财务指标、核算同比、查看分红实施安排，或定位管理层对业绩变动和经营风险的原文说明。结果带 PDF 页码，财务取数还会展示期间、主体、单位或原始分母，方便回表核对和导出研究记录。

项目以银行、家电和白酒行业六家 A 股公司的年报、三季报和分红实施公告为主要验证样本。券商研报目前以招商银行年报点评演示原文检索。研究部分比较表格结构、文本分块和检索策略对取数与证据定位的影响，并单独评估模型答案与所选引文。[语料与来源](docs/COLLECTION.md) · [实证论文](docs/PAPER.md)

## 项目亮点

- **财务口径对齐。** 年度同比展示同一份报告里的两期金额和算式，保留原表的调整后比较数。三季报分别显示 7–9 月单季与 1–9 月累计，原表未披露的单季现金流按缺失处理。[年度核算](docs/ANNUAL-HOLDOUT.md) · [三季报验收](docs/QUARTERLY.md)
- **关键数据可回到原页。** A 股分红按所属财年查询，保留公告原单位和每股换算，分别定位登记日、除息日和发放日。归因引用公司原话，所问期间、指标或变动方向缺少可核对证据时，提示证据不足。[分红验收](docs/DIVIDENDS.md) · [归因与风险验收](docs/MANAGEMENT.md)
- **检索与生成可独立检验。** 支持 BM25、BGE 向量、混合检索和重排，并提供定长、版面结构和语义分块。可选的大模型生成会附上所选证据，由评估分别核对答案是否正确、引文是否支持结论。[系统评估](docs/EVALUATION.md)
- **结果可复现。** 仓库提供带页码的核对底表、评分脚本和逐项结果。固定样本中，54 项年度核算、36 项季度问答和 30 个分红字段通过核对。19 项归因与风险测试中，16 项完整通过，风险漏项和首次留出验证的失败也有记录。[年度结果](results/annual-stage-regression.json) · [季度结果](results/quarter-stage-regression.json) · [分红结果](results/dividend-stage-regression.json) · [归因与风险结果](results/management-stage-regression.json)

### 一个可核对的例子

**先看一条可以核验的结果。** 招商银行年报摘要第 3 页显示，集团 2024 年净利润为 149,559 百万元，归属于本行股东的净利润为 148,391 百万元。模型在跨年问答中混用了这两个口径。工作台提供带行名和页码的年度数据导出，可以直接回表检查。[原始 PDF，第 3 页](https://static.cninfo.com.cn/finalpage/2025-03-26/1222895153.PDF#page=3) · [实验报告](docs/STUDY.md)

## 从一次查询开始

以下命令在仓库根目录运行，已在 Windows、Python 3.12 环境验证。macOS/Linux 将激活命令换为 `source .venv/bin/activate`。

```powershell
git clone https://github.com/ThreshoLdnnis/LLM-ResearchAssistant.git
cd LLM-ResearchAssistant
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m finrag demo
python -m finrag ask "年报摘要如何解释负债总额增长？" --doc cmb-fy24 --mode bm25
python -m finrag series cmb-fy24 revenue net_profit parent_profit
python -m finrag serve
```

启动后打开 [本机工作台](http://127.0.0.1:8765)。Windows 用户也可以在安装依赖后运行 `python open_desktop.py`，自动在浏览器打开桌面入口（端口 8766）。两个入口在同一份项目目录下共用文档库。

- **导入资料**可以一次选择多份带文字层的 PDF。系统根据公开文件指纹、文件名和首页识别报告信息。需要修正时再填写元数据。
- **研究问答**可以限定到某一份报告。年度同比显示两期原数、算式和 PDF 页码。输入“美的集团 2024 年三季报的营业收入及同比是多少？”可以同时查看 7–9 月单季和 1–9 月累计。也可从文档库打开季度指标。[三季报问法与验收](docs/QUARTERLY.md)
- **分红实施**支持按财年查 A 股含税派息、登记日、除息日和发放日，并能点回公告原页。[分红问法与验收](docs/DIVIDENDS.md)
- **公司披露原文**支持查找年报中的指标变动说明和经营风险，以及三季报中的前三季度累计指标归因。回答保留原文与页码。[归因与风险问法及验收](docs/MANAGEMENT.md)
- **研究 Agent**可按一句任务描述查多个公司的年度指标与分红，核对页码后将简报写入本地 Markdown。明确的口径纠错可保存并在下一次查询复用。[Agent 工具与反馈规则](docs/AGENT.md)
- **实时新闻**随工作台服务定时抓取公开订阅，后台去重并为每条新闻自动生成要点。页面逐条滚动更新，保留报道来源、时间和本机历史。[新闻流与来源](docs/NEWS.md)
- **DeepSeek 接入**可在「实时新闻 → 配置 DeepSeek」验证并保存 API 密钥，用于新报道的中文摘要、模型问答与 Agent 工具规划。[配置说明](docs/NEWS.md#deepseek-中文摘要)
- **研究记录**保存在本机，再次打开时可以看到当时的结果，或导出带引用页和来源文件 SHA-256 的文本。

四份招商银行演示资料来自[来源清单](data/sources.json)。扩展库收录六家公司的 30 份公开披露，共 4,764 页。首轮对 18 份年报运行 54 个同比核算，27 个返回结果，通过了两期金额与披露增速核对；另外 27 个返回证据不足。开发公司返回 24/27，留出公司返回 3/27。[分公司结果和复现方法](docs/COLLECTION.md) · [72 条带页码核对数据（CSV，可用 Excel 打开）](results/collection-reference.csv)

12 月 2 日在同一批年报上重新核算，34/54 项返回了与底表一致的两期金额和同比。工作台现支持“格力电器 2024 年的营收比上一年少了百分之几？”等问法。省略主体时使用集团口径，结果会显示主体和原表页码。[回归明细](results/collection-regression-2026-12-02.json)

年度核算阶段验收已完成。在这 54 项上，当前版本核对通过 51 个数值同比和 3 个原表文字披露。首次测试洋河股份、泸州老窖时，两次各有 3 项因币种证据识别失败而拒答；修复后两家公司各 3 项通过回归。完整记录包括两次冻结版本、失败输出、独立抄录的核对值和复现命令。[阶段验收记录](docs/ANNUAL-HOLDOUT.md)

## 检索、抽取与生成

```powershell
python -m scripts.fetch_encoder
python -m finrag ask "东莞证券如何解释存款成本下降？" --mode rerank --chunking semantic
python -m finrag extract --doc cmb-fy24 --kind financial --page 3 --out metrics.json
python -m finrag extract --doc cmb-note --kind narrative --out broker.json
```

BGE 编码器使用固定修订版的 ONNX 量化权重，可通过 HF_ENDPOINT 指定模型镜像。四种检索入口依次是 bm25、vector、hybrid、rerank。hybrid 用倒数排名融合（RRF），rerank 在融合候选中用局部词项覆盖度重排。分块可选定长、版面结构和基于相邻片段向量相似度的语义分块。

LLM 通过兼容 Chat Completions 的服务接入。默认地址为本机 8080 端口。以下是使用 llama.cpp **另开终端启动服务后**的示例，模型文件由使用者下载。参考实验使用 Qwen2.5 Instruct 的 Q4_K_M 版本及 llama.cpp b12780。公共模型链接见实验报告。网页仅在勾选生成模式后调用模型，命令行使用 `--generate`。

```powershell
python -m scripts.fetch_llm 1.5
llama-server -m data/models/qwen2.5-1.5b-instruct-q4_k_m.gguf --host 127.0.0.1 --port 8080 -c 4096 -t 5 -np 1 --alias local
```

```powershell
$env:FINRAG_BASE_URL="http://127.0.0.1:8080/v1"
$env:FINRAG_MODEL="local"
python -m finrag ask "三季报流动性覆盖率表中，季度平均值采用多少天？" --doc cmb-q324 --mode hybrid --generate
```

远程服务可通过 FINRAG_API_KEY 传入密钥。输入、输出每百万 token 的费率分别由 FINRAG_INPUT_USD_PER_M 和 FINRAG_OUTPUT_USD_PER_M 指定；缺少用量或费率时，生成成本返回 null。仅支持 JSON 对象的服务可设 FINRAG_JSON_MODE=object。每条生成论断返回模型选择的原文片段和页码，模型可能选错片段，详见逐题评估。

## 复现实验

```powershell
python -m unittest discover -s tests -v
python -m bench.evaluate --output data/local/replication
python -m bench.score_answers
python -m bench.generate data/local/new-model.json
```

最后一条使用当前配置的模型生成新输出。检索和生成实验都按来源清单锁定四份样本及文件哈希。发布的评分绑定到已审阅输出的哈希，换模型或重新生成后需要逐题重新评分。

| 从哪里看 | 内容 |
|---|---|
| [学习路线](docs/MENTOR.md) | 从手工核数到独立设计外部验证集 |
| [系统评估](docs/EVALUATION.md) | 分母、指标、配置、延迟、成本与逐项复核步骤 |
| [实证论文](docs/PAPER.md) | 研究假设、实验设计、结果解释与外部效度 |
| [实证研究报告](docs/STUDY.md) | 研究问题、对照实验、答案审阅、失败案例、外推边界 |
| [系统实现](finrag) | PDF 入库、检索、生成、指标与年度序列 |
| [评测集与评分](bench) | 页码相关性、财务单元格、答案与引文标注 |
| [实验输出](results) | 聚合指标、逐题排名、两种模型输出与用量 |

