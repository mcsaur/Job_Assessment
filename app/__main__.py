"""CLI entry point. Implements 03-query-agent 'CLI'.

    python -m app                  # build DB if missing, then interactive prompt
    python -m app ask "<question>" # answer one question
    python -m app build            # (re)run the pipeline
"""
from __future__ import annotations

import argparse
import logging
import sys

from app.config import get_settings
from app.pipeline.model import build


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(prog="python -m app", description="CloudNova revenue Q&A")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("build", help="(re)build the DuckDB file from the raw CSV")
    ask_p = sub.add_parser("ask", help="answer one question")
    ask_p.add_argument("question")
    args = parser.parse_args(argv)
    settings = get_settings()

    if args.cmd == "build":
        build(settings)
        print(f"Built {settings.db_path}")
        return 0

    # Agent commands are wired in once app/agent is implemented (spec 03).
    from app.agent.ask import run_cli  # noqa: PLC0415  (import lazily: needs anthropic)
    return run_cli(settings, args.question if args.cmd == "ask" else None)


if __name__ == "__main__":
    sys.exit(main())
