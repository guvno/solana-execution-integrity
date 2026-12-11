"""Command-line entry point for offline fixture replay."""

import argparse
import json
import sqlite3
import sys

from .observations import IntegrityError
from .replay import load_fixture, replay


def main() -> int:
    parser = argparse.ArgumentParser(description="Replay synthetic execution events without network access.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    replay_parser = subparsers.add_parser("replay", help="replay a bounded JSON fixture in a temporary database")
    replay_parser.add_argument("fixture")
    arguments = parser.parse_args()
    try:
        report = replay(load_fixture(arguments.fixture))
    except (IntegrityError, OSError, sqlite3.Error) as error:
        print(json.dumps({"error": str(error)}, sort_keys=True), file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
