"""Canonical data structures for the v1 JSON output schema."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class DriverMeta:
    code: str
    number: int | None = None
    driver_id: str = ""
    given_name: str = ""
    family_name: str = ""
    nationality: str = ""
    team_id: str = ""
    team_name: str = ""
    team_color_hex: str = "#888888"
    headshot_url: str | None = None


@dataclass
class CircuitInfo:
    id: str
    name: str
    locality: str = ""
    country: str = ""
    lat: float | None = None
    lng: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "locality": self.locality,
            "country": self.country,
            "lat": self.lat,
            "lng": self.lng,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CircuitInfo":
        return cls(
            id=str(data.get("id", "unknown")),
            name=str(data.get("name", "")),
            locality=str(data.get("locality", "")),
            country=str(data.get("country", "")),
            lat=data.get("lat"),
            lng=data.get("lng"),
        )


@dataclass
class SessionResultRow:
    position: int
    driver_code: str
    driver_number: int | None = None
    given_name: str = ""
    family_name: str = ""
    team_id: str = ""
    team_name: str = ""
    team_color_hex: str = "#888888"
    headshot_url: str | None = None
    time: str | None = None
    gap: str | None = None
    points: float = 0.0
    status: str = "Finished"
    laps: int | None = None
    q1: str | None = None
    q2: str | None = None
    q3: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "position": self.position,
            "driverCode": self.driver_code,
            "driverNumber": self.driver_number,
            "givenName": self.given_name,
            "familyName": self.family_name,
            "teamId": self.team_id,
            "teamName": self.team_name,
            "teamColorHex": self.team_color_hex,
            "headshotUrl": self.headshot_url,
            "time": self.time,
            "gap": self.gap,
            "points": self.points,
            "status": self.status,
            "laps": self.laps,
        }
        if self.q1 or self.q2 or self.q3:
            out["q1"] = self.q1
            out["q2"] = self.q2
            out["q3"] = self.q3
        return out

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "SessionResultRow":
        return cls(
            position=int(d.get("position", 0)),
            driver_code=str(d.get("driverCode", "???")),
            driver_number=d.get("driverNumber"),
            given_name=str(d.get("givenName", "")),
            family_name=str(d.get("familyName", "")),
            team_id=str(d.get("teamId", "")),
            team_name=str(d.get("teamName", "")),
            team_color_hex=str(d.get("teamColorHex", "#888888")),
            headshot_url=d.get("headshotUrl"),
            time=d.get("time"),
            gap=d.get("gap"),
            points=float(d.get("points", 0.0) or 0.0),
            status=str(d.get("status", "Finished")),
            laps=d.get("laps"),
            q1=d.get("q1"),
            q2=d.get("q2"),
            q3=d.get("q3"),
        )


@dataclass
class SessionInfo:
    key: str  # FP1, FP2, FP3, SQ, SPRINT, QUALI, RACE
    label: str
    name: str
    start_time_utc: str
    end_time_estimate_utc: str
    status: str = "upcoming"  # upcoming | live | pending | provisional | official
    result_source: str | None = None
    result_updated_at: str | None = None
    results: list[SessionResultRow] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "name": self.name,
            "startTimeUtc": self.start_time_utc,
            "endTimeEstimateUtc": self.end_time_estimate_utc,
            "status": self.status,
            "resultSource": self.result_source,
            "resultUpdatedAt": self.result_updated_at,
            "top3": [r.to_dict() for r in self.results[:3]],
            "results": [r.to_dict() for r in self.results],
        }


@dataclass
class RaceWeekend:
    season: int
    round: int
    race_name: str
    official_name: str
    circuit: CircuitInfo
    is_sprint_weekend: bool
    date_start: str
    date_end: str
    sessions: list[SessionInfo] = field(default_factory=list)
    podium: list[dict[str, Any]] = field(default_factory=list)
    completed: bool = False


@dataclass
class DriverStandingRow:
    position: int
    points: float
    wins: int
    driver_id: str
    code: str
    number: int | None
    given_name: str
    family_name: str
    nationality: str
    team_id: str
    team_name: str
    team_color_hex: str
    headshot_url: str | None = None
    poles: int = 0
    podiums: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "position": self.position,
            "points": self.points,
            "wins": self.wins,
            "poles": self.poles,
            "podiums": self.podiums,
            "driverId": self.driver_id,
            "code": self.code,
            "number": self.number,
            "givenName": self.given_name,
            "familyName": self.family_name,
            "nationality": self.nationality,
            "teamId": self.team_id,
            "teamName": self.team_name,
            "teamColorHex": self.team_color_hex,
            "headshotUrl": self.headshot_url,
        }


@dataclass
class ConstructorStandingRow:
    position: int
    points: float
    wins: int
    team_id: str
    name: str
    nationality: str
    team_color_hex: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "position": self.position,
            "points": self.points,
            "wins": self.wins,
            "teamId": self.team_id,
            "name": self.name,
            "nationality": self.nationality,
            "teamColorHex": self.team_color_hex,
        }


@dataclass
class StandingsBundle:
    season: int
    as_of_round: int
    source: str
    drivers: list[DriverStandingRow] = field(default_factory=list)
    constructors: list[ConstructorStandingRow] = field(default_factory=list)
