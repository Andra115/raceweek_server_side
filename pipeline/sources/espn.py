"""ESPN unofficial F1 API adapter.

Used as a fast, high-uptime fallback for:
- Post-session classification via `site.api.espn.com/apis/site/v2/sports/racing/f1/scoreboard`
- Fast post-race Championship standings via `site.web.api.espn.com/apis/v2/sports/racing/f1/standings`
  (often updates minutes after the Grand Prix, hours ahead of Jolpica).
"""

from __future__ import annotations

from typing import Any

from ..config import parse_utc, resolve_team_color
from ..http_client import F1HttpClient
from ..models import (
    ConstructorStandingRow,
    DriverStandingRow,
    RaceWeekend,
    SessionResultRow,
    StandingsBundle,
)
from . import match_session_key_from_name

SCOREBOARD_URL = "https://site.api.espn.com/apis/site/v2/sports/racing/f1/scoreboard"
STANDINGS_URL = "https://site.web.api.espn.com/apis/v2/sports/racing/f1/standings"
SOURCE = "espn"
PACE_SEC = 0.25


def _to_int(val: Any) -> int | None:
    try:
        return int(float(val)) if val not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _to_float(val: Any) -> float:
    try:
        return float(val) if val not in (None, "") else 0.0
    except (TypeError, ValueError):
        return 0.0


def fetch_weekend_session_results(
    http: F1HttpClient,
    race: RaceWeekend,
) -> dict[str, list[SessionResultRow]]:
    """Fetch any completed session classifications for `race` from ESPN's F1 scoreboard."""
    date_param = race.date_end.replace("-", "")
    data = http.get_json(
        SOURCE,
        SCOREBOARD_URL,
        params={"dates": date_param},
        min_interval_sec=PACE_SEC,
        allow_404=True,
    )
    if not isinstance(data, dict):
        return {}

    events = data.get("events") or []
    target_end = parse_utc(f"{race.date_end}T12:00:00Z")
    matched_event: dict[str, Any] | None = None

    for ev in events:
        if not isinstance(ev, dict):
            continue
        ev_date = parse_utc(ev.get("date") or ev.get("endDate"))
        if ev_date and target_end:
            if abs((ev_date - target_end).total_seconds()) <= 5 * 86400:
                matched_event = ev
                break
        if race.circuit.country.lower() in str(ev.get("name", "")).lower():
            matched_event = ev
            break

    if not matched_event:
        return {}

    out: dict[str, list[SessionResultRow]] = {}
    for comp in matched_event.get("competitions") or []:
        if not isinstance(comp, dict):
            continue
        comp_type = comp.get("type") or {}
        type_text = str(comp_type.get("text") or comp_type.get("abbreviation") or "")
        key = match_session_key_from_name(type_text)
        if not key:
            continue

        status_type = (comp.get("status") or {}).get("type") or {}
        if not status_type.get("completed"):
            continue

        competitors = comp.get("competitors") or []
        rows: list[SessionResultRow] = []
        for idx, c in enumerate(competitors, start=1):
            if not isinstance(c, dict):
                continue
            athlete = c.get("athlete") or {}
            # ESPN gives shortName or displayName; try abbreviation / last 3 letters
            full_name = str(athlete.get("displayName") or "")
            parts = full_name.split()
            given = parts[0] if len(parts) > 1 else ""
            family = parts[-1] if parts else ""
            code = str(athlete.get("abbreviation") or family[:3] or "???").upper()
            pos = _to_int(c.get("order")) or idx
            veh = c.get("vehicle") or {}
            team_name = str(veh.get("manufacturer") or "")
            team_id = team_name.lower().replace(" ", "_") if team_name else ""
            headshot = None
            flag_or_hs = athlete.get("headshot")
            if isinstance(flag_or_hs, dict):
                headshot = flag_or_hs.get("href")
            elif isinstance(flag_or_hs, str):
                headshot = flag_or_hs

            rows.append(
                SessionResultRow(
                    position=pos,
                    driver_code=code,
                    driver_number=_to_int(veh.get("number")),
                    given_name=given,
                    family_name=family,
                    team_id=team_id,
                    team_name=team_name,
                    team_color_hex=resolve_team_color(team_id, team_name),
                    headshot_url=headshot,
                )
            )
        if rows:
            rows.sort(key=lambda r: r.position)
            out[key] = rows

    return out


def fetch_standings(
    http: F1HttpClient,
    season: int,
    expected_round: int = 0,
) -> StandingsBundle | None:
    data = http.get_json(
        SOURCE,
        STANDINGS_URL,
        params={"season": season},
        min_interval_sec=PACE_SEC,
        allow_404=True,
    )
    if not isinstance(data, dict):
        return None

    children = data.get("children") or []
    if not isinstance(children, list) or not children:
        return None

    drivers: list[DriverStandingRow] = []
    constructors: list[ConstructorStandingRow] = []

    for child in children:
        if not isinstance(child, dict):
            continue
        name = str(child.get("name") or child.get("abbreviation") or "").lower()
        entries = (child.get("standings") or {}).get("entries") or []

        if "driver" in name:
            for idx, entry in enumerate(entries, start=1):
                athlete = entry.get("athlete") or {}
                stats = {str(s.get("name") or "").lower(): s for s in (entry.get("stats") or []) if isinstance(s, dict)}
                pts = _to_float((stats.get("championshippts") or stats.get("points") or {}).get("value"))
                wins = _to_int((stats.get("wins") or {}).get("value")) or 0
                rank = _to_int((stats.get("rank") or {}).get("value")) or idx

                full_name = str(athlete.get("displayName") or "")
                parts = full_name.split()
                given = parts[0] if len(parts) > 1 else ""
                family = parts[-1] if parts else ""
                code = str(athlete.get("abbreviation") or family[:3] or "???").upper()
                headshot = None
                hs = athlete.get("headshot")
                if isinstance(hs, dict):
                    headshot = hs.get("href")

                drivers.append(
                    DriverStandingRow(
                        position=rank,
                        points=pts,
                        wins=wins,
                        driver_id=str(athlete.get("id") or family.lower()),
                        code=code,
                        number=_to_int(athlete.get("jersey")),
                        given_name=given,
                        family_name=family,
                        nationality="",
                        team_id="",
                        team_name="",
                        team_color_hex="#888888",
                        headshot_url=headshot,
                    )
                )
        elif "constructor" in name or "team" in name:
            for idx, entry in enumerate(entries, start=1):
                team = entry.get("team") or {}
                stats = {str(s.get("name") or "").lower(): s for s in (entry.get("stats") or []) if isinstance(s, dict)}
                pts = _to_float((stats.get("points") or stats.get("championshippts") or {}).get("value"))
                wins = _to_int((stats.get("wins") or {}).get("value")) or 0
                rank = _to_int((stats.get("rank") or {}).get("value")) or idx
                t_name = str(team.get("displayName") or team.get("name") or "")
                t_id = t_name.lower().replace(" ", "_")
                constructors.append(
                    ConstructorStandingRow(
                        position=rank,
                        points=pts,
                        wins=wins,
                        team_id=t_id,
                        name=t_name,
                        nationality="",
                        team_color_hex=resolve_team_color(t_id, t_name, team.get("color")),
                    )
                )

    if not drivers and not constructors:
        return None

    drivers.sort(key=lambda d: d.position)
    constructors.sort(key=lambda c: c.position)
    return StandingsBundle(
        season=season,
        as_of_round=expected_round,
        source=SOURCE,
        drivers=drivers,
        constructors=constructors,
    )
