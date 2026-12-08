"""Official Formula 1 Live Timing static archive adapter.

Source: https://livetiming.formula1.com/static/
- Free, no authentication required for post-session static archives (~20-30 min after session ends)
- Covers ALL session types: FP1, FP2, FP3, SQ, SPRINT, QUALI, RACE
- Provides official DriverList (codes, numbers, team colors, headshots) + TimingData / TopThree
- Also serves as a reliable fallback season schedule via `/static/{year}/Index.json`

Important: Files often start with a UTF-8 BOM, so every fetch passes `strip_bom=True`.
"""

from __future__ import annotations

from typing import Any

from ..config import normalize_circuit_id, parse_utc, resolve_team_color
from ..http_client import F1HttpClient
from ..models import CircuitInfo, DriverMeta, RaceWeekend, SessionResultRow
from . import build_session_info, match_session_key_from_name

BASE_URL = "https://livetiming.formula1.com/static"
SOURCE = "f1_livetiming"
PACE_SEC = 0.25


def _to_int(val: Any) -> int | None:
    try:
        return int(str(val).strip()) if val not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _session_url(path: str, filename: str) -> str:
    clean = path.strip("/")
    return f"{BASE_URL}/{clean}/{filename}"


def fetch_year_index(http: F1HttpClient, year: int) -> dict[str, Any] | None:
    return http.get_json(
        SOURCE,
        f"{BASE_URL}/{year}/Index.json",
        min_interval_sec=PACE_SEC,
        strip_bom=True,
        allow_404=True,
    )


def fetch_season_schedule(http: F1HttpClient, year: int) -> tuple[int, list[RaceWeekend]] | None:
    """Fallback season calendar parsed from F1's official static Index.json."""
    index = fetch_year_index(http, year)
    if not isinstance(index, dict):
        return None

    meetings = index.get("Meetings", [])
    if not isinstance(meetings, list) or not meetings:
        return None

    weekends: list[RaceWeekend] = []
    round_counter = 0

    for m in meetings:
        if not isinstance(m, dict):
            continue
        name = str(m.get("Name") or "")
        # Skip pre-season testing meetings
        if "testing" in name.lower():
            continue
        round_counter += 1

        country_obj = m.get("Country") or {}
        circuit_obj = m.get("Circuit") or {}
        country = str(country_obj.get("Name") or "")
        locality = str(m.get("Location") or circuit_obj.get("ShortName") or "")
        circuit = CircuitInfo(
            id=normalize_circuit_id(circuit_obj.get("ShortName"), locality, country),
            name=str(circuit_obj.get("ShortName") or locality or name),
            locality=locality,
            country=country,
        )

        sessions = []
        for s in m.get("Sessions", []):
            if not isinstance(s, dict):
                continue
            key = match_session_key_from_name(s.get("Name"))
            if not key:
                continue
            # LiveTiming gives local StartDate + GmtOffset (e.g. "+02:00" or "-05:00")
            start_local = str(s.get("StartDate") or "")
            gmt_offset = str(s.get("GmtOffset") or "00:00:00")
            iso = _combine_local_and_offset(start_local, gmt_offset)
            si = build_session_info(key, iso)
            if si:
                sessions.append(si)

        if not sessions:
            continue
        sessions.sort(key=lambda x: x.start_time_utc)

        weekends.append(
            RaceWeekend(
                season=year,
                round=int(m.get("Number") or round_counter),
                race_name=name,
                official_name=str(m.get("OfficialName") or name),
                circuit=circuit,
                is_sprint_weekend=any(s.key in ("SQ", "SPRINT") for s in sessions),
                date_start=sessions[0].start_time_utc[:10],
                date_end=sessions[-1].start_time_utc[:10],
                sessions=sessions,
            )
        )

    weekends.sort(key=lambda w: w.round)
    return (year, weekends) if weekends else None


