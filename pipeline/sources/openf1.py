"""OpenF1 adapter (https://api.openf1.org/v1/).

Primary fast source for:
- Practice (FP1/FP2/FP3) & Sprint Qualifying (SQ) official classifications via `/v1/session_result`
- Fast provisional Qualifying / Sprint / Race classifications (~5-20 min post-session)
- Driver metadata (`headshot_url`, `team_colour`, `name_acronym`, `driver_number`)
- Fallback championship standings via `/v1/championship_drivers` & `/v1/championship_teams` (beta)

Note: Free tier blocks requests while a session is live; all methods fail safely to None.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from ..config import parse_utc, resolve_team_color
from ..http_client import F1HttpClient
from ..models import (
    ConstructorStandingRow,
    DriverMeta,
    DriverStandingRow,
    RaceWeekend,
    SessionResultRow,
    StandingsBundle,
)
from . import format_gap, format_seconds_lap_or_race, match_session_key_from_name

BASE_URL = "https://api.openf1.org/v1"
SOURCE = "openf1"
PACE_SEC = 0.45  # Free tier: 3 req/s, 30 req/min


def _to_int(val: Any) -> int | None:
    try:
        return int(val) if val not in (None, "") else None
    except (TypeError, ValueError):
        return None


def fetch_driver_metadata(http: F1HttpClient, session_key: str | int = "latest") -> list[DriverMeta]:
    data = http.get_json(
        SOURCE,
        f"{BASE_URL}/drivers",
        params={"session_key": session_key},
        min_interval_sec=PACE_SEC,
        allow_404=True,
    )
    if not isinstance(data, list) or not data:
        return []

    seen: dict[str, DriverMeta] = {}
    for item in data:
        if not isinstance(item, dict):
            continue
        code = str(item.get("name_acronym") or "").strip().upper()
        num = _to_int(item.get("driver_number"))
        if not code:
            continue
        team_name = str(item.get("team_name") or "").strip()
        team_id = team_name.lower().replace(" ", "_") if team_name else ""
        seen[code] = DriverMeta(
            code=code,
            number=num,
            given_name=str(item.get("first_name") or "").strip(),
            family_name=str(item.get("last_name") or "").strip(),
            nationality=str(item.get("country_code") or "").strip(),
            team_id=team_id,
            team_name=team_name,
            team_color_hex=resolve_team_color(team_id, team_name, item.get("team_colour")),
            headshot_url=item.get("headshot_url") or None,
        )
    return list(seen.values())


def find_meeting_sessions(http: F1HttpClient, race: RaceWeekend) -> dict[str, int]:
    """Resolve OpenF1 `session_key` per canonical session key (FP1, SQ, QUALI, RACE...) for `race`.

    Matches meetings by date proximity (±4 days) to avoid ambiguity when a country hosts
    multiple Grands Prix (e.g., USA: Miami / Austin / Vegas; Italy: Imola / Monza).
    """
    meetings = http.get_json(
        SOURCE,
        f"{BASE_URL}/meetings",
        params={"year": race.season},
        min_interval_sec=PACE_SEC,
        allow_404=True,
    )
    if not isinstance(meetings, list) or not meetings:
        return {}

    target_start = parse_utc(f"{race.date_start}T00:00:00Z")
    target_end = parse_utc(f"{race.date_end}T23:59:59Z")

    best_meeting_key: int | None = None
    best_distance_days = 999.0

    for m in meetings:
        if not isinstance(m, dict):
            continue
        m_key = _to_int(m.get("meeting_key"))
        if m_key is None:
            continue
        m_start = parse_utc(m.get("date_start"))
        if m_start and target_start:
            dist = abs((m_start - target_start).total_seconds()) / 86400.0
            if dist <= 4.0 and dist < best_distance_days:
                best_distance_days = dist
                best_meeting_key = m_key
        elif target_end and m.get("country_name"):
            if m["country_name"].strip().lower() == race.circuit.country.strip().lower():
                best_meeting_key = m_key

    if best_meeting_key is None:
        return {}

    sessions_raw = http.get_json(
        SOURCE,
        f"{BASE_URL}/sessions",
        params={"meeting_key": best_meeting_key},
        min_interval_sec=PACE_SEC,
        allow_404=True,
    )
    if not isinstance(sessions_raw, list):
        return {}

    mapping: dict[str, int] = {}
    for s in sessions_raw:
        if not isinstance(s, dict):
            continue
        s_key = _to_int(s.get("session_key"))
        canonical = match_session_key_from_name(s.get("session_name"))
        if s_key is not None and canonical:
            mapping[canonical] = s_key
    return mapping


def _extract_time_and_q_splits(duration: Any, session_key: str) -> tuple[str | None, str | None, str | None, str | None]:
    if isinstance(duration, list):
        q1 = format_seconds_lap_or_race(duration[0]) if len(duration) > 0 else None
        q2 = format_seconds_lap_or_race(duration[1]) if len(duration) > 1 else None
        q3 = format_seconds_lap_or_race(duration[2]) if len(duration) > 2 else None
        best = q3 or q2 or q1
        return best, q1, q2, q3
    return format_seconds_lap_or_race(duration), None, None, None


def fetch_session_result(
    http: F1HttpClient,
    openf1_session_key: int,
    canonical_session_key: str,
) -> list[SessionResultRow] | None:
    """Fetch official classification from OpenF1 `/v1/session_result`."""
    data = http.get_json(
        SOURCE,
        f"{BASE_URL}/session_result",
        params={"session_key": openf1_session_key},
        min_interval_sec=PACE_SEC,
        allow_404=True,
    )
    if not isinstance(data, list) or not data:
        return None

    rows: list[SessionResultRow] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        pos = _to_int(item.get("position"))
        drv_num = _to_int(item.get("driver_number"))
        if drv_num is None:
            continue

        dnf = bool(item.get("dnf"))
        dns = bool(item.get("dns"))
        dsq = bool(item.get("dsq"))
        if dsq:
            status = "DSQ"
        elif dns:
            status = "DNS"
        elif dnf:
            status = "DNF"
        else:
            status = "Finished"

        time_str, q1, q2, q3 = _extract_time_and_q_splits(item.get("duration"), canonical_session_key)
        gap_str = None if pos == 1 else format_gap(item.get("gap_to_leader"))

        rows.append(
            SessionResultRow(
                position=pos if pos is not None else 99,
                driver_code="???",
                driver_number=drv_num,
                time=time_str,
                gap=gap_str,
                points=float(item.get("points", 0) or 0),
                status=status,
                laps=_to_int(item.get("number_of_laps")),
                q1=q1,
                q2=q2,
                q3=q3,
            )
        )

    if not rows:
        return None

    rows.sort(key=lambda r: (r.position, r.driver_number or 999))
    # Re-assign sequential positions if any unclassified rows got 99
    for idx, r in enumerate(rows, start=1):
        if r.position == 99:
            r.position = idx
    return rows


def fetch_standings_beta(
    http: F1HttpClient,
    season: int,
    as_of_round: int,
    by_number: dict[int, DriverMeta],
) -> StandingsBundle | None:
    """Fallback standings from OpenF1 beta championship endpoints."""
    drv_raw = http.get_json(
        SOURCE,
        f"{BASE_URL}/championship_drivers",
        params={"session_key": "latest"},
        min_interval_sec=PACE_SEC,
        allow_404=True,
    )
    team_raw = http.get_json(
        SOURCE,
        f"{BASE_URL}/championship_teams",
        params={"session_key": "latest"},
        min_interval_sec=PACE_SEC,
        allow_404=True,
    )

    if not isinstance(drv_raw, list) or not drv_raw:
        return None

    drivers: list[DriverStandingRow] = []
    for item in drv_raw:
        if not isinstance(item, dict):
            continue
        num = _to_int(item.get("driver_number"))
        meta = by_number.get(num) if num is not None else None
        pos = _to_int(item.get("position_current")) or (len(drivers) + 1)
        pts = float(item.get("points_current", 0) or 0)
        drivers.append(
            DriverStandingRow(
                position=pos,
                points=pts,
                wins=0,
                driver_id=(meta.driver_id if meta else str(num or "")),
                code=(meta.code if meta else "???"),
                number=num,
                given_name=(meta.given_name if meta else ""),
                family_name=(meta.family_name if meta else ""),
                nationality=(meta.nationality if meta else ""),
                team_id=(meta.team_id if meta else ""),
                team_name=(meta.team_name if meta else ""),
                team_color_hex=(meta.team_color_hex if meta else "#888888"),
                headshot_url=(meta.headshot_url if meta else None),
            )
        )
    drivers.sort(key=lambda d: d.position)

    constructors: list[ConstructorStandingRow] = []
    if isinstance(team_raw, list):
        for item in team_raw:
            if not isinstance(item, dict):
                continue
            name = str(item.get("team_name") or "").strip()
            if not name:
                continue
            tid = name.lower().replace(" ", "_")
            pos = _to_int(item.get("position_current")) or (len(constructors) + 1)
            pts = float(item.get("points_current", 0) or 0)
            constructors.append(
                ConstructorStandingRow(
                    position=pos,
                    points=pts,
                    wins=0,
                    team_id=tid,
                    name=name,
                    nationality="",
                    team_color_hex=resolve_team_color(tid, name),
                )
            )
        constructors.sort(key=lambda c: c.position)

    return StandingsBundle(
        season=season,
        as_of_round=as_of_round,
        source=SOURCE,
        drivers=drivers,
        constructors=constructors,
    )
