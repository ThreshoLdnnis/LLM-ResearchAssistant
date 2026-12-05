import argparse
import json
from pathlib import Path

from finrag.store import DB
from finrag.news import ALLOWED_HOURS, news_digest

from .memory import learn_from_feedback
from .runner import LOCAL_MEMOS, run


def main():
    parser = argparse.ArgumentParser(description="多工具财报研究 Agent")
    commands = parser.add_subparsers(dest="command", required=True)
    execute = commands.add_parser("run", help="执行核对并按请求归档")
    execute.add_argument("question")
    execute.add_argument("--database", type=Path, default=DB)
    execute.add_argument("--output-dir", type=Path, default=LOCAL_MEMOS)
    execute.add_argument("--memory", type=Path)
    execute.add_argument("--planner", choices=("offline", "model"), default="offline")
    feedback = commands.add_parser("feedback", help="保存明确提出的财务口径纠错")
    feedback.add_argument("text")
    feedback.add_argument("--memory", type=Path)
    news = commands.add_parser("news", help="抓取热点新闻并生成带来源摘要")
    news.add_argument("--topic", default="")
    news.add_argument("--hours", type=int, choices=ALLOWED_HOURS, default=72)
    news.add_argument("--limit", type=int, default=8)
    news.add_argument("--generate", action="store_true", help="使用配置的大模型生成带引用的中文摘要")
    args = parser.parse_args()
    try:
        if args.command == "run":
            result = run(args.question, database=args.database, output_dir=args.output_dir,
                         memory_path=args.memory, planner=args.planner)
        elif args.command == "feedback":
            result = learn_from_feedback(args.text, args.memory)
        else:
            result = news_digest(args.topic, args.hours, args.limit, args.generate)
    except (ValueError, OSError) as exc:
        parser.exit(2, str(exc) + "\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
