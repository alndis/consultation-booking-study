import argparse
import json
import sqlite3
import sys
from contextlib import closing
from dataclasses import asdict

from .storage import QueueStore
from .worker import run_once


def main() -> int:
    parser = argparse.ArgumentParser(description="Process synthetic text jobs in a local queue.")
    parser.add_argument("--db", default="queue.sqlite3", help="SQLite database path")
    commands = parser.add_subparsers(dest="command", required=True)
    enqueue = commands.add_parser("enqueue", help="Enqueue a text payload")
    enqueue.add_argument("text")
    commands.add_parser("list", help="List jobs in enqueue order")
    commands.add_parser("run-once", help="Process one queued job")
    args = parser.parse_args()

    exit_code = 0
    try:
        with closing(sqlite3.connect(args.db)) as connection:
            store = QueueStore(connection)
            if args.command == "enqueue":
                output = asdict(store.enqueue(args.text))
            elif args.command == "list":
                output = [asdict(job) for job in store.list_jobs()]
            else:
                job = run_once(store)
                output = asdict(job) if job is not None else None
                if job is not None and job.status == "failed":
                    exit_code = 1
    except sqlite3.Error as error:
        print(f"SQLite error: {error}", file=sys.stderr)
        return 1

    print(json.dumps(output, ensure_ascii=False))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
