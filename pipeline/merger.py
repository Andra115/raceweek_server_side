"""Monotonic merge rules, active race selection, and refresh-hint computation."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from .config import POST_RACE_HOLD_HOURS, format_utc, parse_utc
from .models import RaceWeekend, SessionInfo, SessionResultRow, StandingsBundle

STATUS_RANK: dict[str, int] = {
    "upcoming": 0,
    "live": 1,
    "pending": 2,
    "provisional": 3,
    "official": 4,
}


def compute_time_status(session: SessionInfo, now: datetime) -> str:
    """Compute time-based status when no results exist yet."""
    start = parse_utc(session.start_time_utc)
    end = parse_utc(session.end_time_estimate_utc)
    if start is None:
        return "upcoming"
    if now < start:
        return "upcoming"
    if end is not None and now <= end:
        return "live"
    return "pending"


def _monday_rollover_utc(race_end: datetime) -> datetime:
    """Return Monday 00:00 UTC following `race_end` (and at least 2h after `race_end`
    in case a late Americas race finishes past Sunday midnight UTC)."""
    days_until_monday = (7 - race_end.weekday()) % 7
    if days_until_monday == 0:
        # Already Monday UTC: roll over once the race has had 2h buffer
        monday_midnight = race_end.replace(hour=0, minute=0, second=0, microsecond=0)
    else:
        monday_date = (race_end + timedelta(days=days_until_monday)).date()
        monday_midnight = datetime(monday_date.year, monday_date.month, monday_date.day, tzinfo=race_end.tzinfo)
    min_finish_buffer = race_end + timedelta(hours=2)
    return max(monday_midnight, min_finish_buffer)


def is_season_finished(weekends: list[RaceWeekend], now: datetime) -> bool:
    """Return True if even the final round of `weekends` has passed its Monday rollover."""
    if not weekends:
        return False
    last = weekends[-1]
    race_sess = next((s for s in last.sessions if s.key == "RACE"), None)
    if race_sess:
        end_dt = parse_utc(race_sess.end_time_estimate_utc) or parse_utc(race_sess.start_time_utc)
    else:
        end_dt = parse_utc(f"{last.date_end}T16:00:00Z")
    if end_dt is None:
        return False
    return now >= _monday_rollover_utc(end_dt)


def select_active_weekend(weekends: list[RaceWeekend], now: datetime) -> RaceWeekend:
    """Pick the active/upcoming RaceWeekend.

    Rolls over to the next Grand Prix on Monday (00:00 UTC after Sunday's race finishes,
    with a 2-hour post-finish safety buffer). If the entire season is over, returns the
    last round of the season.
    """
    if not weekends:
        raise ValueError("Cannot select active weekend from empty schedule")

    for w in weekends:
        race_sess = next((s for s in w.sessions if s.key == "RACE"), None)
        if race_sess:
            end_dt = parse_utc(race_sess.end_time_estimate_utc) or parse_utc(race_sess.start_time_utc)
        else:
            end_dt = parse_utc(f"{w.date_end}T16:00:00Z")

        if end_dt is None or now < _monday_rollover_utc(end_dt):
            return w

    return weekends[-1]


def hydrate_previous_session_results(
    race: RaceWeekend,
    prev_current: dict[str, Any] | None,
) -> None:
    """Load previously published session results ONLY if they match (season, round).

    This guarantees round rollover automatically wipes old race results while
    protecting against temporary upstream outages during the same weekend.
    """
    if not isinstance(prev_current, dict):
        return
    if prev_current.get("season") != race.season or prev_current.get("round") != race.round:
        return

    prev_sessions = {
        s.get("key"): s
        for s in (prev_current.get("sessions") or [])
        if isinstance(s, dict) and s.get("key")
    }

    for session in race.sessions:
        prev = prev_sessions.get(session.key)
        if not prev:
            continue
        prev_status = str(prev.get("status") or "upcoming")
        prev_rows = [
            SessionResultRow.from_dict(r)
            for r in (prev.get("results") or [])
            if isinstance(r, dict)
        ]
        if prev_rows and STATUS_RANK.get(prev_status, 0) >= STATUS_RANK["provisional"]:
            session.status = prev_status
            session.result_source = prev.get("resultSource")
            session.result_updated_at = prev.get("resultUpdatedAt")
            session.results = prev_rows


def merge_session_result(
    session: SessionInfo,
    new_rows: list[SessionResultRow] | None,
    new_status: str,
    new_source: str,
    now: datetime,
) -> bool:
    """Monotonically merge new session results into `session`.

    Rules:
    - Never overwrite non-empty results with empty results.
    - Never downgrade `official` -> `provisional`.
    - Upgrade `provisional` -> `official` whenever official results arrive.
    - Replace `provisional` with a richer `provisional` (e.g., 20 rows replacing Top-3).
    """
    if not new_rows:
        if not session.results:
            session.status = compute_time_status(session, now)
        return False

    cur_rank = STATUS_RANK.get(session.status, 0)
    new_rank = STATUS_RANK.get(new_status, 0)

    if session.results and new_rank < cur_rank:
        return False

    if session.results and new_rank == cur_rank:
        # Don't replace a full classification with a smaller partial list
        if len(new_rows) < len(session.results):
            return False
        # Already official with same or better completeness: keep existing unless more rows
        if session.status == "official" and len(new_rows) == len(session.results):
            return False

    session.results = new_rows
    session.status = new_status
    session.result_source = new_source
    session.result_updated_at = format_utc(now)
    return True


def choose_best_standings(
    candidates: list[StandingsBundle],
    prev_standings: dict[str, Any] | None,
    season: int,
) -> StandingsBundle | None:
    """Select the freshest, most authoritative standings bundle.

    Priority:
    1. Higher `as_of_round` (when known) or higher leader points (catches ESPN/f1api
       updating Sunday evening before Jolpica publishes the new round).
    2. Tie-breaker prefers Jolpica > f1api_dev > espn > openf1.
    3. Never regress to lower points/round than previously published standings for the same season.
    """
    source_priority = {"jolpica": 4, "f1api_dev": 3, "espn": 2, "openf1": 1}

    valid = [c for c in candidates if c and c.drivers]
    if not valid:
        return None

    def score(b: StandingsBundle) -> tuple[float, int, int, int]:
        max_pts = max((d.points for d in b.drivers), default=0.0)
        has_cons = 1 if b.constructors else 0
        return (max_pts, b.as_of_round, has_cons, source_priority.get(b.source, 0))

    best = max(valid, key=score)

    if isinstance(prev_standings, dict) and prev_standings.get("season") == season:
        prev_drivers = prev_standings.get("drivers") or []
        prev_max_pts = max((float(d.get("points", 0) or 0) for d in prev_drivers if isinstance(d, dict)), default=0.0)
        best_max_pts = max((d.points for d in best.drivers), default=0.0)
        if prev_max_pts > best_max_pts:
            # Upstream returned stale pre-race standings; caller should keep previous
            return None

    return best


def compute_next_refresh_hint_seconds(race: RaceWeekend, now: datetime) -> int:
    """Suggest how often Android WorkManager should check `current.json` next."""
    any_live_or_pending = any(s.status in ("live", "pending") for s in race.sessions)
    if any_live_or_pending:
        return 600  # 10 min

    any_provisional = any(s.status == "provisional" for s in race.sessions)
    if any_provisional:
        return 1800  # 30 min

    upcoming_starts = [
        parse_utc(s.start_time_utc)
        for s in race.sessions
        if s.status == "upcoming"
    ]
    future = [dt for dt in upcoming_starts if dt is not None and dt > now]
    if future:
        nearest = min(future)
        delta_sec = (nearest - now).total_seconds()
        if delta_sec <= 7200:
            return 900  # 15 min when session starts within 2h
        if delta_sec <= 86400:
            return 3600  # 1 hour within 24h

    return 21600  # 6 hours during off-days
