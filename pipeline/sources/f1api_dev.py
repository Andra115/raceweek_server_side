"""F1API.dev adapter (https://f1api.dev/api/).

Free, open-source community API covering:
- Full season schedule (`/api/current` or `/api/{year}`)
- ALL session results: `fp1`, `fp2`, `fp3`, `sprint/qualy`, `sprint/race`, `qualy`, `race`
- Driver & Constructor Championship standings
"""

from __future__ import annotations

from typing import Any

from ..config import normalize_circuit_id, resolve_team_color
from ..http_client import F1HttpClient
from ..models import (
    CircuitInfo,
    ConstructorStandingRow,
    DriverStandingRow,
    RaceWeekend,
    SessionResultRow,
    StandingsBundle,
)
from . import build_session_info

BASE_URL = "https://f1api.dev/api"
SOURCE = "f1api_dev"
PACE_SEC = 0.35


def _to_int(val: Any) -> int | None:
    try:
        return int(val) if val not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _combine_dt(obj: Any) -> str | None:
    if not isinstance(obj, dict):
        return None
    date_s = obj.get("date")
    time_s = obj.get("time")
    if not date_s:
        return None
    if not time_s:
        return f"{date_s}T12:00:00Z"
    clean = str(time_s)
    if not clean.endswith("Z"):
        clean = f"{clean}Z"
    return f"{date_s}T{clean}"


def fetch_season_schedule(http: F1HttpClient, season: int | str = "current") -> tuple[int, list[RaceWeekend]] | None:
    url = f"{BASE_URL}/current" if season == "current" else f"{BASE_URL}/{season}"
    data = http.get_json(SOURCE, url, min_interval_sec=PACE_SEC, allow_404=True)
    if not isinstance(data, dict):
        return None

    races_raw = data.get("races") or []
    if not isinstance(races_raw, list) or not races_raw:
        return None

    detected_season = _to_int(data.get("season")) or 0
    weekends: list[RaceWeekend] = []

    for r in races_raw:
        if not isinstance(r, dict):
            continue
        circ = r.get("circuit") or {}
        country = str(circ.get("country") or "")
        city = str(circ.get("city") or "")
        circuit = CircuitInfo(
            id=normalize_circuit_id(circ.get("circuitId"), city, country),
            name=str(circ.get("circuitName") or ""),
            locality=city,
            country=country,
        )

        sched = r.get("schedule") or {}
        sessions = []
        mapping = [
            ("FP1", sched.get("fp1")),
            ("FP2", sched.get("fp2")),
            ("FP3", sched.get("fp3")),
            ("SQ", sched.get("sprintQualy")),
            ("SPRINT", sched.get("sprintRace")),
            ("QUALI", sched.get("qualy")),
            ("RACE", sched.get("race")),
        ]
        for key, obj in mapping:
            si = build_session_info(key, _combine_dt(obj))
            if si:
                sessions.append(si)

        if not sessions:
            continue
        sessions.sort(key=lambda s: s.start_time_utc)

        weekends.append(
            RaceWeekend(
                season=detected_season,
                round=_to_int(r.get("round")) or (len(weekends) + 1),
                race_name=str(r.get("raceName") or ""),
                official_name=str(r.get("raceName") or ""),
                circuit=circuit,
                is_sprint_weekend=any(s.key in ("SQ", "SPRINT") for s in sessions),
                date_start=sessions[0].start_time_utc[:10],
                date_end=sessions[-1].start_time_utc[:10],
                sessions=sessions,
            )
        )

    weekends.sort(key=lambda w: w.round)
    return (detected_season, weekends) if weekends else None


