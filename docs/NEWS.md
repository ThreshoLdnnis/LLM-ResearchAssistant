# 实时新闻流与来源摘要

打开桌面工作台的「实时新闻」，新入库的报道会逐条出现在列表顶部。每条包含发布方、报道时间、一段从标题与导语提取的要点和原报道链接。打开页面先显示本机已入库的最新一批，随后只接收游标之后的新内容。滚动阅读时，页面会保持当前阅读位置。

后台线程随 `open_desktop.py` 或 `python -m finrag serve` 启动，首次抓取立即安排，随后默认每 120 秒拉取公开订阅。只要工作台服务仍运行，关闭浏览器标签页也会继续抓取。重新启动服务会读取本机记录，并根据上次采集进度继续。电脑关机、休眠或服务退出期间暂停采集。

新闻按来源链接和规范化标题去重。每条新闻有单调递增的本机序号，页面短连接重试后从上次序号续读。已有条目保存在 `data/local/news-stream.sqlite`，保留最近七天且最多 1,800 条。批量到达的新报道逐条插入。单个订阅失败时记录来源状态，其他成功订阅仍会入库。

## 来源与排序

使用五个发布方的公开 HTTPS 订阅源。每轮并行抓取，保留标题、限长导语和原链接。

- [36 氪快讯](https://www.36kr.com/rss-center)与[中新网财经](https://www.chinanews.com.cn/rss/)提供中文资讯。
- [香港交易所](https://www.hkex.com.hk/Services/RSS-Feeds?sc_lang=zh-HK)与[美联储](https://www.federalreserve.gov/feeds/feeds.htm)提供机构公告。
- [BBC Business](https://operations.bbc.co.uk/platform/feeds/UkNews.htm)补充国际财经报道。

实时流自动生成每条的导语要点。仍可在「实时新闻」页打开手动筛选，对主题和时间范围作专题汇总。手动筛选可以选择用工作台配置的模型生成中文摘要，摘要中保留本次报道引用。新闻文本取自 RSS，文章正文通过发布方链接查阅。

## DeepSeek 中文摘要

从「实时新闻 → 配置 DeepSeek」打开本机设置页，填写 DeepSeek API Key 并选择「验证并保存」。工作台先请求官方模型列表验证密钥，再保存在当前工作台目录的 `data/local/deepseek-api-key`。密钥会被本机 Git 忽略，设置页不会回显。也可以通过 `DEEPSEEK_API_KEY` 和可选的 `DEEPSEEK_MODEL` 环境变量配置。此前显式指定的兼容接口配置仍可使用。[DeepSeek API 文档](https://api-docs.deepseek.com/) · [当前模型](https://api-docs.deepseek.com/quick_start/pricing/)

配置后，新闻流每轮最多将 6 条新报道的标题和限长导语合成一次摘要请求，生成结果按新闻逐条入库并标注「DeepSeek 摘要」。已经入库的条目会被去重，模型超时或摘要校验失败时仍显示发布方要点。自动摘要会产生 DeepSeek API 用量。

主页输入框的「回答方式」可选择「DeepSeek 投研」或「DeepSeek 对话」，共用同一份密钥。投研模式先检索资料，再把选中的证据交给模型生成带引文的草稿。已支持的同比、三季报和分红核对由工作台直接按原表计算或取数。默认选项是「原文问答」，可以逐次选择回答方式。Agent 的模型规划也共用该配置。

「DeepSeek 对话」可以直接回答一般问题。输入「具身智能本周情况」等时效性新闻问题时，系统按北京时间解析日期，使用同一份 DeepSeek 密钥搜索带发布日期的公开报道，同时也查找后台新闻流已有的资料。主来源没有符合条件的报道时，补查 Google 新闻订阅，并标明跳转链接。结果页和 TXT 导出都记录查询范围、报道日期和来源链接。摘要通过来源编号及数字检查后展示，生成失败时展示标题和可用的来源导语。DeepSeek 搜索和生成摘要会产生 API 用量，详见 [DeepSeek Search & Fetch](https://api-docs.deepseek.com/guides/search/#billing)。

## 命令行与 Agent

```powershell
python -m finrag.agent news
python -m finrag.agent news --topic "美联储 利率" --hours 168
python -m finrag.agent news --topic "芯片" --hours 72 --generate
```

这些临时查询返回带来源 ID 的 JSON。Agent 工具 `fetch_web_news` 提供同样的按主题摘编。后台新闻流由工作台服务维护，网页使用 `GET /api/news/live?after=<cursor>` 获取增量。实时新闻和项目的财务底表分库存储。

```powershell
python -m bench.news_stream
python -m unittest discover -s tests -q
```

验收脚本用模拟订阅测试无浏览器时持续采集、单一来源故障、去重、分批返回及重启恢复。
