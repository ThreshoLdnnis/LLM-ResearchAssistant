# 热点新闻与来源摘要

桌面工作台的「热点新闻」支持按主题查询近 24 小时、3 天或 7 天。留空会整理订阅源中近期的报道。支持输入“美联储”“美联储 利率”“芯片”“港股”等主题或关键词。每条摘要要点可点回对应报道，报道卡片附来源和时间。

## 来源与排序

使用五个发布方的公开 HTTPS 订阅源。每次查询并行抓取，保留标题、限长导语和原链接。对 URL 和高度重复的标题去重，再按主题分组和时间排序。分组条数来自本次窗口内的匹配报道，页面优先展示各组代表报道。一家来源暂时失败时，其余结果仍可使用。

- [36 氪快讯](https://www.36kr.com/rss-center)与[中新网财经](https://www.chinanews.com.cn/rss/)提供中文资讯。
- [香港交易所](https://www.hkex.com.hk/Services/RSS-Feeds?sc_lang=zh-HK)与[美联储](https://www.federalreserve.gov/feeds/feeds.htm)提供机构公告。
- [BBC Business](https://operations.bbc.co.uk/platform/feeds/UkNews.htm)补充国际财经报道。

默认自动提取各主题最有代表性的标题和导语要点。勾选模型选项后，沿用工作台所配置的 Chat Completions 服务写出中文摘要。每条模型摘要必须带本次新闻的有效引用，出现未见于所引导语的数字时会回退到报道摘编。页面同时保留原报道供复核。新闻文本取自 RSS，文章正文通过发布方链接查阅。

## 命令行与 Agent

```powershell
python -m finrag.agent news
python -m finrag.agent news --topic "美联储 利率" --hours 168
python -m finrag.agent news --topic "芯片" --hours 72 --generate
```

命令返回带来源 ID 的 JSON。Agent 工具 `fetch_web_news` 使用同一套抓取和摘编逻辑。新闻查询走按需抓取，项目的财务底表和 PDF 资料库继续使用独立链路。自动公告补全按固定来源清单找文件并校验哈希。券商研报仍由本机导入或现有演示资料提供。
