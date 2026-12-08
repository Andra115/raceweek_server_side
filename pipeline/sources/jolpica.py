"""Jolpica-F1 (Ergast successor) adapter.

Primary source for:
- Season calendar & round numbers
- Official FIA Qualifying, Sprint, and Race classifications
- Official Driver & Constructor Championship standings
- Completed season race podiums
"""

from __future__ import annotations

from typing import Any

from ..config import normalize_circuit_id, resolve_team_color
from ..http_client import F1HttpClient
from ..models import (
    CircuitInfo,
    ConstructorStandingRow,
    DriverMeta,
    DriverStandingRow,
    RaceWeekend,
    SessionResultRow,
    StandingsBundle,
)
from . import build_session_info

BASE_URL = "https://api.jolpi.ca/ergast/f1"
SOURCE = "jolpica"
PACE_SEC = 0.35


def _combine_dt(date_str: str | None, time_str: str | None) -> str | None:
    if not date_str:
        return None
    if not time_str:
        return f"{date_str}T12:00:00Z"
    clean = time_str if time_str.endswith("Z") else f"{time_str}Z"
    return f"{date_str}T{clean}"


def _to_float(val: Any) -> float | None:
    try:
        return float(val) if val not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _to_int(val: Any) -> int | None:
    try:
        return int(val) if val not in (None, "") else None
    except (TypeError, ValueError):
        return None


def fetch_season_schedule(http: F1HttpClient, season: int | str = "current") -> tuple[int, list[RaceWeekend]] | None:
    data = http.get_json(
        SOURCE,
        f"{BASE_URL}/{season}.json",
        params={"limit": 100},
        min_interval_sec=PACE_SEC,
    )
    if not data:
        return None

    races_raw = data.get("MRData", {}).get("RaceTable", {}).get("Races", [])
    if not races_raw:
        return None

    detected_season = int(races_raw[0].get("season", 0) or 0)
    weekends: list[RaceWeekend] = []

    for r in races_raw:
        circ_raw = r.get("Circuit", {})
        loc = circ_raw.get("Location", {})
        circuit = CircuitInfo(
            id=normalize_circuit_id(
                circ_raw.get("circuitId"),
                loc.get("locality"),
                loc.get("country"),
            ),
            name=str(circ_raw.get("circuitName", "")),
            locality=str(loc.get("locality", "")),
            country=str(loc.get("country", "")),
            lat=_to_float(loc.get("lat")),
            lng=_to_float(loc.get("long")),
        )

        sessions = []
        session_map = [
            ("FP1", r.get("FirstPractice")),
            ("FP2", r.get("SecondPractice")),
            ("FP3", r.get("ThirdPractice")),
            ("SQ", r.get("SprintQualifying") or r.get("SprintShootout")),
            ("SPRINT", r.get("Sprint")),
            ("QUALI", r.get("Qualifying")),
        ]
        for key, s_obj in session_map:
            if isinstance(s_obj, dict) and s_obj.get("date"):
                si = build_session_info(key, _combine_dt(s_obj.get("date"), s_obj.get("time")))
                if si:
                    sessions.append(si)

        race_si = build_session_info("RACE", _combine_dt(r.get("date"), r.get("time")))
        if race_si:
            sessions.append(race_si)

        sessions.sort(key=lambda s: s.start_time_utc)

        date_start = (
            sessions[0].start_time_utc[:10]
            if sessions
            else str(r.get("date", ""))
        )
        date_end = str(r.get("date", date_start))
        is_sprint = any(s.key in ("SQ", "SPRINT") for s in sessions)

        weekends.append(
            RaceWeekend(
                season=int(r.get("season", detected_season)),
                round=int(r.get("round", 0)),
                race_name=str(r.get("raceName", "")),
                official_name=str(r.get("raceName", "")),
                circuit=circuit,
                is_sprint_weekend=is_sprint,
                date_start=date_start,
                date_end=date_end,
                sessions=sessions,
            )
        )

    weekends.sort(key=lambda w: w.round)
    return detected_season, weekends


