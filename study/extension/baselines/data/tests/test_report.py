import csv
import unittest
from io import StringIO

from warehouse_events.report import InvalidHeader, build_report


HEADER = "event_id,occurred_at,sku,quantity\n"


class ReportTests(unittest.TestCase):
    def test_aggregates_by_sku_and_compares_normalized_timestamps(self) -> None:
        report = build_report(StringIO(
            HEADER
            + "one,2026-01-15T11:00:00+03:00,BOX-M,10\n"
            + "two,2026-01-15T07:00:00-03:00,BOX-M,-10\n"
            + "three,2026-01-15T08:30:00.125Z,BOX-A,2\n"
        ))

        self.assertEqual(report["accepted_count"], 3)
        self.assertEqual(report["duplicate_count"], 0)
        self.assertEqual(report["by_sku"], [
            {"sku": "BOX-A", "net_quantity": 2, "event_count": 1,
             "latest_occurred_at": "2026-01-15T08:30:00.125000Z"},
            {"sku": "BOX-M", "net_quantity": 0, "event_count": 2,
             "latest_occurred_at": "2026-01-15T10:00:00Z"},
        ])

    def test_only_first_valid_occurrence_of_each_event_id_is_accepted(self) -> None:
        report = build_report(StringIO(
            HEADER
            + "one,2026-01-15T08:00:00Z,BOX-M,bad\n"
            + "one,2026-01-15T08:00:00Z,BOX-M,10\n"
            + "one,2026-01-15T10:00:00Z,BOX-A,-2\n"
            + "one,2026-01-15T08:00:00Z,BOX-M,0\n"
        ))

        self.assertEqual(report["accepted_count"], 1)
        self.assertEqual(report["duplicate_count"], 1)
        self.assertEqual(report["invalid_count"], 2)
        self.assertEqual(report["invalid_rows"], [
            {"line": 2, "reason": "invalid_quantity"},
            {"line": 5, "reason": "invalid_quantity"},
        ])
        self.assertEqual(report["by_sku"], [
            {"sku": "BOX-M", "net_quantity": 10, "event_count": 1,
             "latest_occurred_at": "2026-01-15T08:00:00Z"},
        ])

    def test_tracks_physical_row_starts_and_skips_empty_lines(self) -> None:
        report = build_report(StringIO(
            HEADER + '\none,2026-01-15T08:00:00Z,"BOX\nM",bad\ntwo,missing\n'
        ))

        self.assertEqual(report["invalid_rows"], [
            {"line": 3, "reason": "invalid_quantity"},
            {"line": 5, "reason": "wrong_field_count"},
        ])

    def test_accepts_reordered_columns_and_quoted_sku(self) -> None:
        report = build_report(StringIO(
            'sku,quantity,event_id,occurred_at\n"BOX,M",7,one,2026-01-15T08:00:00Z\n'
        ))

        self.assertEqual(report["by_sku"], [
            {"sku": "BOX,M", "net_quantity": 7, "event_count": 1,
             "latest_occurred_at": "2026-01-15T08:00:00Z"},
        ])

    def test_returns_empty_report_for_header_without_data(self) -> None:
        self.assertEqual(build_report(StringIO(HEADER)), {
            "accepted_count": 0,
            "duplicate_count": 0,
            "invalid_count": 0,
            "invalid_rows": [],
            "by_sku": [],
        })

    def test_rejects_missing_or_duplicate_header_columns(self) -> None:
        for header in ("", "event_id,occurred_at,sku\n", "event_id,occurred_at,sku,sku\n"):
            with self.subTest(header=header):
                with self.assertRaises(InvalidHeader):
                    build_report(StringIO(header))

    def test_rejects_malformed_csv_records(self) -> None:
        with self.assertRaises(csv.Error):
            build_report(StringIO(HEADER + 'one,2026-01-15T08:00:00Z,"BOX-M,10\n'))
