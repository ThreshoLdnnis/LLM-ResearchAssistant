"""Direct, user-selected conversation with the configured model."""

from time import perf_counter

import requests

from .chat_news import chat_news
from .chat_news_query import parse_news_query
from .provider import resolve_provider


CHAT_SYSTEM = (
    "用清楚、准确的语言回答用户的一般问题。使用与用户相同的语言，除非用户另有要求。"
    "你没有接收本地财报或实时检索结果。需要特定文档或当前资料才能回答时，明确说明依据不足。"
)


def chat(question):
    news_query = parse_news_query(question)
    if news_query is not None:
        return chat_news(news_query)
    started = perf_counter()
    provider = resolve_provider()
    try:
        response = requests.post(
            provider.chat_url, **provider.request_options, timeout=(8, 75),
            json={"model": provider.model, "max_tokens": 1000, **provider.payload_options(),
                  "messages": [{"role": "system", "content": CHAT_SYSTEM},
                               {"role": "user", "content": question}]},
        )
    except requests.Timeout as exc:
        raise ValueError("通用对话等待模型超时。请稍后重试。") from exc
    except requests.RequestException as exc:
        raise ValueError("无法连接当前配置的模型服务。请检查模型配置。") from exc
    if response.status_code in {401, 403}:
        raise ValueError("模型服务未接受当前密钥。请检查 DeepSeek 设置。")
    if response.status_code == 402:
        raise ValueError("模型服务的账户余额不足。请检查 API 平台账户。")
    if response.status_code == 429:
        raise ValueError("模型服务当前请求过多。请稍后再试。")
    if response.status_code != 200:
        raise ValueError(f"模型服务暂未返回答案（HTTP {response.status_code}）。")
    try:
        payload = response.json()
        answer = payload["choices"][0]["message"]["content"]
        if not isinstance(answer, str) or not answer.strip():
            raise ValueError
    except (ValueError, TypeError, KeyError, IndexError) as exc:
        raise ValueError("本次模型返回空白或异常结果。请重新提交。") from exc
    return dict(status="chat_answered", chat_answer=answer.strip(), claims=[], hits=[],
                generation=provider.model, usage=payload.get("usage"), api_cost_usd=None,
                rejected_claims=0, latency_ms=round((perf_counter() - started) * 1000, 2))
