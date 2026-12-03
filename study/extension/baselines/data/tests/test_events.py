import unittest
from datetime import UTC, datetime

from warehouse_events.events import Event


class EventTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fields = {
            "event_id": " evt-01 ",
            "occurred_at": " 2026-01-15T00:30:00.25+03:00 ",
            "sku": " BOX-M ",
            "quantity": " -3 ",
        }

    def test_strips_fields_and_normalizes_timestamp_across_day_boundary(self) -> None:
        event = Event.from_fields(self.fields)

        self.assertEqual(event.event_id, "evt-01")
        self.assertEqual(event.occurred_at, datetime(2026, 1, 14, 21, 30, 0, 250000, UTC))
        self.assertEqual(event.sku, "BOX-M")
        self.assertEqual(event.quantity, -3)

    def test_accepts_utc_timestamps_and_explicit_positive_quantities(self) -> None:
        event = Event.from_fields(
            self.fields | {"occurred_at": "2026-01-15T00:30:00Z", "quantity": "+999999999"}
        )

        self.assertEqual(event.occurred_at, datetime(2026, 1, 15, 0, 30, tzinfo=UTC))
        self.assertEqual(event.quantity, 999999999)

    def test_rejects_bad_timestamps(self) -> None:
        for timestamp in (
            "2026-01-15T00:30:00",
            "2026-02-29T00:30:00Z",
            "2026-01-15T00:30:00+00:60",
            "2026-01-15T00:30:00.1234567Z",
            "0001-01-01T00:30:00+03:00",
        ):
            with self.subTest(timestamp=timestamp):
                with self.assertRaisesRegex(ValueError, "^invalid_occurred_at$"):
                    Event.from_fields(self.fields | {"occurred_at": timestamp})

    def test_rejects_bad_quantities(self) -> None:
        for quantity in ("", "0", "1.5", "1_000", "1000000000"):
            with self.subTest(quantity=quantity):
                with self.assertRaisesRegex(ValueError, "^invalid_quantity$"):
                    Event.from_fields(self.fields | {"quantity": quantity})

    def test_rejects_missing_identifiers(self) -> None:
        for field in ("event_id", "sku"):
            with self.subTest(field=field):
                with self.assertRaisesRegex(ValueError, f"^missing_{field}$"):
                    Event.from_fields(self.fields | {field: " "})
