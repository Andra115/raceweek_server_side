"""Configuration, constants, and fallback metadata for the F1 data pipeline."""

from __future__ import annotations

import os
from datetime import datetime, timezone

SCHEMA_VERSION = 1

DEFAULT_PAGES_BASE_URL = os.environ.get(
    "F1_PAGES_BASE_URL",
    "https://andra115.github.io/raceweek_server_side",
).rstrip("/")

USER_AGENT = (
    "RaceweekF1Pipeline/1.0 "
    "(+https://github.com/Andra115/raceweek_server_side)"
)

REQUEST_TIMEOUT_SECONDS = 20.0
MAX_RETRIES = 2

# Canonical session ordering within a Grand Prix weekend
SESSION_ORDER = ["FP1", "FP2", "FP3", "SQ", "SPRINT", "QUALI", "RACE"]

SESSION_LABELS = {
    "FP1": ("FP1", "Practice 1", 60),
    "FP2": ("FP2", "Practice 2", 60),
    "FP3": ("FP3", "Practice 3", 60),
    "SQ": ("SQ", "Sprint Qualifying", 45),
    "SPRINT": ("SPRINT", "Sprint", 45),
    "QUALI": ("QUALI", "Qualifying", 60),
    "RACE": ("RACE", "Race", 120),
}

# How long after a race ends before rolling `current.json` to the NEXT round (hours).
# Keeping it at 18h lets fans see Sunday's race results through Sunday night / Monday morning.
POST_RACE_HOLD_HOURS = int(os.environ.get("F1_POST_RACE_HOLD_HOURS", "18"))

# Fallback team colors (hex with #) used when an API doesn't return `team_colour`.
TEAM_COLOR_MAP: dict[str, str] = {
    "red_bull": "#3671C6",
    "red bull": "#3671C6",
    "red bull racing": "#3671C6",
    "mclaren": "#FF8000",
    "ferrari": "#E80020",
    "mercedes": "#27F4D2",
    "aston_martin": "#229971",
    "aston martin": "#229971",
    "alpine": "#0093CC",
    "alpine f1 team": "#0093CC",
    "williams": "#64C4FF",
    "rb": "#6692FF",
    "racing_bulls": "#6692FF",
    "racing bulls": "#6692FF",
    "rb f1 team": "#6692FF",
    "visa cash app rb": "#6692FF",
    "haas": "#B6BABD",
    "haas f1 team": "#B6BABD",
    "sauber": "#52E252",
    "kick sauber": "#52E252",
    "stake f1 team kick sauber": "#52E252",
    "audi": "#F50537",
    "audi f1 team": "#F50537",
    "cadillac": "#AAAAAD",
    "cadillac f1 team": "#AAAAAD",
}

# Fallback circuit ID normalization (maps country/locality/slug variants -> Ergast/Jolpica circuitId
# which matches the Android app's track drawable names).
CIRCUIT_ID_ALIASES: dict[str, str] = {
    "melbourne": "albert_park",
    "australia": "albert_park",
    "albert park": "albert_park",
    "shanghai": "shanghai",
    "china": "shanghai",
    "suzuka": "suzuka",
    "japan": "suzuka",
    "sakhir": "bahrain",
    "bahrain": "bahrain",
    "jeddah": "jeddah",
    "saudi arabia": "jeddah",
    "miami": "miami",
    "imola": "imola",
    "emilia romagna": "imola",
    "monaco": "monaco",
    "monte carlo": "monaco",
    "barcelona": "catalunya",
    "catalunya": "catalunya",
    "montreal": "villeneuve",
    "canada": "villeneuve",
    "spielberg": "red_bull_ring",
    "austria": "red_bull_ring",
    "silverstone": "silverstone",
    "great britain": "silverstone",
    "united kingdom": "silverstone",
    "spa": "spa",
    "spa-francorchamps": "spa",
    "belgium": "spa",
    "budapest": "hungaroring",
    "hungary": "hungaroring",
    "zandvoort": "zandvoort",
    "netherlands": "zandvoort",
    "monza": "monza",
    "italy": "monza",
    "madrid": "madring",
    "madring": "madring",
    "baku": "baku",
    "azerbaijan": "baku",
    "singapore": "marina_bay",
    "marina bay": "marina_bay",
    "austin": "americas",
    "cota": "americas",
    "mexico city": "rodriguez",
    "mexico": "rodriguez",
    "sao paulo": "interlagos",
    "são paulo": "interlagos",
    "brazil": "interlagos",
    "interlagos": "interlagos",
    "las vegas": "vegas",
    "lusail": "losail",
    "losail": "losail",
    "doha": "losail",
    "qatar": "losail",
    "yas marina": "yas_marina",
    "abu dhabi": "yas_marina",
    "portimao": "portimao",
    "portimão": "portimao",
    "algarve": "portimao",
    "portugal": "portimao",
    "istanbul": "istanbul",
    "turkey": "istanbul",
}

