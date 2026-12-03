import argparse
import csv
import json
from pathlib import Path

from .report import InvalidHeader, build_report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Summarize warehouse events from a CSV file.")
    parser.add_argument("csv_file", type=Path, help="path to a UTF-8 CSV file")
    args = parser.parse_args(argv)

    try:
        with args.csv_file.open(encoding="utf-8-sig", newline="") as stream:
            report = build_report(stream)
    except (OSError, UnicodeError, csv.Error, InvalidHeader) as error:
        parser.error(str(error))

    print(json.dumps(report, indent=2))
    return 0
