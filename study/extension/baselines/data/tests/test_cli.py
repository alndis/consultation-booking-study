import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class CliTests(unittest.TestCase):
    def invoke_cli(self, csv_file: Path) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            [sys.executable, "-B", "-m", "warehouse_events", str(csv_file)],
            cwd=PROJECT_ROOT,
            capture_output=True,
            check=False,
        )

    def test_fixture_produces_a_reproducible_report(self) -> None:
        csv_file = PROJECT_ROOT / "fixtures" / "events.csv"
        initial = self.invoke_cli(csv_file)
        repeat = self.invoke_cli(csv_file)

        self.assertEqual(initial.returncode, 0, initial.stderr)
        self.assertEqual(repeat.returncode, 0, repeat.stderr)
        self.assertEqual(initial.stdout, repeat.stdout)
        report = json.loads(initial.stdout)
        self.assertEqual(report["accepted_count"], 4)
        self.assertEqual(report["duplicate_count"], 1)
        self.assertEqual(report["invalid_count"], 2)
        self.assertEqual(report["by_sku"][0]["net_quantity"], 9)

    def test_accepts_utf8_bom(self) -> None:
        with TemporaryDirectory() as directory:
            csv_file = Path(directory) / "events.csv"
            csv_file.write_text(
                "event_id,occurred_at,sku,quantity\none,2026-01-15T08:00:00Z,КОРОБКА,2\n",
                encoding="utf-8-sig",
            )
            result = self.invoke_cli(csv_file)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["by_sku"][0]["sku"], "КОРОБКА")

    def test_cli_writes_no_partial_report_when_csv_parsing_fails(self) -> None:
        with TemporaryDirectory() as directory:
            csv_file = Path(directory) / "events.csv"
            csv_file.write_text(
                'event_id,occurred_at,sku,quantity\n'
                'one,2026-01-15T08:00:00Z,BOX-M,2\n'
                'two,2026-01-15T08:00:00Z,"BOX-M,2\n',
                encoding="utf-8",
            )
            result = self.invoke_cli(csv_file)

        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, b"")
        self.assertIn(b"error:", result.stderr)