def _combine_local_and_offset(start_local: str, gmt_offset: str) -> str | None:
    if not start_local:
        return None
    if start_local.endswith("Z") or "+" in start_local[10:] or "-" in start_local[10:]:
        return start_local
    # gmt_offset is typically "02:00:00" or "-05:00:00" or "+02:00"
    off = gmt_offset.strip()
    sign = "+"
    if off.startswith("-"):
        sign = "-"
        off = off[1:]
    elif off.startswith("+"):
        off = off[1:]
    parts = off.split(":")
    hh = parts[0].zfill(2) if len(parts) > 0 and parts[0].isdigit() else "00"
    mm = parts[1].zfill(2) if len(parts) > 1 and parts[1].isdigit() else "00"
    return f"{start_local}{sign}{hh}:{mm}"


def find_session_paths(http: F1HttpClient, race: RaceWeekend) -> dict[str, str]:
    """Return mapping of canonical session key -> static archive Path for `race`."""
    index = fetch_year_index(http, race.season)
    if not isinstance(index, dict):
        return {}

    meetings = index.get("Meetings", [])
    target_start = parse_utc(f"{race.date_start}T00:00:00Z")

    best_meeting: dict[str, Any] | None = None
    best_dist = 999.0

    for m in meetings:
        if not isinstance(m, dict):
            continue
        if "testing" in str(m.get("Name", "")).lower():
            continue
        sessions = m.get("Sessions") or []
        if not sessions:
            continue
        first_date = str(sessions[0].get("StartDate") or "")[:10]
        m_dt = parse_utc(f"{first_date}T00:00:00Z") if first_date else None
        if m_dt and target_start:
            dist = abs((m_dt - target_start).total_seconds()) / 86400.0
            if dist <= 4.0 and dist < best_dist:
                best_dist = dist
                best_meeting = m

    if not best_meeting:
        return {}

    paths: dict[str, str] = {}
    for s in best_meeting.get("Sessions", []):
        if not isinstance(s, dict):
            continue
        key = match_session_key_from_name(s.get("Name"))
        path = s.get("Path")
        if key and path:
            paths[key] = str(path)
    return paths


def fetch_driver_list(http: F1HttpClient, session_path: str | None = None) -> list[DriverMeta]:
    """Fetch official DriverList.json from a specific session or from latest SessionInfo.json."""
    if not session_path:
        info = http.get_json(
            SOURCE,
            f"{BASE_URL}/SessionInfo.json",
            min_interval_sec=PACE_SEC,
            strip_bom=True,
            allow_404=True,
        )
        if isinstance(info, dict) and info.get("Path"):
            session_path = str(info["Path"])
    if not session_path:
        return []

    raw = http.get_json(
        SOURCE,
        _session_url(session_path, "DriverList.json"),
        min_interval_sec=PACE_SEC,
        strip_bom=True,
        allow_404=True,
    )
    if not isinstance(raw, dict):
        return []

    out: list[DriverMeta] = []
    for num_key, info in raw.items():
        if not isinstance(info, dict) or not info.get("Tla"):
            continue
        code = str(info["Tla"]).strip().upper()
        team_name = str(info.get("TeamName") or "").strip()
        team_id = team_name.lower().replace(" ", "_") if team_name else ""
        out.append(
            DriverMeta(
                code=code,
                number=_to_int(info.get("RacingNumber") or num_key),
                given_name=str(info.get("FirstName") or "").strip(),
                family_name=str(info.get("LastName") or "").strip(),
                nationality=str(info.get("CountryCode") or "").strip(),
                team_id=team_id,
                team_name=team_name,
                team_color_hex=resolve_team_color(team_id, team_name, info.get("TeamColour")),
                headshot_url=info.get("HeadshotUrl") or None,
            )
        )
    return out


