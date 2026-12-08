"""sportstimes/f1 (f1calendar.com) raw GitHub JSON calendar adapter.

Ultra-reliable backup schedule source with exact UTC timestamps for every session.
"""

from __future__ import annotations

from typing import Any

from ..config import CIRCUIT_DISPLAY_NAMES, normalize_circuit_id
from ..http_client import F1HttpClient
from ..models import CircuitInfo, RaceWeekend
from . import build_session_info

SOURCE = "sportstimes"
RAW_URL_TEMPLATE = "https://raw.githubusercontent.com/sportstimes/f1/main/_db/f1/{year}.json"

# Maps sportstimes race name / location -> clean canonical country name
_COUNTRY_MAP: dict[str, str] = {
    "sakhir": "Bahrain",
    "bahrain": "Bahrain",
    "jeddah": "Saudi Arabia",
    "saudi arabian": "Saudi Arabia",
    "saudi arabia": "Saudi Arabia",
    "melbourne": "Australia",
    "australian": "Australia",
    "suzuka": "Japan",
    "japanese": "Japan",
    "shanghai": "China",
    "chinese": "China",
    "miami": "USA",
    "austin": "USA",
    "las vegas": "USA",
    "united states": "USA",
    "montreal": "Canada",
    "canadian": "Canada",
    "monte carlo": "Monaco",
    "monaco": "Monaco",
    "portimao": "Portugal",
    "portimão": "Portugal",
    "portuguese": "Portugal",
    "silverstone": "UK",
    "british": "UK",
    "spielberg": "Austria",
    "austrian": "Austria",
    "spa-francorchamps": "Belgium",
    "belgian": "Belgium",
    "budapest": "Hungary",
    "hungarian": "Hungary",
    "zandvoort": "Netherlands",
    "dutch": "Netherlands",
    "monza": "Italy",
    "imola": "Italy",
    "italian": "Italy",
    "emilia romagna": "Italy",
    "madrid": "Spain",
    "barcelona": "Spain",
    "spanish": "Spain",
    "baku": "Azerbaijan",
    "azerbaijan": "Azerbaijan",
    "istanbul": "Turkey",
    "turkish": "Turkey",
    "singapore": "Singapore",
    "mexico city": "Mexico",
    "mexican": "Mexico",
    "sao paulo": "Brazil",
    "são paulo": "Brazil",
    "brazilian": "Brazil",
    "doha": "Qatar",
    "lusail": "Qatar",
    "qatar": "Qatar",
    "yas marina": "UAE",
    "abu dhabi": "UAE",
    "sepang": "Malaysia",
    "malaysian": "Malaysia",
}


def _resolve_country(location: str, race_name: str) -> str:
    for candidate in (location, race_name):
        key = candidate.strip().lower().replace(" grand prix", "").strip()
        if key in _COUNTRY_MAP:
            return _COUNTRY_MAP[key]
    return race_name.replace(" Grand Prix", "").strip() or location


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
        country = _resolve_country(location, name)
        circuit_id = normalize_circuit_id(None, location, country)
        circuit = CircuitInfo(
            id=circuit_id,
            name=CIRCUIT_DISPLAY_NAMES.get(circuit_id, location or name),
            locality=location,
            country=country,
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
