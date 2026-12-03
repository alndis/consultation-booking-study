import csv
from dataclasses import dataclass
from datetime import datetime
from typing import TextIO

from .events import COLUMNS, Event


class InvalidHeader(ValueError):
    """The input does not declare exactly the four event columns."""


@dataclass
class SkuSummary:
    net_quantity: int = 0
    event_count: int = 0
    latest_occurred_at: datetime | None = None

    def add(self, event: Event) -> None:
        self.net_quantity += event.quantity
        self.event_count += 1
        if self.latest_occurred_at is None or event.occurred_at > self.latest_occurred_at:
            self.latest_occurred_at = event.occurred_at

    def as_dict(self, sku: str) -> dict[str, str | int]:
        assert self.latest_occurred_at is not None
        return {
            "sku": sku,
            "net_quantity": self.net_quantity,
            "event_count": self.event_count,
            "latest_occurred_at": self.latest_occurred_at.isoformat().removesuffix("+00:00") + "Z",
        }


def build_report(stream: TextIO) -> dict[str, object]:
    reader = csv.reader(stream, strict=True)
    header = next(reader, [])
    if len(header) != len(COLUMNS) or set(header) != set(COLUMNS):
        raise InvalidHeader(f"expected CSV header with columns {', '.join(COLUMNS)}")

    summaries: dict[str, SkuSummary] = {}
    seen_ids: set[str] = set()
    invalid_rows: list[dict[str, int | str]] = []
    duplicate_count = 0
    previous_line = reader.line_num

    for fields in reader:
        row_line = previous_line + 1
        previous_line = reader.line_num
        if not fields:
            continue
        if len(fields) != len(header):
            invalid_rows.append({"line": row_line, "reason": "wrong_field_count"})
            continue
        try:
            event = Event.from_fields(dict(zip(header, fields, strict=True)))
        except ValueError as error:
            invalid_rows.append({"line": row_line, "reason": str(error)})
            continue
        if event.event_id in seen_ids:
            duplicate_count += 1
            continue

        seen_ids.add(event.event_id)
        if event.sku not in summaries:
            summaries[event.sku] = SkuSummary()
        summaries[event.sku].add(event)

    return {
        "accepted_count": len(seen_ids),
        "duplicate_count": duplicate_count,
        "invalid_count": len(invalid_rows),
        "invalid_rows": invalid_rows,
        "by_sku": [summaries[sku].as_dict(sku) for sku in sorted(summaries)],
    }
