import argparse
import json
from pathlib import Path

from finrag.store import DB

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
    args = parser.parse_args()
    try:
        if args.command == "run":
            result = run(args.question, database=args.database, output_dir=args.output_dir,
                         memory_path=args.memory, planner=args.planner)
        else:
            result = learn_from_feedback(args.text, args.memory)
    except (ValueError, OSError) as exc:
        parser.exit(2, str(exc) + "\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
