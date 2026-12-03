"""Rule schema and validation for the legacy JSON format."""

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

SettingValue = bool | str

_SETTING_NAMES = ("email", "push", "digest")
_DIGEST_VALUES = ("off", "daily", "weekly")
_DOCUMENT_FIELDS = frozenset({"schema_version", "global", "teams", "users"})


class RulesValidationError(ValueError):
    """A rule document failed to decode or violates the schema."""


@dataclass(frozen=True)
class NotificationRules:
    global_settings: Mapping[str, SettingValue]
    teams: Mapping[str, Mapping[str, SettingValue]]
    users: Mapping[str, Mapping[str, SettingValue]]


def parse_rules(document: object) -> NotificationRules:
    """Validate a version 1 document and return a read-only copy of its rules."""
    data = _require_object(document, "rules")
    for field in data:
        if field not in _DOCUMENT_FIELDS:
            raise RulesValidationError(f"unknown document field {field!r}")

    version = data.get("schema_version", 1)
    if type(version) is not int or version != 1:
        raise RulesValidationError("schema_version must be the integer 1")
    if "global" not in data:
        raise RulesValidationError("global is required")

    return NotificationRules(
        global_settings=_parse_settings(data["global"], "global", complete=True),
        teams=_parse_overrides(data.get("teams", {}), "teams"),
        users=_parse_overrides(data.get("users", {}), "users"),
    )


def _require_object(value: object, location: str) -> dict:
    if not isinstance(value, dict):
        raise RulesValidationError(f"{location} must be an object")
    return value


def _parse_settings(
    value: object, location: str, *, complete: bool = False
) -> Mapping[str, SettingValue]:
    settings = _require_object(value, location)
    parsed: dict[str, SettingValue] = {}
    for name, setting in settings.items():
        if name not in _SETTING_NAMES:
            raise RulesValidationError(f"unknown setting {name!r} in {location}")
        if name == "digest":
            if not isinstance(setting, str) or setting not in _DIGEST_VALUES:
                raise RulesValidationError(f"{location}.digest must be off, daily, or weekly")
        elif type(setting) is not bool:
            raise RulesValidationError(f"{location}.{name} must be a boolean")
        parsed[name] = setting

    if complete:
        for name in _SETTING_NAMES:
            if name not in parsed:
                raise RulesValidationError(f"{location}.{name} is required")
    return MappingProxyType(parsed)


def _parse_overrides(
    value: object, layer: str
) -> Mapping[str, Mapping[str, SettingValue]]:
    overrides = _require_object(value, layer)
    parsed: dict[str, Mapping[str, SettingValue]] = {}
    for identifier, settings in overrides.items():
        if not isinstance(identifier, str) or not identifier:
            raise RulesValidationError(f"{layer} identifiers must be nonempty strings")
        parsed[identifier] = _parse_settings(settings, f"{layer}[{identifier!r}]")
    return MappingProxyType(parsed)
