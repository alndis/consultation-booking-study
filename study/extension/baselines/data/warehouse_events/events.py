import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final


COLUMNS: Final = ("event_id", "occurred_at", "sku", "quantity")
TIMESTAMP_PATTERN = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)
QUANTITY_PATTERN = re.compile(r"[+-]?[0-9]{1,9}")


@dataclass(frozen=True)
class Event:
    event_id: str
    occurred_at: datetime
    sku: str
    quantity: int

    @classmethod
    def from_fields(cls, fields: dict[str, str]) -> "Event":
        event_id = fields["event_id"].strip()
        if not event_id:
            raise ValueError("missing_event_id")

        occurred_at = _parse_timestamp(fields["occurred_at"].strip())
        sku = fields["sku"].strip()
        if not sku:
            raise ValueError("missing_sku")

        quantity_text = fields["quantity"].strip()
        if QUANTITY_PATTERN.fullmatch(quantity_text) is None:
            raise ValueError("invalid_quantity")
        quantity = int(quantity_text)
        if quantity == 0:
            raise ValueError("invalid_quantity")

        return cls(event_id, occurred_at, sku, quantity)


def _parse_timestamp(value: str) -> datetime:
    if TIMESTAMP_PATTERN.fullmatch(value) is None:
        raise ValueError("invalid_occurred_at")
    try:
        return datetime.fromisoformat(value).astimezone(UTC)
    except (ValueError, OverflowError) as error:
        raise ValueError("invalid_occurred_at") from error
