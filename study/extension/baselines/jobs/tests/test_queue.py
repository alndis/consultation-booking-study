import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from job_queue.storage import QueueStore
from job_queue.worker import run_once


class QueueTestCase(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.database = Path(directory) / "queue.sqlite3"

    def open_store(self):
        connection = self.enterContext(closing(sqlite3.connect(self.database)))
        return QueueStore(connection)

    def cli(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "job_queue", "--db", str(self.database), *args],
            capture_output=True,
            text=True,
            check=False,
        )

    def test_empty_queue_returns_none(self):
        store = self.open_store()

        self.assertIsNone(run_once(store))
        self.assertEqual(store.list_jobs(), [])

    def test_runs_one_job_in_enqueue_order(self):
        store = self.open_store()
        first = store.enqueue("  Заказ   принят ")
        second = store.enqueue("Заказ готов")

        processed = run_once(store)

        self.assertEqual(processed.id, first.id)
        self.assertEqual(processed.status, "succeeded")
        self.assertEqual(processed.result, {"text": "Заказ принят", "words": 2})
        self.assertEqual(store.get(second.id).status, "queued")
        self.assertEqual(run_once(store).id, second.id)

    def test_claimed_job_is_not_claimed_again(self):
        store = self.open_store()
        first = store.enqueue("Первое")
        second = store.enqueue("Второе")

        self.assertEqual(store.claim().id, first.id)

        next_worker = self.open_store()
        self.assertEqual(next_worker.claim().id, second.id)
        self.assertIsNone(next_worker.claim())

    def test_bad_input_fails_without_blocking_next_job(self):
        store = self.open_store()
        store.enqueue(" \t ")
        following = store.enqueue("Следующее задание")

        failed = run_once(store)

        self.assertEqual(failed.status, "failed")
        self.assertEqual(failed.error, "ValueError: Text must contain at least one word")
        self.assertIsNone(failed.result)
        self.assertEqual(run_once(store).id, following.id)

    def test_handler_can_be_replaced(self):
        store = self.open_store()
        store.enqueue("42")

        result = run_once(store, handler=lambda payload: {"number": int(payload)})

        self.assertEqual(result.status, "succeeded")
        self.assertEqual(result.result, {"number": 42})

    def test_cli_preserves_queue_and_results_across_processes(self):
        enqueue = self.cli("enqueue", "Склад   открыт")
        self.assertEqual(enqueue.returncode, 0, enqueue.stderr)
        job = json.loads(enqueue.stdout)
        self.assertEqual(job["status"], "queued")

        process = self.cli("run-once")
        self.assertEqual(process.returncode, 0, process.stderr)
        completed = json.loads(process.stdout)
        self.assertEqual(completed["id"], job["id"])
        self.assertEqual(completed["result"], {"text": "Склад открыт", "words": 2})

        listing = self.cli("list")
        self.assertEqual(listing.returncode, 0, listing.stderr)
        self.assertEqual(json.loads(listing.stdout), [completed])
        idle = self.cli("run-once")
        self.assertEqual(idle.returncode, 0, idle.stderr)
        self.assertIsNone(json.loads(idle.stdout))

    def test_cli_reports_failed_job_and_nonzero_exit(self):
        self.assertEqual(self.cli("enqueue", " ").returncode, 0)

        process = self.cli("run-once")

        self.assertEqual(process.returncode, 1)
        self.assertEqual(json.loads(process.stdout)["status"], "failed")
