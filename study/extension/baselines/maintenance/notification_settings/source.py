"""Read a local rule document from disk."""

import json
from os import PathLike
from pathlib import Path

from .rules import NotificationRules, RulesValidationError, parse_rules


def load_rules(path: str | PathLike[str]) -> NotificationRules:
    """Load UTF-8 JSON, preserving OSError for failures to read the file."""
    try:
        data = json.loads(
            Path(path).read_text(encoding="utf-8"),
            object_pairs_hook=_unique_object,
        )
    except RulesValidationError:
        raise
    except (ValueError, RecursionError) as error:
        raise RulesValidationError(f"invalid UTF-8 JSON in {path}: {error}") from error
    return parse_rules(data)


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise RulesValidationError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result
