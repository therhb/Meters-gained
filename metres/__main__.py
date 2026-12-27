import argparse
import os
import sys
from pathlib import Path

from metres import ai, findings, load, metric

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


def read_env_file(path: Path = ENV_FILE) -> None:
    """Put KEY=value lines from .env into the environment; real variables win."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and not key.startswith("#"):
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m metres")
    commands = parser.add_subparsers(dest="command", required=True)
    load_parser = commands.add_parser("load", help="download and load the leagues")
    load_parser.add_argument("--league", help="one league from leagues.toml")
    run_parser = commands.add_parser("run", help="Q1 to Q4 for one league")
    run_parser.add_argument("--league", required=True, help="one league from leagues.toml")
    page_parser = commands.add_parser("findings", help="build the findings page")
    page_parser.add_argument("--league", help="default: the holdout league")
    ai_parser = commands.add_parser("ai", help="optional AI step")
    ai_parser.add_argument("action", choices=["propose", "summary"])
    ai_parser.add_argument(
        "--save-example", action="store_true", help="summary: also write examples/ai_output.md"
    )
    args = parser.parse_args(argv)

    read_env_file()
    try:
        if args.command == "load":
            print(load.run(args.league))
        elif args.command == "run":
            print(metric.run(args.league))
        elif args.command == "findings":
            print(findings.build(args.league))
        elif args.action == "propose":
            print(ai.propose())
        else:
            print(ai.summarise(args.save_example))
    except load.LoadError as error:
        sys.exit(str(error))


if __name__ == "__main__":
    main()
