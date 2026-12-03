import json
import sqlite3
from dataclasses import dataclass

Result = dict[str, int | str]

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY,
    payload TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued', 'running', 'succeeded', 'failed')),
    error TEXT
);
CREATE TABLE IF NOT EXISTS job_effects (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    result TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS jobs_status_id ON jobs(status, id);
CREATE INDEX IF NOT EXISTS job_effects_job_id ON job_effects(job_id, id);
"""

JOB_VIEW = """
SELECT jobs.id, jobs.payload, jobs.status, jobs.error,
       (SELECT result FROM job_effects
        WHERE job_id = jobs.id ORDER BY id DESC LIMIT 1) AS result
FROM jobs
"""


@dataclass(frozen=True)
class Job:
    id: int
    payload: str
    status: str
    error: str | None
    result: Result | None


class QueueStore:
    def __init__(self, connection: sqlite3.Connection):
        self.connection = connection
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.connection.executescript(SCHEMA)

    def enqueue(self, payload: str) -> Job:
        with self.connection:
            cursor = self.connection.execute("INSERT INTO jobs (payload) VALUES (?)", (payload,))
        return self.get(cursor.lastrowid)

    def get(self, job_id: int) -> Job:
        row = self.connection.execute(JOB_VIEW + "WHERE jobs.id = ?", (job_id,)).fetchone()
        if row is None:
            raise LookupError(f"Unknown job {job_id}")
        return self._job(row)

    def list_jobs(self) -> list[Job]:
        rows = self.connection.execute(JOB_VIEW + "ORDER BY jobs.id")
        return [self._job(row) for row in rows]

    def claim(self) -> Job | None:
        with self.connection:
            self.connection.execute("BEGIN IMMEDIATE")
            row = self.connection.execute(
                "SELECT id FROM jobs WHERE status = 'queued' ORDER BY id LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            self.connection.execute(
                "UPDATE jobs SET status = 'running' WHERE id = ?", (row["id"],)
            )
        return self.get(row["id"])

    def record_effect(self, job_id: int, result: Result) -> None:
        with self.connection:
            self.connection.execute(
                "INSERT INTO job_effects (job_id, result) VALUES (?, ?)",
                (job_id, json.dumps(result, ensure_ascii=False, sort_keys=True)),
            )

    def succeed(self, job_id: int) -> Job:
        return self._finish(job_id, "succeeded", None)

    def fail(self, job_id: int, error: str) -> Job:
        return self._finish(job_id, "failed", error)

    def _finish(self, job_id: int, status: str, error: str | None) -> Job:
        with self.connection:
            cursor = self.connection.execute(
                "UPDATE jobs SET status = ?, error = ? WHERE id = ? AND status = 'running'",
                (status, error, job_id),
            )
            if cursor.rowcount != 1:
                raise RuntimeError(f"Job {job_id} is not running")
        return self.get(job_id)

    @staticmethod
    def _job(row: sqlite3.Row) -> Job:
        result = json.loads(row["result"]) if row["result"] is not None else None
        return Job(row["id"], row["payload"], row["status"], row["error"], result)
