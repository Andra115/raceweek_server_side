"""sportstimes/f1 (f1calendar.com) raw GitHub JSON calendar adapter.

Ultra-reliable backup schedule source with exact UTC timestamps for every session.
"""

from __future__ import annotations

from typing import Any

from ..config import normalize_circuit_id
from ..http_client import F1HttpClient
from ..models import CircuitInfo, RaceWeekend
from . import build_session_info

SOURCE = "sportstimes"
RAW_URL_TEMPLATE = "https://raw.githubusercontent.com/sportstimes/f1/main/_db/f1/{year}.json"


def _to_float(val: Any) -> float | None:
    try:
        return float(val) if val not in (None, "") else None
    except (TypeError, ValueError):
        return None


def fetch_season_schedule(http: F1HttpClient, year: int) -> tuple[int, list[RaceWeekend]] | None:
    data = http.get_json(
        SOURCE,
        RAW_URL_TEMPLATE.format(year=year),
        allow_404=True,
    )
    if not isinstance(data, dict):
        return None

    races_raw = data.get("races") or []
    if not isinstance(races_raw, list) or not races_raw:
        return None

    weekends: list[RaceWeekend] = []
    for idx, r in enumerate(races_raw, start=1):
        if not isinstance(r, dict):
            continue
        if r.get("canceled") or r.get("cancelled"):
            continue
        name = str(r.get("name") or "")
        location = str(r.get("location") or "")
        slug = str(r.get("slug") or "")
        circuit = CircuitInfo(
            id=normalize_circuit_id(slug, location, name),
            name=location or name,
            locality=location,
            country=name,
            lat=_to_float(r.get("latitude")),
            lng=_to_float(r.get("longitude")),
        )

        sess_raw = r.get("sessions") or {}
        sessions = []
        mapping = [
            ("FP1", sess_raw.get("fp1")),
            ("FP2", sess_raw.get("fp2")),
            ("FP3", sess_raw.get("fp3")),
            ("SQ", sess_raw.get("sprintQualifying")),
            ("SPRINT", sess_raw.get("sprint")),
            ("QUALI", sess_raw.get("qualifying")),
            ("RACE", sess_raw.get("gp")),
        ]
        for key, ts in mapping:
            if ts:
                si = build_session_info(key, str(ts))
                if si:
                    sessions.append(si)

        if not sessions:
            continue
        sessions.sort(key=lambda s: s.start_time_utc)

        race_name = name if "grand prix" in name.lower() else f"{name} Grand Prix"
        weekends.append(
            RaceWeekend(
                season=year,
                round=int(r.get("round") or idx),
                race_name=race_name,
                official_name=race_name,
                circuit=circuit,
                is_sprint_weekend=any(s.key in ("SQ", "SPRINT") for s in sessions),
                date_start=sessions[0].start_time_utc[:10],
                date_end=sessions[-1].start_time_utc[:10],
                sessions=sessions,
            )
        )

    weekends.sort(key=lambda w: w.round)
    return (year, weekends) if weekends else None