def fetch_session_results(
    http: F1HttpClient,
    session_path: str,
    canonical_session_key: str,
) -> list[SessionResultRow] | None:
    """Parse final classification from TimingData.json (+ DriverList.json), falling back to TopThree.json."""
    driver_list = fetch_driver_list(http, session_path)
    by_num = {d.number: d for d in driver_list if d.number is not None}

    timing = http.get_json(
        SOURCE,
        _session_url(session_path, "TimingData.json"),
        min_interval_sec=PACE_SEC,
        strip_bom=True,
        allow_404=True,
    )
    if isinstance(timing, dict) and isinstance(timing.get("Lines"), dict) and timing["Lines"]:
        rows = _parse_timing_data(timing["Lines"], by_num, canonical_session_key)
        if rows:
            return rows

    # Lightweight fallback: TopThree.json
    top3 = http.get_json(
        SOURCE,
        _session_url(session_path, "TopThree.json"),
        min_interval_sec=PACE_SEC,
        strip_bom=True,
        allow_404=True,
    )
    if isinstance(top3, dict) and isinstance(top3.get("Lines"), list) and top3["Lines"]:
        rows = []
        for item in top3["Lines"]:
            if not isinstance(item, dict):
                continue
            pos = _to_int(item.get("Position"))
            code = str(item.get("Tla") or "").strip().upper()
            if not pos or not code:
                continue
            num = _to_int(item.get("RacingNumber"))
            meta = by_num.get(num) if num is not None else None
            team_name = str(item.get("Team") or (meta.team_name if meta else ""))
            team_id = team_name.lower().replace(" ", "_") if team_name else ""
            rows.append(
                SessionResultRow(
                    position=pos,
                    driver_code=code,
                    driver_number=num,
                    given_name=meta.given_name if meta else "",
                    family_name=str(item.get("LastName") or (meta.family_name if meta else "")),
                    team_id=team_id,
                    team_name=team_name,
                    team_color_hex=resolve_team_color(team_id, team_name, item.get("TeamColour")),
                    headshot_url=meta.headshot_url if meta else None,
                    time=item.get("LapTime") or None,
                    gap=None if pos == 1 else (item.get("DiffToLeader") or None),
                )
            )
        if rows:
            rows.sort(key=lambda r: r.position)
            return rows

    return None


def _parse_timing_data(
    lines: dict[str, Any],
    by_num: dict[int, DriverMeta],
    canonical_session_key: str,
) -> list[SessionResultRow]:
    rows: list[SessionResultRow] = []

    for num_str, entry in lines.items():
        if not isinstance(entry, dict):
            continue
        pos = _to_int(entry.get("Position") or entry.get("Line"))
        num = _to_int(entry.get("RacingNumber") or num_str)
        if pos is None or num is None:
            continue

        meta = by_num.get(num)
        best_lap = entry.get("BestLapTime")
        best_lap_val = best_lap.get("Value") if isinstance(best_lap, dict) else None

        # Qualifying / SQ best lap per segment (BestLapTimes list of 3 dicts)
        q1 = q2 = q3 = None
        blts = entry.get("BestLapTimes")
        if isinstance(blts, list):
            if len(blts) > 0 and isinstance(blts[0], dict):
                q1 = blts[0].get("Value") or None
            if len(blts) > 1 and isinstance(blts[1], dict):
                q2 = blts[1].get("Value") or None
            if len(blts) > 2 and isinstance(blts[2], dict):
                q3 = blts[2].get("Value") or None

        gap_val: str | None = None
        if pos > 1:
            raw_gap = entry.get("GapToLeader")
            if isinstance(raw_gap, dict):
                raw_gap = raw_gap.get("Value")
            if not raw_gap:
                stats = entry.get("Stats")
                if isinstance(stats, list):
                    for st in reversed(stats):
                        if isinstance(st, dict) and st.get("TimeDiffToFastest"):
                            raw_gap = st["TimeDiffToFastest"]
                            break
            if not raw_gap:
                raw_gap = entry.get("TimeDiffToFastest")
            gap_val = str(raw_gap).strip() if raw_gap else None

        retired = bool(entry.get("Retired"))
        stopped = bool(entry.get("Stopped"))
        status = "DNF" if (retired or stopped) else "Finished"

        time_val = (q3 or q2 or q1 or best_lap_val) if canonical_session_key in ("QUALI", "SQ") else best_lap_val

        rows.append(
            SessionResultRow(
                position=pos,
                driver_code=meta.code if meta else "???",
                driver_number=num,
                given_name=meta.given_name if meta else "",
                family_name=meta.family_name if meta else "",
                team_id=meta.team_id if meta else "",
                team_name=meta.team_name if meta else "",
                team_color_hex=meta.team_color_hex if meta else "#888888",
                headshot_url=meta.headshot_url if meta else None,
                time=time_val or None,
                gap=gap_val or None,
                status=status,
                laps=_to_int(entry.get("NumberOfLaps")),
                q1=q1,
                q2=q2,
                q3=q3,
            )
        )

    rows.sort(key=lambda r: r.position)
    return rows
