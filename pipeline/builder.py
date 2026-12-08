"""Main orchestrator for the multi-source Formula 1 static JSON pipeline.

Usage:
    python -m pipeline.builder --output _site
    python -m pipeline.builder --output _site --season 2026 --no-prev
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .config import (
    DEFAULT_PAGES_BASE_URL,
    SCHEMA_VERSION,
    STATIC_DRIVER_FALLBACK,
    format_utc,
    parse_utc,
    resolve_team_color,
    utc_now,
)
from .http_client import F1HttpClient
from .merger import (
    choose_best_standings,
    compute_next_refresh_hint_seconds,
    compute_time_status,
    hydrate_previous_session_results,
    is_season_finished,
    merge_session_result,
    select_active_weekend,
)
from .models import (
    CircuitInfo,
    ConstructorStandingRow,
    DriverMeta,
    DriverStandingRow,
    RaceWeekend,
    SessionInfo,
    StandingsBundle,
)
from .sources import (
    enrich_row,
    espn,
    f1_livetiming,
    f1api_dev,
    jolpica,
    openf1,
    sportstimes,
)


def _load_previous_json(
    http: F1HttpClient,
    filename: str,
    prev_dir: Path | None,
    pages_base_url: str | None,
) -> dict[str, Any] | None:
    if prev_dir is not None:
        local = prev_dir / "v1" / filename
        if local.exists():
            try:
                return json.loads(local.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                pass
    if pages_base_url:
        data = http.get_json(
            "pages_cache",
            f"{pages_base_url}/v1/{filename}",
            retries=1,
            allow_404=True,
        )
        if isinstance(data, dict):
            return data
    return None


def _fetch_schedule_waterfall(
    http: F1HttpClient,
    target_season: int,
    prev_season_json: dict[str, Any] | None,
    warnings: list[str],
) -> tuple[int, list[RaceWeekend], str]:
    """Try Jolpica -> sportstimes/f1 -> F1 LiveTiming -> f1api.dev -> previous cache."""
    # 1. Jolpica (Primary)
    res = jolpica.fetch_season_schedule(http, target_season)
    if res and res[1]:
        return res[0], res[1], "jolpica"
    warnings.append(f"Schedule primary (jolpica) returned no data for {target_season}; falling back.")

    # 2. sportstimes/f1 (Backup 1)
    res = sportstimes.fetch_season_schedule(http, target_season)
    if res and res[1]:
        return res[0], res[1], "sportstimes"
    warnings.append("Schedule backup 1 (sportstimes) unavailable; trying f1_livetiming.")

    # 3. F1 LiveTiming Index.json (Backup 2)
    res = f1_livetiming.fetch_season_schedule(http, target_season)
    if res and res[1]:
        return res[0], res[1], "f1_livetiming"
    warnings.append("Schedule backup 2 (f1_livetiming) unavailable; trying f1api_dev.")

    # 4. f1api.dev (Backup 3)
    res = f1api_dev.fetch_season_schedule(http, target_season)
    if res and res[1]:
        return res[0], res[1], "f1api_dev"

    # 5. Emergency: Reconstruct from previously published season.json
    if isinstance(prev_season_json, dict) and prev_season_json.get("races"):
        warnings.append("All live schedule sources failed; using previously published season.json.")
        rebuilt: list[RaceWeekend] = []
        season_num = int(prev_season_json.get("season", target_season))
        for r in prev_season_json["races"]:
            sessions = [
                SessionInfo(
                    key=s["key"],
                    label=s["label"],
                    name=s.get("name", s["label"]),
                    start_time_utc=s["startTimeUtc"],
                    end_time_estimate_utc=s.get("endTimeEstimateUtc", s["startTimeUtc"]),
                )
                for s in (r.get("sessions") or [])
            ]
            rebuilt.append(
                RaceWeekend(
                    season=season_num,
                    round=int(r["round"]),
                    race_name=r["raceName"],
                    official_name=r.get("officialName", r["raceName"]),
                    circuit=CircuitInfo.from_dict(r["circuit"]),
                    is_sprint_weekend=bool(r.get("isSprintWeekend", False)),
                    date_start=r["dateStart"],
                    date_end=r["dateEnd"],
                    sessions=sessions,
                    podium=r.get("podium") or [],
                    completed=bool(r.get("completed", False)),
                )
            )
        return season_num, rebuilt, "pages_cache"

    raise RuntimeError(f"All schedule sources failed for season {target_season} and no cache exists.")


def _build_driver_registry(
    http: F1HttpClient,
    season: int,
    warnings: list[str],
) -> tuple[dict[str, DriverMeta], dict[int, DriverMeta], str]:
    """Merge driver metadata from Static Fallback -> Jolpica -> LiveTiming -> OpenF1."""
    by_code: dict[str, DriverMeta] = {}

    # Layer 0: Static baseline so we never show empty colors/codes
    for code, info in STATIC_DRIVER_FALLBACK.items():
        by_code[code] = DriverMeta(
            code=code,
            number=info["number"],
            given_name=info["givenName"],
            family_name=info["familyName"],
            team_id=info["teamId"],
            team_name=info["teamName"],
            team_color_hex=info["teamColorHex"],
        )

    def overlay(items: list[DriverMeta]) -> None:
        for d in items:
            code = d.code.upper()
            existing = by_code.get(code)
            if existing is None:
                by_code[code] = d
            else:
                if d.number is not None:
                    existing.number = d.number
                if d.driver_id:
                    existing.driver_id = d.driver_id
                if d.given_name:
                    existing.given_name = d.given_name
                if d.family_name:
                    existing.family_name = d.family_name
                if d.nationality:
                    existing.nationality = d.nationality
                if d.team_id:
                    existing.team_id = d.team_id
                if d.team_name:
                    existing.team_name = d.team_name
                if d.team_color_hex and d.team_color_hex != "#888888":
                    existing.team_color_hex = d.team_color_hex
                if d.headshot_url:
                    existing.headshot_url = d.headshot_url

    source_used = "static_fallback"

    # Layer 1: Jolpica season drivers (driverId, nationality, full names)
    jolpica_drivers = jolpica.fetch_driver_metadata(http, season)
    if jolpica_drivers:
        overlay(jolpica_drivers)
        source_used = "jolpica"

    # Layer 2: F1 LiveTiming DriverList.json (official colors + headshots)
    lt_drivers = f1_livetiming.fetch_driver_list(http)
    if lt_drivers:
        overlay(lt_drivers)
        source_used = "f1_livetiming"

    # Layer 3: OpenF1 /drivers?session_key=latest (most detailed colors + headshots)
    o1_drivers = openf1.fetch_driver_metadata(http, "latest")
    if o1_drivers:
        overlay(o1_drivers)
        source_used = "openf1"
    elif not lt_drivers:
        warnings.append("OpenF1 and F1 LiveTiming driver lists unavailable; using Jolpica/static fallback.")

    by_number = {d.number: d for d in by_code.values() if d.number is not None}
    return by_code, by_number, source_used


def _enrich_openf1_session_rookies(
    http: F1HttpClient,
    openf1_session_key: int,
    rows: list[Any],
    by_code: dict[str, DriverMeta],
    by_number: dict[int, DriverMeta],
) -> None:
    """If an OpenF1 session includes reserve/rookie drivers (common in FP1) missing team/code,
    fetch `/v1/drivers?session_key=...` once and merge them into the registry."""
    needs_lookup = any(
        (r.driver_number is not None and (r.driver_number not in by_number or not by_number[r.driver_number].team_name))
        for r in rows
    )
    if not needs_lookup:
        return
    session_drivers = openf1.fetch_driver_metadata(http, openf1_session_key)
    for d in session_drivers:
        code = d.code.upper()
        if code not in by_code or not by_code[code].team_name:
            by_code[code] = d
        if d.number is not None and (d.number not in by_number or not by_number[d.number].team_name):
            by_number[d.number] = d


def _populate_active_session_results(
    http: F1HttpClient,
    race: RaceWeekend,
    by_code: dict[str, DriverMeta],
    by_number: dict[int, DriverMeta],
    now: datetime,
    warnings: list[str],
) -> dict[str, str]:
    """Fetch results for any session that has started/ended and is not yet `official`."""
    sessions_needing_fetch: list[SessionInfo] = []
    for s in race.sessions:
        if s.status == "official" and s.results:
            continue
        start_dt = parse_utc(s.start_time_utc)
        if start_dt is not None and now < start_dt:
            s.status = "upcoming"
            continue
        # Session has started (or already ended) and is not official yet
        if not s.results:
            s.status = compute_time_status(s, now)
        sessions_needing_fetch.append(s)

    if not sessions_needing_fetch:
        return {s.key: (s.result_source or "cached") for s in race.sessions if s.results}

    # Lazy-loaded upstream indexes (only queried if needed, and only ONCE per run!)
    openf1_keys: dict[str, int] | None = None
    lt_paths: dict[str, str] | None = None
    espn_results: dict[str, list] | None = None

    def get_openf1_keys() -> dict[str, int]:
        nonlocal openf1_keys
        if openf1_keys is None:
            openf1_keys = openf1.find_meeting_sessions(http, race)
        return openf1_keys

    def get_lt_paths() -> dict[str, str]:
        nonlocal lt_paths
        if lt_paths is None:
            lt_paths = f1_livetiming.find_session_paths(http, race)
        return lt_paths

    def get_espn_results() -> dict[str, list]:
        nonlocal espn_results
        if espn_results is None:
            espn_results = espn.fetch_weekend_session_results(http, race)
        return espn_results

    for s in sessions_needing_fetch:
        end_dt = parse_utc(s.end_time_estimate_utc)
        # Don't hammer result APIs before the session is close to finishing (allow 15m early buffer)
        if end_dt is not None and now < (end_dt - timedelta(minutes=15)):
            continue

        is_competitive = s.key in ("QUALI", "SPRINT", "RACE")

        # --- COMPETITIVE SESSIONS (QUALI / SPRINT / RACE) ---
        if is_competitive:
            # Step 1: Check Official FIA sources first (Jolpica -> f1api.dev)
            official_rows = jolpica.fetch_session_results(http, race.season, race.round, s.key)
            if official_rows:
                official_rows = [enrich_row(r, by_code, by_number) for r in official_rows]
                merge_session_result(s, official_rows, "official", "jolpica", now)
                continue

            f1api_rows = f1api_dev.fetch_session_results(http, race.season, race.round, s.key)
            if f1api_rows:
                f1api_rows = [enrich_row(r, by_code, by_number) for r in f1api_rows]
                merge_session_result(s, f1api_rows, "official", "f1api_dev", now)
                continue

            # Step 2: Fast Provisional drop (OpenF1 -> F1 LiveTiming -> ESPN)
            o1_map = get_openf1_keys()
            if s.key in o1_map:
                o1_rows = openf1.fetch_session_result(http, o1_map[s.key], s.key)
                if o1_rows:
                    _enrich_openf1_session_rookies(http, o1_map[s.key], o1_rows, by_code, by_number)
                    o1_rows = [enrich_row(r, by_code, by_number) for r in o1_rows]
                    merge_session_result(s, o1_rows, "provisional", "openf1", now)
                    continue

            lt_map = get_lt_paths()
            if s.key in lt_map:
                lt_rows = f1_livetiming.fetch_session_results(http, lt_map[s.key], s.key)
                if lt_rows:
                    lt_rows = [enrich_row(r, by_code, by_number) for r in lt_rows]
                    merge_session_result(s, lt_rows, "provisional", "f1_livetiming", now)
                    continue

            espn_map = get_espn_results()
            if s.key in espn_map:
                e_rows = [enrich_row(r, by_code, by_number) for r in espn_map[s.key]]
                merge_session_result(s, e_rows, "provisional", "espn", now)
                continue

        # --- PRACTICE & SPRINT QUALIFYING (FP1 / FP2 / FP3 / SQ) ---
        else:
            # OpenF1 -> F1 LiveTiming -> f1api.dev -> ESPN
            o1_map = get_openf1_keys()
            if s.key in o1_map:
                o1_rows = openf1.fetch_session_result(http, o1_map[s.key], s.key)
                if o1_rows:
                    _enrich_openf1_session_rookies(http, o1_map[s.key], o1_rows, by_code, by_number)
                    o1_rows = [enrich_row(r, by_code, by_number) for r in o1_rows]
                    merge_session_result(s, o1_rows, "official", "openf1", now)
                    continue

            lt_map = get_lt_paths()
            if s.key in lt_map:
                lt_rows = f1_livetiming.fetch_session_results(http, lt_map[s.key], s.key)
                if lt_rows:
                    lt_rows = [enrich_row(r, by_code, by_number) for r in lt_rows]
                    merge_session_result(s, lt_rows, "official", "f1_livetiming", now)
                    continue

            f1api_rows = f1api_dev.fetch_session_results(http, race.season, race.round, s.key)
            if f1api_rows:
                f1api_rows = [enrich_row(r, by_code, by_number) for r in f1api_rows]
                merge_session_result(s, f1api_rows, "official", "f1api_dev", now)
                continue

            espn_map = get_espn_results()
            if s.key in espn_map:
                e_rows = [enrich_row(r, by_code, by_number) for r in espn_map[s.key]]
                merge_session_result(s, e_rows, "provisional", "espn", now)
                continue

        if not s.results and s.status == "pending":
            warnings.append(f"Session {s.key} (R{race.round}) ended but no source has results yet.")

    return {s.key: (s.result_source or "none") for s in race.sessions if s.results}


def _enrich_standings(
    bundle: StandingsBundle,
    by_code: dict[str, DriverMeta],
    by_number: dict[int, DriverMeta],
    poles_by_code: dict[str, int],
    podiums_by_code: dict[str, int],
) -> StandingsBundle:
    for d in bundle.drivers:
        code_upper = d.code.upper()
        meta = by_code.get(code_upper) or (by_number.get(d.number) if d.number is not None else None)
        if meta:
            if d.number is None:
                d.number = meta.number
            if not d.given_name:
                d.given_name = meta.given_name
            if not d.family_name:
                d.family_name = meta.family_name
            if not d.nationality:
                d.nationality = meta.nationality
            if not d.team_id:
                d.team_id = meta.team_id
            if not d.team_name:
                d.team_name = meta.team_name
            if not d.team_color_hex or d.team_color_hex == "#888888":
                d.team_color_hex = meta.team_color_hex
            if not d.headshot_url:
                d.headshot_url = meta.headshot_url
        d.team_color_hex = resolve_team_color(
            d.team_id,
            d.team_name,
            None if d.team_color_hex == "#888888" else d.team_color_hex,
        )
        d.poles = poles_by_code.get(code_upper, d.poles)
        d.podiums = max(d.wins, podiums_by_code.get(code_upper, d.podiums))
    return bundle


def _build_preseason_standings(season: int, by_code: dict[str, DriverMeta]) -> StandingsBundle:
    """Create a 0-point Round-0 roster so Driver Card Widgets never show 'No Data' pre-season."""
    drivers = []
    seen_teams: dict[str, ConstructorStandingRow] = {}
    for idx, meta in enumerate(sorted(by_code.values(), key=lambda m: (m.team_name, m.family_name)), start=1):
        drivers.append(
            DriverStandingRow(
                position=idx,
                points=0.0,
                wins=0,
                driver_id=meta.driver_id or meta.family_name.lower(),
                code=meta.code,
                number=meta.number,
                given_name=meta.given_name,
                family_name=meta.family_name,
                nationality=meta.nationality,
                team_id=meta.team_id,
                team_name=meta.team_name,
                team_color_hex=meta.team_color_hex,
                headshot_url=meta.headshot_url,
            )
        )
        if meta.team_id and meta.team_id not in seen_teams:
            seen_teams[meta.team_id] = ConstructorStandingRow(
                position=len(seen_teams) + 1,
                points=0.0,
                wins=0,
                team_id=meta.team_id,
                name=meta.team_name or meta.team_id,
                nationality="",
                team_color_hex=meta.team_color_hex,
            )
    return StandingsBundle(
        season=season,
        as_of_round=0,
        source="preseason_roster",
        drivers=drivers,
        constructors=list(seen_teams.values()),
    )


def _fetch_standings_waterfall(
    http: F1HttpClient,
    season: int,
    completed_rounds: int,
    by_code: dict[str, DriverMeta],
    by_number: dict[int, DriverMeta],
    prev_standings: dict[str, Any] | None,
    warnings: list[str],
    poles_by_code: dict[str, int],
    podiums_by_code: dict[str, int],
) -> dict[str, Any]:
    candidates: list[StandingsBundle] = []

    j = jolpica.fetch_standings(http, season)
    if j:
        candidates.append(j)

    # If Jolpica is missing or behind the latest completed round, query faster backups!
    jolpica_is_current = j is not None and j.as_of_round >= completed_rounds and len(j.drivers) > 0
    if not jolpica_is_current:
        e = espn.fetch_standings(http, season, expected_round=completed_rounds)
        if e:
            candidates.append(e)
        f1a = f1api_dev.fetch_standings(http, season, fallback_round=completed_rounds)
        if f1a:
            candidates.append(f1a)
        o1 = openf1.fetch_standings_beta(http, season, completed_rounds, by_number)
        if o1:
            candidates.append(o1)

    best = choose_best_standings(candidates, prev_standings, season)
    if best:
        best = _enrich_standings(best, by_code, by_number, poles_by_code, podiums_by_code)
        # Backfill constructors from Jolpica/previous if fast source only had drivers
        if not best.constructors:
            for c in candidates:
                if c.constructors:
                    best.constructors = c.constructors
                    break
        return {
            "schemaVersion": SCHEMA_VERSION,
            "generatedAt": format_utc(utc_now()),
            "season": best.season or season,
            "asOfRound": best.as_of_round,
            "source": best.source,
            "drivers": [d.to_dict() for d in best.drivers],
            "constructors": [c.to_dict() for c in best.constructors],
        }

    # Preserve previous published standings for the same season if upstream was stale/down
    if isinstance(prev_standings, dict) and prev_standings.get("season") == season and prev_standings.get("drivers"):
        warnings.append("Using previously published standings (upstream unavailable or stale).")
        return prev_standings

    # Pre-season Round 0 fallback
    roster = _build_preseason_standings(season, by_code)
    return {
        "schemaVersion": SCHEMA_VERSION,
        "generatedAt": format_utc(utc_now()),
        "season": season,
        "asOfRound": 0,
        "source": roster.source,
        "drivers": [d.to_dict() for d in roster.drivers],
        "constructors": [c.to_dict() for c in roster.constructors],
    }


def _render_index_html(meta: dict[str, Any], current: dict[str, Any]) -> str:
    round_num = current.get("round", "?")
    race_name = current.get("raceName", "Formula 1")
    season = current.get("season", "")
    generated = meta.get("generatedAt", "")
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Raceweek F1 Static API</title>
  <style>
    body {{ font-family: system-ui, -apple-system, sans-serif; background: #121212; color: #f5f5f5; max-width: 720px; margin: 40px auto; padding: 0 20px; line-height: 1.6; }}
    h1 {{ color: #e10600; margin-bottom: 4px; }}
    .card {{ background: #1e1e1e; border: 1px solid #2e2e2e; border-radius: 12px; padding: 16px 20px; margin: 16px 0; }}
    a {{ color: #64c4ff; text-decoration: none; }}
    a:hover {{ text-decoration: underline; }}
    code {{ background: #2b2b2b; padding: 2px 6px; border-radius: 4px; }}
    ul {{ padding-left: 20px; }}
  </style>
</head>
<body>
  <h1>Raceweek F1 Data Feed</h1>
  <p>Automated multi-source static JSON backend powering the Raceweek Android App &amp; Widgets.</p>
  <div class="card">
    <strong>Active Weekend:</strong> {season} Round {round_num} &mdash; {race_name}<br/>
    <strong>Last Generated (UTC):</strong> <code>{generated}</code>
  </div>
  <div class="card">
    <strong>v1 Endpoints</strong>
    <ul>
      <li><a href="v1/current.json"><code>v1/current.json</code></a> &mdash; Active race weekend schedule &amp; session results</li>
      <li><a href="v1/standings.json"><code>v1/standings.json</code></a> &mdash; Driver &amp; Constructor standings + driver metadata</li>
      <li><a href="v1/season.json"><code>v1/season.json</code></a> &mdash; Full season calendar &amp; completed race podiums</li>
      <li><a href="v1/meta.json"><code>v1/meta.json</code></a> &mdash; Pipeline source health &amp; diagnostics</li>
    </ul>
  </div>
</body>
</html>
"""


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _fetch_schedule_live_only(
    http: F1HttpClient,
    target_season: int,
) -> tuple[int, list[RaceWeekend], str] | None:
    """Try live schedule sources for `target_season` without throwing or falling back to cache."""
    for name, fn in (
        ("jolpica", jolpica.fetch_season_schedule),
        ("sportstimes", sportstimes.fetch_season_schedule),
        ("f1_livetiming", f1_livetiming.fetch_season_schedule),
        ("f1api_dev", f1api_dev.fetch_season_schedule),
    ):
        res = fn(http, target_season)
        if res and res[1]:
            return res[0], res[1], name
    return None


