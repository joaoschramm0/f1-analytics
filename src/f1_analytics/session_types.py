from collections.abc import Iterable, Mapping
from typing import Any


def session_kind(session: Mapping[str, Any]) -> str:
    """OpenF1 labels both Sprint and Grand Prix sessions as Race."""
    name = str(session.get("session_name") or "").strip().lower()
    if name in {"sprint", "sprint qualifying", "sprint shootout"}:
        return name
    return str(session.get("session_type") or "").strip().lower()


def sprint_qualifiers(sessions: Iterable[Mapping[str, Any]]) -> dict[int, int]:
    """Pair each Sprint with the preceding sprint qualifier in its meeting."""
    ordered = sorted(
        (session for session in sessions if session.get("session_key") is not None),
        key=lambda session: (str(session.get("date_start") or ""), int(session["session_key"])),
    )
    qualifiers = {}
    result = {}
    for session in ordered:
        meeting = session.get("meeting_key")
        key = int(session["session_key"])
        kind = session_kind(session)
        if kind in {"sprint qualifying", "sprint shootout"}:
            qualifiers[meeting] = key
        elif kind == "sprint" and meeting in qualifiers:
            result[key] = qualifiers.pop(meeting)
    return result
