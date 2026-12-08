"""Shared helpers for normalizing data across all F1 upstream adapters."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from ..config import SESSION_LABELS, format_utc, parse_utc, resolve_team_color
from ..models import DriverMeta, SessionInfo, SessionResultRow


def build_session_info(key: str, start_utc_str: str | None) -> SessionInfo | None:
    dt = parse_utc(start_utc_str)
    if dt is None:
        return None
    label, name, duration_mins = SESSION_LABELS[key]
    return SessionInfo(
        key=key,
        label=label,
        name=name,
        start_time_utc=format_utc(dt),
        end_time_estimate_utc=format_utc(dt + timedelta(minutes=duration_mins)),
    )


def format_seconds_lap_or_race(seconds: float | None) -> str | None:
    if seconds is None:
        return None
    try:
        val = float(seconds)
    except (TypeError, ValueError):
        return None
    if val <= 0:
        return None
    hours = int(val // 3600)
    rem = val - hours * 3600
    mins = int(rem // 60)
    secs = rem - mins * 60
    if hours > 0:
        return f"{hours}:{mins:02d}:{secs:06.3f}"
    if mins > 0:
        return f"{mins}:{secs:06.3f}"
    return f"{secs:.3f}"


def format_gap(raw_gap: Any) -> str | None:
    if raw_gap is None or raw_gap == "" or raw_gap == 0 or raw_gap == 0.0:
        return None
    if isinstance(raw_gap, list):
        # OpenF1 qualifying returns [q1_gap, q2_gap, q3_gap]; take last non-null
        non_null = [g for g in raw_gap if g is not None and g != ""]
        if not non_null:
            return None
        raw_gap = non_null[-1]
    if isinstance(raw_gap, (int, float)):
        if raw_gap == 0:
            return None
        return f"+{raw_gap:.3f}s"
    text = str(raw_gap).strip()
    if not text or text in ("0", "0.0", "0.000"):
        return None
    return text


def enrich_row(
    row: SessionResultRow,
    by_code: dict[str, DriverMeta],
    by_number: dict[int, DriverMeta],
) -> SessionResultRow:
    """Fill missing driver/team/color/headshot fields from the merged DriverMeta registry."""
    meta = None
    if row.driver_code and row.driver_code.upper() in by_code:
        meta = by_code[row.driver_code.upper()]
    elif row.driver_number is not None and row.driver_number in by_number:
        meta = by_number[row.driver_number]

    if meta:
        if not row.driver_code or row.driver_code == "???":
            row.driver_code = meta.code
        if row.driver_number is None:
            row.driver_number = meta.number
        if not row.given_name:
            row.given_name = meta.given_name
        if not row.family_name:
            row.family_name = meta.family_name
        if not row.team_id:
            row.team_id = meta.team_id
        if not row.team_name:
            row.team_name = meta.team_name
        if not row.team_color_hex or row.team_color_hex == "#888888":
            row.team_color_hex = meta.team_color_hex
        if not row.headshot_url:
            row.headshot_url = meta.headshot_url

    row.driver_code = (row.driver_code or "???").upper()
    row.team_color_hex = resolve_team_color(
        row.team_id,
        row.team_name,
        None if row.team_color_hex == "#888888" else row.team_color_hex,
    )
    return row


def match_session_key_from_name(raw_name: str | None) -> str | None:
    """Map an upstream session name (OpenF1 / LiveTiming / ESPN) to canonical key."""
    if not raw_name:
        return None
    s = raw_name.strip().lower()
    if "practice 1" in s or s in ("fp1", "p1", "free practice 1"):
        return "FP1"
    if "practice 2" in s or s in ("fp2", "p2", "free practice 2"):
        return "FP2"
    if "practice 3" in s or s in ("fp3", "p3", "free practice 3"):
        return "FP3"
    if "sprint qualifying" in s or "sprint shootout" in s or s in ("sq", "sprint_qualifying"):
        return "SQ"
    if s == "sprint" or s == "sprint race":
        return "SPRINT"
    if s == "qualifying" or s in ("quali", "q"):
        return "QUALI"
    if s == "race" or "grand prix" in s:
        return "RACE"
    return None
