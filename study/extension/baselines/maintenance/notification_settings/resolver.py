"""Resolve the source and value of each notification setting."""

from typing import Literal, TypedDict

from .rules import NotificationRules, SettingValue

SettingSource = Literal["global", "team", "user"]


class ResolvedSetting(TypedDict):
    value: SettingValue
    source: SettingSource


def resolve_settings(
    rules: NotificationRules, *, team: str | None = None, user: str | None = None
) -> dict[str, ResolvedSetting]:
    """Apply user, team, then global precedence separately for each setting."""
    effective: dict[str, ResolvedSetting] = {
        name: {"value": rules.global_settings[name], "source": "global"}
        for name in sorted(rules.global_settings)
    }
    if team is not None:
        for name, value in rules.teams.get(team, {}).items():
            effective[name] = {"value": value, "source": "team"}
    if user is not None:
        for name, value in rules.users.get(user, {}).items():
            effective[name] = {"value": value, "source": "user"}
    return effective