def fetch_session_results(
    http: F1HttpClient,
    season: int,
    round_num: int,
    session_key: str,
) -> list[SessionResultRow] | None:
    """Fetch official Jolpica classification for QUALI, SPRINT, or RACE."""
    endpoint_map = {
        "QUALI": ("qualifying", "QualifyingResults"),
        "SPRINT": ("sprint", "SprintResults"),
        "RACE": ("results", "Results"),
    }
    if session_key not in endpoint_map:
        return None

    path, list_field = endpoint_map[session_key]
    data = http.get_json(
        SOURCE,
        f"{BASE_URL}/{season}/{round_num}/{path}.json",
        params={"limit": 100},
        min_interval_sec=PACE_SEC,
        allow_404=True,
    )
    if not data:
        return None

    races = data.get("MRData", {}).get("RaceTable", {}).get("Races", [])
    if not races:
        return None
    raw_rows = races[0].get(list_field, [])
    if not raw_rows:
        return None

    results: list[SessionResultRow] = []
    for item in raw_rows:
        drv = item.get("Driver", {})
        cons = item.get("Constructor", {})
        team_id = str(cons.get("constructorId", ""))
        team_name = str(cons.get("name", ""))
        code = str(drv.get("code") or drv.get("familyName", "???")[:3]).upper()
        pos = _to_int(item.get("position")) or (len(results) + 1)

        time_val: str | None = None
        gap_val: str | None = None
        q1 = item.get("Q1")
        q2 = item.get("Q2")
        q3 = item.get("Q3")

        if session_key == "QUALI":
            time_val = q3 or q2 or q1
        else:
            t_obj = item.get("Time")
            if isinstance(t_obj, dict):
                t_str = t_obj.get("time")
                if pos == 1:
                    time_val = t_str
                else:
                    gap_val = t_str

        results.append(
            SessionResultRow(
                position=pos,
                driver_code=code,
                driver_number=_to_int(item.get("number") or drv.get("permanentNumber")),
                given_name=str(drv.get("givenName", "")),
                family_name=str(drv.get("familyName", "")),
                team_id=team_id,
                team_name=team_name,
                team_color_hex=resolve_team_color(team_id, team_name),
                time=time_val,
                gap=gap_val,
                points=float(item.get("points", 0) or 0),
                status=str(item.get("status", "Finished")),
                laps=_to_int(item.get("laps")),
                q1=q1,
                q2=q2,
                q3=q3,
            )
        )

    results.sort(key=lambda r: r.position)
    return results


def fetch_standings(http: F1HttpClient, season: int | str = "current") -> StandingsBundle | None:
    drv_data = http.get_json(
        SOURCE,
        f"{BASE_URL}/{season}/driverstandings.json",
        params={"limit": 100},
        min_interval_sec=PACE_SEC,
        allow_404=True,
    )
    cons_data = http.get_json(
        SOURCE,
        f"{BASE_URL}/{season}/constructorstandings.json",
        params={"limit": 100},
        min_interval_sec=PACE_SEC,
        allow_404=True,
    )

    drv_lists = (drv_data or {}).get("MRData", {}).get("StandingsTable", {}).get("StandingsLists", [])
    cons_lists = (cons_data or {}).get("MRData", {}).get("StandingsTable", {}).get("StandingsLists", [])

    if not drv_lists and not cons_lists:
        return None

    ref = drv_lists[0] if drv_lists else cons_lists[0]
    detected_season = int(ref.get("season", 0) or 0)
    as_of_round = int(ref.get("round", 0) or 0)

    drivers: list[DriverStandingRow] = []
    if drv_lists:
        for item in drv_lists[0].get("DriverStandings", []):
            drv = item.get("Driver", {})
            constructors = item.get("Constructors", [])
            cons = constructors[-1] if constructors else {}
            team_id = str(cons.get("constructorId", ""))
            team_name = str(cons.get("name", ""))
            code = str(drv.get("code") or drv.get("familyName", "???")[:3]).upper()
            drivers.append(
                DriverStandingRow(
                    position=_to_int(item.get("position")) or (len(drivers) + 1),
                    points=float(item.get("points", 0) or 0),
                    wins=_to_int(item.get("wins")) or 0,
                    driver_id=str(drv.get("driverId", "")),
                    code=code,
                    number=_to_int(drv.get("permanentNumber")),
                    given_name=str(drv.get("givenName", "")),
                    family_name=str(drv.get("familyName", "")),
                    nationality=str(drv.get("nationality", "")),
                    team_id=team_id,
                    team_name=team_name,
                    team_color_hex=resolve_team_color(team_id, team_name),
                )
            )

    constructors_out: list[ConstructorStandingRow] = []
    if cons_lists:
        for item in cons_lists[0].get("ConstructorStandings", []):
            cons = item.get("Constructor", {})
            team_id = str(cons.get("constructorId", ""))
            team_name = str(cons.get("name", ""))
            constructors_out.append(
                ConstructorStandingRow(
                    position=_to_int(item.get("position")) or (len(constructors_out) + 1),
                    points=float(item.get("points", 0) or 0),
                    wins=_to_int(item.get("wins")) or 0,
                    team_id=team_id,
                    name=team_name,
                    nationality=str(cons.get("nationality", "")),
                    team_color_hex=resolve_team_color(team_id, team_name),
                )
            )

    return StandingsBundle(
        season=detected_season,
        as_of_round=as_of_round,
        source=SOURCE,
        drivers=drivers,
        constructors=constructors_out,
    )