def _build_previous_race_summary(
    http: F1HttpClient,
    weekends: list[RaceWeekend],
    active: RaceWeekend,
    prev_current: dict[str, Any] | None,
    by_code: dict[str, DriverMeta],
    by_number: dict[int, DriverMeta],
    now: datetime,
    prev_season_finale: RaceWeekend | None = None,
) -> dict[str, Any] | None:
    """Provide the immediately preceding round's session top-3 results so widgets can
    keep displaying them from Monday until Day 1 of the next race weekend.
    Supports cross-season rollover (e.g. 2027 R1 carrying 2026 finale results!)."""
    if active.round > 1:
        prev_weekend = next((w for w in weekends if w.round == active.round - 1), None)
    else:
        prev_weekend = prev_season_finale

    if prev_weekend is None:
        return None

    prev_season_num = prev_weekend.season
    prev_round_num = prev_weekend.round

    # 1. Fast path: we just rolled over from prev_weekend -> capture its sessions directly from prev_current!
    if (
        isinstance(prev_current, dict)
        and prev_current.get("season") == prev_season_num
        and prev_current.get("round") == prev_round_num
        and prev_current.get("sessions")
    ):
        sessions_out = [
            {
                "key": s.get("key", ""),
                "label": s.get("label", s.get("key", "")),
                "top3": (s.get("top3") or (s.get("results") or [])[:3]),
            }
            for s in prev_current["sessions"]
            if isinstance(s, dict)
        ]
        if any(s["top3"] for s in sessions_out):
            return {
                "season": prev_season_num,
                "round": prev_round_num,
                "raceName": prev_current.get("raceName", prev_weekend.race_name),
                "sessions": sessions_out,
            }

    # 2. Already on active round and prev_current already carries valid previousRace -> reuse it!
    if isinstance(prev_current, dict):
        cached_prev = prev_current.get("previousRace")
        if (
            isinstance(cached_prev, dict)
            and cached_prev.get("season") == prev_season_num
            and cached_prev.get("round") == prev_round_num
            and cached_prev.get("sessions")
            and any(s.get("top3") for s in cached_prev["sessions"] if isinstance(s, dict))
        ):
            return cached_prev

    # 3. Cold-start backfill: only run if active round hasn't started Day 1 yet
    active_start_dt = parse_utc(f"{active.date_start}T00:00:00Z")
    if active_start_dt is not None and now >= active_start_dt:
        return None

    dummy_warnings: list[str] = []
    _populate_active_session_results(http, prev_weekend, by_code, by_number, now, dummy_warnings)
    sessions_out = [
        {
            "key": s.key,
            "label": s.label,
            "top3": [r.to_dict() for r in s.results[:3]],
        }
        for s in prev_weekend.sessions
    ]
    if any(s["top3"] for s in sessions_out):
        return {
            "season": prev_season_num,
            "round": prev_round_num,
            "raceName": prev_weekend.race_name,
            "sessions": sessions_out,
        }
    return None