# Canonical full track names (used when backup schedule feeds only provide a city/locality)
CIRCUIT_DISPLAY_NAMES: dict[str, str] = {
    "albert_park": "Albert Park Circuit",
    "americas": "Circuit of the Americas",
    "bahrain": "Bahrain International Circuit",
    "baku": "Baku City Circuit",
    "catalunya": "Circuit de Barcelona-Catalunya",
    "hungaroring": "Hungaroring",
    "imola": "Autodromo Enzo e Dino Ferrari",
    "interlagos": "Interlagos Circuit",
    "istanbul": "Istanbul Park",
    "jeddah": "Jeddah Corniche Circuit",
    "losail": "Lusail International Circuit",
    "madring": "Circuito de Madring",
    "marina_bay": "Marina Bay Street Circuit",
    "miami": "Miami International Autodrome",
    "monaco": "Circuit de Monaco",
    "monza": "Autodromo Nazionale Monza",
    "portimao": "Algarve International Circuit",
    "red_bull_ring": "Red Bull Ring",
    "rodriguez": "Autódromo Hermanos Rodríguez",
    "sepang": "Sepang International Circuit",
    "shanghai": "Shanghai International Circuit",
    "silverstone": "Silverstone Circuit",
    "spa": "Circuit de Spa-Francorchamps",
    "suzuka": "Suzuka Circuit",
    "vegas": "Las Vegas Strip Circuit",
    "villeneuve": "Circuit Gilles Villeneuve",
    "yas_marina": "Yas Marina Circuit",
    "zandvoort": "Circuit Zandvoort",
}