def fetch_season_podiums(http: F1HttpClient, season: int) -> dict[int, list[dict[str, Any]]]:
    """Fetch P1, P2, P3 for every completed round of `season` in only 3 lightweight requests."""
    podiums: dict[int, list[dict[str, Any]]] = {}
    for pos in (1, 2, 3):
        data = http.get_json(
            SOURCE,
            f"{BASE_URL}/{season}/results/{pos}.json",
            params={"limit": 100},
            min_interval_sec=PACE_SEC,
            allow_404=True,
        )
        if not data:
            continue
        races = data.get("MRData", {}).get("RaceTable", {}).get("Races", [])
        for r in races:
            rnd = _to_int(r.get("round"))
            res_list = r.get("Results", [])
            if not rnd or not res_list:
                continue
            item = res_list[0]
            drv = item.get("Driver", {})
            cons = item.get("Constructor", {})
            team_id = str(cons.get("constructorId", ""))
            team_name = str(cons.get("name", ""))
            code = str(drv.get("code") or drv.get("familyName", "???")[:3]).upper()
            podiums.setdefault(rnd, []).append(
                {
                    "position": pos,
                    "driverCode": code,
                    "givenName": str(drv.get("givenName", "")),
                    "familyName": str(drv.get("familyName", "")),
                    "teamId": team_id,
                    "teamName": team_name,
                    "teamColorHex": resolve_team_color(team_id, team_name),
                }
            )

    for rnd in podiums:
        podiums[rnd].sort(key=lambda x: x["position"])
    return podiums


def fetch_season_poles(http: F1HttpClient, season: int) -> dict[str, int]:
    """Count Qualifying P1 (pole positions) per driver code for `season` in 1 tiny request."""
    data = http.get_json(
        SOURCE,
        f"{BASE_URL}/{season}/qualifying/1.json",
        params={"limit": 100},
        min_interval_sec=PACE_SEC,
        allow_404=True,
    )
    if not data:
        return {}
    counts: dict[str, int] = {}
    races = data.get("MRData", {}).get("RaceTable", {}).get("Races", [])
    for r in races:
        q_list = r.get("QualifyingResults", [])
        if not q_list:
            continue
        drv = q_list[0].get("Driver", {})
        code = str(drv.get("code") or drv.get("familyName", "???")[:3]).upper()
        if code:
            counts[code] = counts.get(code, 0) + 1
    return counts


def fetch_driver_metadata(http: F1HttpClient, season: int) -> list[DriverMeta]:
    data = http.get_json(
        SOURCE,
        f"{BASE_URL}/{season}/drivers.json",
        params={"limit": 100},
        min_interval_sec=PACE_SEC,
        allow_404=True,
    )
    if not data:
        return []
    drivers_raw = data.get("MRData", {}).get("DriverTable", {}).get("Drivers", [])
    out: list[DriverMeta] = []
    for drv in drivers_raw:
        code = str(drv.get("code") or drv.get("familyName", "???")[:3]).upper()
        out.append(
            DriverMeta(
                code=code,
                number=_to_int(drv.get("permanentNumber")),
                driver_id=str(drv.get("driverId", "")),
                given_name=str(drv.get("givenName", "")),
                family_name=str(drv.get("familyName", "")),
                nationality=str(drv.get("nationality", "")),
            )
        )
    return out
