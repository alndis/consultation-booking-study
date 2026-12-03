"""Command-line entry point for notification settings."""

import argparse
import json
from pathlib import Path
import sys

from . import RulesValidationError, load_rules, resolve_settings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m notification_settings",
        description="Resolve notification settings from a local JSON rules file.",
    )
    parser.add_argument("rules", type=Path, help="path to a UTF-8 JSON rules file")
    parser.add_argument("--team", help="team identifier")
    parser.add_argument("--user", help="user identifier")
    args = parser.parse_args(argv)

    try:
        rules = load_rules(args.rules)
    except (OSError, RulesValidationError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    output = resolve_settings(rules, team=args.team, user=args.user)
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
