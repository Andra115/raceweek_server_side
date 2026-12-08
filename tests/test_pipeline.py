"""Unit tests for the multi-source F1 pipeline, parsers, and monotonic merge engine."""

from __future__ import annotations

import unittest
from datetime import datetime, timezone

from pipeline.config import normalize_circuit_id, resolve_team_color
from pipeline.merger import (
    choose_best_standings,
    compute_next_refresh_hint_seconds,
    hydrate_previous_session_results,
    is_season_finished,
    merge_session_result,
    select_active_weekend,
)
from pipeline.models import (
    CircuitInfo,
    DriverMeta,
    DriverStandingRow,
    RaceWeekend,
    SessionInfo,
    SessionResultRow,
    StandingsBundle,
)
from pipeline.sources import match_session_key_from_name
from pipeline.sources.f1_livetiming import _parse_timing_data
from pipeline.sources.openf1 import _extract_time_and_q_splits


class TestSessionMatchingAndHelpers(unittest.TestCase):
    def test_session_name_matching_distinguishes_sprint_and_sq(self) -> None:
        self.assertEqual(match_session_key_from_name("Practice 1"), "FP1")
        self.assertEqual(match_session_key_from_name("Free Practice 2"), "FP2")
        self.assertEqual(match_session_key_from_name("FP3"), "FP3")
        self.assertEqual(match_session_key_from_name("Sprint Qualifying"), "SQ")
        self.assertEqual(match_session_key_from_name("Sprint Shootout"), "SQ")
        self.assertEqual(match_session_key_from_name("Sprint"), "SPRINT")
        self.assertEqual(match_session_key_from_name("Qualifying"), "QUALI")
        self.assertEqual(match_session_key_from_name("Race"), "RACE")

    def test_circuit_id_normalization(self) -> None:
        self.assertEqual(normalize_circuit_id("albert_park"), "albert_park")
        self.assertEqual(normalize_circuit_id(None, "Melbourne", "Australia"), "albert_park")
        self.assertEqual(normalize_circuit_id("las-vegas", "Las Vegas", "USA"), "vegas")
        self.assertEqual(normalize_circuit_id(None, "Abu Dhabi", "UAE"), "yas_marina")

    def test_team_color_normalization(self) -> None:
        self.assertEqual(resolve_team_color("mclaren", "McLaren", "ff8000"), "#FF8000")
        self.assertEqual(resolve_team_color("ferrari", "Ferrari", None), "#E80020")
        self.assertEqual(resolve_team_color("unknown", "Unknown", None), "#888888")

    def test_openf1_qualifying_duration_array(self) -> None:
        best, q1, q2, q3 = _extract_time_and_q_splits([77.123, 76.500, 75.910], "QUALI")
        self.assertEqual(q1, "1:17.123")
        self.assertEqual(q2, "1:16.500")
        self.assertEqual(q3, "1:15.910")
        self.assertEqual(best, "1:15.910")