def fetch_session_results(
    http: F1HttpClient,
    season: int,
    round_num: int,
    session_key: str,
) -> list[SessionResultRow] | None:
    endpoint_map = {
        "FP1": ("fp1", "fp1Results"),
        "FP2": ("fp2", "fp2Results"),
        "FP3": ("fp3", "fp3Results"),
        "SQ": ("sprint/qualy", "sprintQualyResults"),
        "SPRINT": ("sprint/race", "sprintRaceResults"),
        "QUALI": ("qualy", "qualyResults"),
        "RACE": ("race", "results"),
    }
    if session_key not in endpoint_map:
        return None

    path, result_field = endpoint_map[session_key]
    data = http.get_json(
        SOURCE,
        f"{BASE_URL}/{season}/{round_num}/{path}",
        min_interval_sec=PACE_SEC,
        allow_404=True,
    )
    if not isinstance(data, dict):
        return None

    races = data.get("races")
    container = races if isinstance(races, dict) else (races[0] if isinstance(races, list) and races else data)
    if not isinstance(container, dict):
        return None

    raw_rows = container.get(result_field) or container.get("results") or []
    if not isinstance(raw_rows, list) or not raw_rows:
        return None

    results: list[SessionResultRow] = []
    for idx, item in enumerate(raw_rows, start=1):
        if not isinstance(item, dict):
            continue
        drv = item.get("driver") or {}
        team = item.get("team") or {}
        code = str(drv.get("shortName") or drv.get("surname", "???")[:3]).strip().upper()
        team_id = str(team.get("teamId") or "")
        team_name = str(team.get("teamName") or "")
        pos = _to_int(item.get("position")) or idx

        q1 = item.get("q1") or item.get("sq1")
        q2 = item.get("q2") or item.get("sq2")
        q3 = item.get("q3") or item.get("sq3")
        time_val = q3 or q2 or q1 or item.get("time") or item.get("fastLap")

        results.append(
            SessionResultRow(
                position=pos,
                driver_code=code,
                driver_number=_to_int(drv.get("number")),
                given_name=str(drv.get("name") or ""),
                family_name=str(drv.get("surname") or ""),
                team_id=team_id,
                team_name=team_name,
                team_color_hex=resolve_team_color(team_id, team_name),
                time=str(time_val) if time_val else None,
                points=float(item.get("points", 0) or 0),
                status="DNF" if item.get("retired") else "Finished",
            )
        )

    results.sort(key=lambda r: r.position)
    return results or None


def fetch_standings(http: F1HttpClient, season: int | str = "current", fallback_round: int = 0) -> StandingsBundle | None:
    prefix = "current" if season == "current" else str(season)
    drv_data = http.get_json(
        SOURCE,
        f"{BASE_URL}/{prefix}/drivers-championship",
        min_interval_sec=PACE_SEC,
        allow_404=True,
    )
    cons_data = http.get_json(
        SOURCE,
        f"{BASE_URL}/{prefix}/constructors-championship",
        min_interval_sec=PACE_SEC,
        allow_404=True,
    )

    drv_list = (drv_data or {}).get("drivers_championship") or []
    cons_list = (cons_data or {}).get("constructors_championship") or []
    if not drv_list and not cons_list:
        return None

    detected_season = _to_int((drv_data or cons_data or {}).get("season")) or (int(season) if isinstance(season, int) else 0)

    drivers: list[DriverStandingRow] = []
    for idx, item in enumerate(drv_list, start=1):
        drv = item.get("driver") or {}
        team = item.get("team") or {}
        team_id = str(item.get("teamId") or team.get("teamId") or "")
        team_name = str(team.get("teamName") or "")
        code = str(drv.get("shortName") or drv.get("surname", "???")[:3]).strip().upper()
        drivers.append(
            DriverStandingRow(
                position=_to_int(item.get("position")) or idx,
                points=float(item.get("points", 0) or 0),
                wins=_to_int(item.get("wins")) or 0,
                driver_id=str(item.get("driverId") or drv.get("driverId") or ""),
                code=code,
                number=_to_int(drv.get("number")),
                given_name=str(drv.get("name") or ""),
                family_name=str(drv.get("surname") or ""),
                nationality=str(drv.get("nationality") or ""),
                team_id=team_id,
                team_name=team_name,
                team_color_hex=resolve_team_color(team_id, team_name),
            )
        )

    constructors: list[ConstructorStandingRow] = []
    for idx, item in enumerate(cons_list, start=1):
        team = item.get("team") or {}
        team_id = str(item.get("teamId") or team.get("teamId") or "")
        team_name = str(team.get("teamName") or "")
        constructors.append(
            ConstructorStandingRow(
                position=_to_int(item.get("position")) or idx,
                points=float(item.get("points", 0) or 0),
                wins=_to_int(item.get("wins")) or 0,
                team_id=team_id,
                name=team_name,
                nationality=str(team.get("country") or ""),
                team_color_hex=resolve_team_color(team_id, team_name),
            )
        )

    return StandingsBundle(
        season=detected_season,
        as_of_round=fallback_round,
        source=SOURCE,
        drivers=drivers,
        constructors=constructors,
    )