# Static 2026 baseline driver fallback (used ONLY if OpenF1 + F1 LiveTiming + Jolpica all fail)
STATIC_DRIVER_FALLBACK: dict[str, dict] = {
    "VER": {"number": 3, "givenName": "Max", "familyName": "Verstappen", "teamId": "red_bull", "teamName": "Red Bull", "teamColorHex": "#3671C6"},
    "HAD": {"number": 6, "givenName": "Isack", "familyName": "Hadjar", "teamId": "red_bull", "teamName": "Red Bull", "teamColorHex": "#3671C6"},
    "NOR": {"number": 1, "givenName": "Lando", "familyName": "Norris", "teamId": "mclaren", "teamName": "McLaren", "teamColorHex": "#FF8000"},
    "PIA": {"number": 81, "givenName": "Oscar", "familyName": "Piastri", "teamId": "mclaren", "teamName": "McLaren", "teamColorHex": "#FF8000"},
    "LEC": {"number": 16, "givenName": "Charles", "familyName": "Leclerc", "teamId": "ferrari", "teamName": "Ferrari", "teamColorHex": "#E80020"},
    "HAM": {"number": 44, "givenName": "Lewis", "familyName": "Hamilton", "teamId": "ferrari", "teamName": "Ferrari", "teamColorHex": "#E80020"},
    "RUS": {"number": 63, "givenName": "George", "familyName": "Russell", "teamId": "mercedes", "teamName": "Mercedes", "teamColorHex": "#27F4D2"},
    "ANT": {"number": 12, "givenName": "Kimi", "familyName": "Antonelli", "teamId": "mercedes", "teamName": "Mercedes", "teamColorHex": "#27F4D2"},
    "ALO": {"number": 14, "givenName": "Fernando", "familyName": "Alonso", "teamId": "aston_martin", "teamName": "Aston Martin", "teamColorHex": "#229971"},
    "STR": {"number": 18, "givenName": "Lance", "familyName": "Stroll", "teamId": "aston_martin", "teamName": "Aston Martin", "teamColorHex": "#229971"},
    "GAS": {"number": 10, "givenName": "Pierre", "familyName": "Gasly", "teamId": "alpine", "teamName": "Alpine", "teamColorHex": "#0093CC"},
    "COL": {"number": 43, "givenName": "Franco", "familyName": "Colapinto", "teamId": "alpine", "teamName": "Alpine", "teamColorHex": "#0093CC"},
    "ALB": {"number": 23, "givenName": "Alexander", "familyName": "Albon", "teamId": "williams", "teamName": "Williams", "teamColorHex": "#64C4FF"},
    "SAI": {"number": 55, "givenName": "Carlos", "familyName": "Sainz", "teamId": "williams", "teamName": "Williams", "teamColorHex": "#64C4FF"},
    "LAW": {"number": 30, "givenName": "Liam", "familyName": "Lawson", "teamId": "rb", "teamName": "Racing Bulls", "teamColorHex": "#6692FF"},
    "LIN": {"number": 41, "givenName": "Arvid", "familyName": "Lindblad", "teamId": "rb", "teamName": "Racing Bulls", "teamColorHex": "#6692FF"},
    "OCO": {"number": 31, "givenName": "Esteban", "familyName": "Ocon", "teamId": "haas", "teamName": "Haas F1 Team", "teamColorHex": "#B6BABD"},
    "BEA": {"number": 87, "givenName": "Oliver", "familyName": "Bearman", "teamId": "haas", "teamName": "Haas F1 Team", "teamColorHex": "#B6BABD"},
    "HUL": {"number": 27, "givenName": "Nico", "familyName": "Hulkenberg", "teamId": "audi", "teamName": "Audi", "teamColorHex": "#F50537"},
    "BOR": {"number": 5, "givenName": "Gabriel", "familyName": "Bortoleto", "teamId": "audi", "teamName": "Audi", "teamColorHex": "#F50537"},
    "PER": {"number": 11, "givenName": "Sergio", "familyName": "Perez", "teamId": "cadillac", "teamName": "Cadillac", "teamColorHex": "#AAAAAD"},
    "BOT": {"number": 77, "givenName": "Valtteri", "familyName": "Bottas", "teamId": "cadillac", "teamName": "Cadillac", "teamColorHex": "#AAAAAD"},
}


def resolve_team_color(team_id: str | None, team_name: str | None, raw_hex: str | None = None) -> str:
    """Return normalized '#RRGGBB' color hex."""
    if raw_hex:
        cleaned = raw_hex.strip().lstrip("#")
        if len(cleaned) == 6 and all(c in "0123456789abcdefABCDEF" for c in cleaned):
            return f"#{cleaned.upper()}"
    for candidate in (team_id, team_name):
        if not candidate:
            continue
        key = candidate.strip().lower()
        if key in TEAM_COLOR_MAP:
            return TEAM_COLOR_MAP[key]
        for map_key, color in TEAM_COLOR_MAP.items():
            if map_key in key or key in map_key:
                return color
    return "#888888"


def normalize_circuit_id(circuit_id: str | None, locality: str | None = None, country: str | None = None) -> str:
    """Normalize circuit identifiers to Ergast/Jolpica lowercase snake_case format."""
    if circuit_id:
        raw_spaces = circuit_id.strip().lower().replace("-", " ").replace("_", " ")
        cid = raw_spaces.replace(" ", "_")
        if raw_spaces in CIRCUIT_ID_ALIASES:
            return CIRCUIT_ID_ALIASES[raw_spaces]
        if cid in CIRCUIT_ID_ALIASES:
            return CIRCUIT_ID_ALIASES[cid]
        if cid and cid != "unknown":
            return cid
    for candidate in (locality, country):
        if candidate:
            key = candidate.strip().lower().replace("-", " ").replace("_", " ")
            if key in CIRCUIT_ID_ALIASES:
                return CIRCUIT_ID_ALIASES[key]
    return "unknown"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def format_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_utc(value: str | None) -> datetime | None:
    if not value:
        return None
    text = value.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None