class TestMonotonicMerger(unittest.TestCase):
    def _sample_session(self) -> SessionInfo:
        return SessionInfo(
            key="RACE",
            label="RACE",
            name="Race",
            start_time_utc="2026-03-08T04:00:00Z",
            end_time_estimate_utc="2026-03-08T06:00:00Z",
        )

    def _rows(self, codes: list[str]) -> list[SessionResultRow]:
        return [SessionResultRow(position=i + 1, driver_code=c) for i, c in enumerate(codes)]

    def test_monotonic_upgrade_and_no_downgrade(self) -> None:
        now = datetime(2026, 3, 8, 6, 30, tzinfo=timezone.utc)
        s = self._sample_session()

        # Provisional Top-3 lands first
        changed = merge_session_result(s, self._rows(["NOR", "VER", "LEC"]), "provisional", "f1_livetiming", now)
        self.assertTrue(changed)
        self.assertEqual(s.status, "provisional")
        self.assertEqual(len(s.results), 3)

        # Richer provisional (5 rows) replaces partial Top-3
        changed = merge_session_result(s, self._rows(["NOR", "VER", "LEC", "PIA", "HAM"]), "provisional", "openf1", now)
        self.assertTrue(changed)
        self.assertEqual(len(s.results), 5)

        # Empty response never wipes valid results
        changed = merge_session_result(s, None, "provisional", "espn", now)
        self.assertFalse(changed)
        self.assertEqual(len(s.results), 5)

        # Official Jolpica replaces provisional (even with post-race penalty order change)
        changed = merge_session_result(s, self._rows(["VER", "NOR", "LEC", "PIA", "HAM"]), "official", "jolpica", now)
        self.assertTrue(changed)
        self.assertEqual(s.status, "official")
        self.assertEqual(s.results[0].driver_code, "VER")

        # Provisional cannot downgrade official
        changed = merge_session_result(s, self._rows(["NOR", "VER", "LEC", "PIA", "HAM"]), "provisional", "openf1", now)
        self.assertFalse(changed)
        self.assertEqual(s.status, "official")
        self.assertEqual(s.results[0].driver_code, "VER")

    def test_round_rollover_clears_old_results(self) -> None:
        race2 = RaceWeekend(
            season=2026,
            round=2,
            race_name="Chinese Grand Prix",
            official_name="Chinese Grand Prix",
            circuit=CircuitInfo(id="shanghai", name="Shanghai"),
            is_sprint_weekend=True,
            date_start="2026-03-13",
            date_end="2026-03-15",
            sessions=[
                SessionInfo("FP1", "FP1", "Practice 1", "2026-03-13T03:30:00Z", "2026-03-13T04:30:00Z")
            ],
        )
        prev_round1 = {
            "season": 2026,
            "round": 1,
            "sessions": [
                {
                    "key": "FP1",
                    "status": "official",
                    "resultSource": "openf1",
                    "results": [{"position": 1, "driverCode": "NOR"}],
                }
            ],
        }
        hydrate_previous_session_results(race2, prev_round1)
        self.assertEqual(race2.sessions[0].results, [])
        self.assertEqual(race2.sessions[0].status, "upcoming")

    def test_select_active_weekend_post_race_hold_and_season_end(self) -> None:
        r1 = RaceWeekend(
            season=2026,
            round=1,
            race_name="Australian GP",
            official_name="Australian GP",
            circuit=CircuitInfo(id="albert_park", name="Albert Park"),
            is_sprint_weekend=False,
            date_start="2026-03-06",
            date_end="2026-03-08",
            sessions=[SessionInfo("RACE", "RACE", "Race", "2026-03-08T04:00:00Z", "2026-03-08T06:00:00Z")],
        )
        r2 = RaceWeekend(
            season=2026,
            round=2,
            race_name="Chinese GP",
            official_name="Chinese GP",
            circuit=CircuitInfo(id="shanghai", name="Shanghai"),
            is_sprint_weekend=False,
            date_start="2026-03-13",
            date_end="2026-03-15",
            sessions=[SessionInfo("RACE", "RACE", "Race", "2026-03-15T07:00:00Z", "2026-03-15T09:00:00Z")],
        )
        # Sunday evening after R1 ends -> still shows R1
        self.assertEqual(select_active_weekend([r1, r2], datetime(2026, 3, 8, 22, 0, tzinfo=timezone.utc)).round, 1)
        # Monday 00:05 UTC after R1 -> rolls over to R2!
        self.assertEqual(select_active_weekend([r1, r2], datetime(2026, 3, 9, 0, 5, tzinfo=timezone.utc)).round, 2)
        self.assertFalse(is_season_finished([r1, r2], datetime(2026, 3, 15, 18, 0, tzinfo=timezone.utc)))
        # Monday after final round R2 -> season is finished (triggers rollover to next season if available)
        self.assertTrue(is_season_finished([r1, r2], datetime(2026, 3, 16, 0, 5, tzinfo=timezone.utc)))
        # Long after season ends -> stays on final round R2 when no next season passed
        self.assertEqual(select_active_weekend([r1, r2], datetime(2026, 12, 20, 0, 0, tzinfo=timezone.utc)).round, 2)

    def test_standings_prefers_fresher_points_then_jolpica_on_tie(self) -> None:
        def make_bundle(src: str, pts: float, rnd: int) -> StandingsBundle:
            return StandingsBundle(
                season=2026,
                as_of_round=rnd,
                source=src,
                drivers=[
                    DriverStandingRow(1, pts, 1, "norris", "NOR", 1, "Lando", "Norris", "British", "mclaren", "McLaren", "#FF8000")
                ],
            )

        # ESPN updated after Race 2 (50 pts) while Jolpica is still at Race 1 (25 pts) -> ESPN wins
        best = choose_best_standings([make_bundle("jolpica", 25, 1), make_bundle("espn", 50, 2)], None, 2026)
        self.assertIsNotNone(best)
        self.assertEqual(best.source, "espn")

        # Once both have 50 pts -> Jolpica wins tie-breaker
        best2 = choose_best_standings([make_bundle("espn", 50, 2), make_bundle("jolpica", 50, 2)], None, 2026)
        self.assertIsNotNone(best2)
        self.assertEqual(best2.source, "jolpica")

    def test_livetiming_parser(self) -> None:
        by_num = {
            1: DriverMeta(code="NOR", number=1, given_name="Lando", family_name="Norris", team_id="mclaren", team_name="McLaren", team_color_hex="#FF8000"),
            3: DriverMeta(code="VER", number=3, given_name="Max", family_name="Verstappen", team_id="red_bull", team_name="Red Bull", team_color_hex="#3671C6"),
        }
        lines = {
            "3": {"Position": "2", "RacingNumber": "3", "BestLapTime": {"Value": "1:18.200"}, "GapToLeader": "+0.150", "NumberOfLaps": 24},
            "1": {"Position": "1", "RacingNumber": "1", "BestLapTime": {"Value": "1:18.050"}, "NumberOfLaps": 25},
        }
        rows = _parse_timing_data(lines, by_num, "FP1")
        self.assertEqual([r.driver_code for r in rows], ["NOR", "VER"])
        self.assertEqual(rows[0].time, "1:18.050")
        self.assertEqual(rows[1].gap, "+0.150")

    def test_refresh_hint_seconds(self) -> None:
        race = RaceWeekend(
            season=2026,
            round=1,
            race_name="Australian GP",
            official_name="Australian GP",
            circuit=CircuitInfo(id="albert_park", name="Albert Park"),
            is_sprint_weekend=False,
            date_start="2026-03-06",
            date_end="2026-03-08",
            sessions=[
                SessionInfo("FP1", "FP1", "Practice 1", "2026-03-06T01:30:00Z", "2026-03-06T02:30:00Z", status="pending")
            ],
        )
        self.assertEqual(compute_next_refresh_hint_seconds(race, datetime(2026, 3, 6, 2, 40, tzinfo=timezone.utc)), 600)
        race.sessions[0].status = "provisional"
        self.assertEqual(compute_next_refresh_hint_seconds(race, datetime(2026, 3, 6, 2, 45, tzinfo=timezone.utc)), 1800)


if __name__ == "__main__":
    unittest.main()