def build_site(
    output_dir: Path,
    *,
    season_override: int | None = None,
    pages_base_url: str | None = DEFAULT_PAGES_BASE_URL,
    prev_dir: Path | None = None,
    now_override: datetime | None = None,
) -> dict[str, Any]:
    now = now_override or utc_now()
    target_season = season_override or now.year
    warnings: list[str] = []

    with F1HttpClient() as http:
        prev_current = _load_previous_json(http, "current.json", prev_dir, pages_base_url)
        prev_standings = _load_previous_json(http, "standings.json", prev_dir, pages_base_url)
        prev_season = _load_previous_json(http, "season.json", prev_dir, pages_base_url)

        # 1. Schedule (with automatic cross-year rollover once the final GP passes its Monday rollover!)
        season, weekends, schedule_source = _fetch_schedule_waterfall(
            http, target_season, prev_season, warnings
        )
        prev_season_finale: RaceWeekend | None = None
        standings_fallback_season: int | None = None

        if season_override is None and is_season_finished(weekends, now):
            next_year = season + 1
            next_sched = _fetch_schedule_live_only(http, next_year)
            if next_sched is not None:
                prev_season_finale = weekends[-1]
                standings_fallback_season = season
                season, weekends, schedule_source = next_sched
        elif season_override is None and weekends:
            # Early in a new calendar year before Round 1 starts: fetch previous season's finale
            # so `previousRace` and off-season standings remain populated!
            first_start = parse_utc(f"{weekends[0].date_start}T00:00:00Z")
            if first_start is not None and now < first_start:
                standings_fallback_season = season - 1
                prev_year_sched = _fetch_schedule_live_only(http, season - 1)
                if prev_year_sched is not None and prev_year_sched[1]:
                    prev_season_finale = prev_year_sched[1][-1]

        # 2. Driver Metadata Registry (use previous season for Jolpica metadata if new season hasn't raced yet)
        meta_query_season = standings_fallback_season or season
        by_code, by_number, meta_source = _build_driver_registry(http, meta_query_season, warnings)

        # 3. Select active race weekend & hydrate cached results (same season+round only)
        active = select_active_weekend(weekends, now)
        hydrate_previous_session_results(active, prev_current)

        # 4. Populate active race session results via priority waterfall
        session_sources = _populate_active_session_results(
            http, active, by_code, by_number, now, warnings
        )

        # Preserve previous round's top-3 so widgets can show them Mon -> Day 1 of next weekend
        previous_race_summary = _build_previous_race_summary(
            http,
            weekends,
            active,
            prev_current,
            by_code,
            by_number,
            now,
            prev_season_finale=prev_season_finale,
        )

        # Ensure every session without results has up-to-date time status
        for s in active.sessions:
            if not s.results:
                s.status = compute_time_status(s, now)

        # 5. Completed races & podiums for season.json
        podiums = jolpica.fetch_season_podiums(http, season)

        # If active race already has RACE results (even provisional!), merge its podium into season.json
        active_race_sess = next((s for s in active.sessions if s.key == "RACE"), None)
        if active_race_sess and active_race_sess.results and active.round not in podiums:
            podiums[active.round] = [
                {
                    "position": r.position,
                    "driverCode": r.driver_code,
                    "givenName": r.given_name,
                    "familyName": r.family_name,
                    "teamId": r.team_id,
                    "teamName": r.team_name,
                    "teamColorHex": r.team_color_hex,
                }
                for r in active_race_sess.results[:3]
            ]

        completed_rounds = 0
        season_races_out: list[dict[str, Any]] = []
        for w in weekends:
            race_sess = next((s for s in w.sessions if s.key == "RACE"), None)
            race_start = race_sess.start_time_utc if race_sess else f"{w.date_end}T14:00:00Z"
            race_end = parse_utc(race_sess.end_time_estimate_utc) if race_sess else parse_utc(race_start)
            is_completed = (w.round in podiums) or (race_end is not None and now > race_end)
            if is_completed:
                completed_rounds = max(completed_rounds, w.round)

            season_races_out.append(
                {
                    "round": w.round,
                    "raceName": w.race_name,
                    "officialName": w.official_name,
                    "isSprintWeekend": w.is_sprint_weekend,
                    "circuit": w.circuit.to_dict(),
                    "dateStart": w.date_start,
                    "dateEnd": w.date_end,
                    "raceStartTimeUtc": race_start,
                    "completed": is_completed,
                    "sessions": [
                        {
                            "key": s.key,
                            "label": s.label,
                            "name": s.name,
                            "startTimeUtc": s.start_time_utc,
                            "endTimeEstimateUtc": s.end_time_estimate_utc,
                        }
                        for s in w.sessions
                    ],
                    "podium": podiums.get(w.round, []),
                }
            )

        # 6. Championship Standings Waterfall + Season Poles & Podiums counts
        # If the new season hasn't completed Round 1 yet, keep showing the just-finished
        # season's final championship standings so Driver Card widgets keep real stats!
        standings_season = season
        standings_completed_rounds = completed_rounds
        if completed_rounds == 0 and standings_fallback_season is not None:
            standings_season = standings_fallback_season
            standings_completed_rounds = prev_season_finale.round if prev_season_finale else 24

        # Compute season podiums & poles for `standings_season`
        standings_podiums_map = (
            podiums
            if standings_season == season
            else jolpica.fetch_season_podiums(http, standings_season)
        )
        podiums_by_code: dict[str, int] = {}
        for rnd_podium in standings_podiums_map.values():
            for entry in rnd_podium:
                code = str(entry.get("driverCode") or "").upper()
                if code:
                    podiums_by_code[code] = podiums_by_code.get(code, 0) + 1

        poles_by_code = jolpica.fetch_season_poles(http, standings_season)

        # If active race's QUALI is already provisional/official and not yet counted by Jolpica,
        # include it when `standings_season == season`.
        if standings_season == season:
            active_quali = next((s for s in active.sessions if s.key == "QUALI"), None)
            if active_quali and active_quali.results and active.round > sum(poles_by_code.values()):
                pole_code = active_quali.results[0].driver_code.upper()
                if pole_code:
                    poles_by_code[pole_code] = poles_by_code.get(pole_code, 0) + 1

        standings_payload = _fetch_standings_waterfall(
            http,
            standings_season,
            standings_completed_rounds,
            by_code,
            by_number,
            prev_standings,
            warnings,
            poles_by_code=poles_by_code,
            podiums_by_code=podiums_by_code,
        )

        # 7. Assemble v1 payloads
        generated_at = format_utc(now)
        current_payload: dict[str, Any] = {
            "schemaVersion": SCHEMA_VERSION,
            "generatedAt": generated_at,
            "season": active.season,
            "round": active.round,
            "raceName": active.race_name,
            "officialName": active.official_name,
            "isSprintWeekend": active.is_sprint_weekend,
            "circuit": active.circuit.to_dict(),
            "dateStart": active.date_start,
            "dateEnd": active.date_end,
            "nextRefreshHintSeconds": compute_next_refresh_hint_seconds(active, now),
            "sessions": [s.to_dict() for s in active.sessions],
            "previousRace": previous_race_summary,
        }

        season_payload: dict[str, Any] = {
            "schemaVersion": SCHEMA_VERSION,
            "generatedAt": generated_at,
            "season": season,
            "totalRounds": len(weekends),
            "currentRound": active.round,
            "scheduleSource": schedule_source,
            "races": season_races_out,
        }

        # Deterministic content hash (excludes generatedAt) for quick change detection
        hash_material = json.dumps(
            {
                "current": {k: v for k, v in current_payload.items() if k != "generatedAt"},
                "standings": {k: v for k, v in standings_payload.items() if k != "generatedAt"},
                "season": {k: v for k, v in season_payload.items() if k != "generatedAt"},
            },
            sort_keys=True,
        ).encode("utf-8")
        data_hash = hashlib.sha256(hash_material).hexdigest()[:16]

        meta_payload: dict[str, Any] = {
            "schemaVersion": SCHEMA_VERSION,
            "generatedAt": generated_at,
            "season": season,
            "currentRound": active.round,
            "dataHash": data_hash,
            "sourcesUsed": {
                "schedule": schedule_source,
                "driverMetadata": meta_source,
                "standings": standings_payload.get("source"),
                "sessions": session_sources,
            },
            "sourceHealth": {k: v.to_dict() for k, v in http.health.items()},
            "warnings": warnings,
        }

    # 8. Write static site artifacts
    v1_dir = output_dir / "v1"
    _write_json(v1_dir / "current.json", current_payload)
    _write_json(v1_dir / "standings.json", standings_payload)
    _write_json(v1_dir / "season.json", season_payload)
    _write_json(v1_dir / "meta.json", meta_payload)
    (output_dir / "index.html").write_text(_render_index_html(meta_payload, current_payload), encoding="utf-8")
    (output_dir / ".nojekyll").write_text("", encoding="utf-8")

    return meta_payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build Raceweek F1 static JSON site.")
    parser.add_argument("--output", type=Path, default=Path("_site"), help="Output directory for static site.")
    parser.add_argument("--season", type=int, default=None, help="Override F1 season year (default: current UTC year).")
    parser.add_argument("--pages-url", type=str, default=DEFAULT_PAGES_BASE_URL, help="Live GitHub Pages base URL for previous cache.")
    parser.add_argument("--prev-dir", type=Path, default=None, help="Optional local previous _site directory.")
    parser.add_argument("--no-prev", action="store_true", help="Do not load previously published JSON cache.")
    args = parser.parse_args(argv)

    meta = build_site(
        output_dir=args.output,
        season_override=args.season,
        pages_base_url=None if args.no_prev else args.pages_url,
        prev_dir=None if args.no_prev else args.prev_dir,
    )
    print(json.dumps(meta, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
