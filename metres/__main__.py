import argparse
import os
import sys
from pathlib import Path

from metres import load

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
    args = parser.parse_args(argv)

    read_env_file()
    try:
        print(load.run(args.league))
    except load.LoadError as error:
        sys.exit(str(error))


if __name__ == "__main__":
    main()
