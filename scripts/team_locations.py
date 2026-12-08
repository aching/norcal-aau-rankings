"""Evidence-backed canonical team home locations, not tournament venues.

The scraped corpus does not contain team hometowns. Curated entries in
config/team_locations.json must cite an authoritative program/roster source;
unverified teams deliberately render as Unknown. Locations do not merge team
identities or infer club-wide aliases across cohorts. ``norcal: false`` is an
explicit research decision supported by that home-location evidence.
"""
import json
import re
from datetime import date
from pathlib import Path

DATA_FILE = Path(__file__).resolve().parents[1] / "config" / "team_locations.json"
UNKNOWN_LOCATION = {
    "city": None,
    "region": None,
    "state": None,
    "country": None,
    "norcal": None,
    "source_name": None,
    "source_url": None,
    "corroboration_name": None,
    "corroboration_url": None,
    "verified_on": None,
}
_SOURCE_KEYS = ("source_url", "corroboration_url")


def validate_locations(payload):
    """Validate external home evidence at build time; never guess fallbacks."""
    if not isinstance(payload, dict):
        raise ValueError("team locations must be a canonical-team-id object")
    result = {}
    for team_id, entry in payload.items():
        prefix = f"team location {team_id!r}"
        if not isinstance(team_id, str) or team_id != team_id.strip().lower():
            raise ValueError(f"{prefix}: ID must be normalized lowercase text")
        if not isinstance(entry, dict):
            raise ValueError(f"{prefix}: entry must be an object")
        for field in ("city", "region"):
            value = entry.get(field)
            if value is not None and (not isinstance(value, str)
                                      or not value.strip()):
                raise ValueError(f"{prefix}: {field} must be text or null")
        if not entry.get("city") and not entry.get("region"):
            raise ValueError(f"{prefix}: a sourced city or region is required")
        if not isinstance(entry.get("state"), str) or not entry["state"].strip():
            raise ValueError(f"{prefix}: state is required")
        if not re.fullmatch(r"[A-Z]{2}", entry["state"]):
            raise ValueError(f"{prefix}: state must be a two-letter code")
        if not isinstance(entry.get("norcal"), bool):
            raise ValueError(f"{prefix}: norcal must be explicitly true or false")
        date.fromisoformat(entry.get("verified_on", ""))
        if not entry.get("source_name"):
            raise ValueError(f"{prefix}: primary source name is required")
        for key in _SOURCE_KEYS:
            if entry.get(key) and not entry[key].startswith("https://"):
                raise ValueError(f"{prefix}: {key} must be an HTTPS source")
        if not entry.get("source_url"):
            raise ValueError(f"{prefix}: an authoritative primary source is required")
        result[team_id] = {**UNKNOWN_LOCATION, **entry}
    return result


def load_locations(path=DATA_FILE):
    with open(path, encoding="utf-8") as source:
        return validate_locations(json.load(source))


LOCATIONS = load_locations()
VERIFIED_NON_NORCAL_TEAMS = frozenset(
    team_id for team_id, entry in LOCATIONS.items()
    if entry["norcal"] is False)


def location_for(team_id):
    """Return an exact canonical-ID match or an explicitly unknown location."""
    return LOCATIONS.get(team_id, UNKNOWN_LOCATION)


def format_location(location):
    """Format verified city or regional evidence without inventing a home city."""
    city, state = location.get("city"), location.get("state")
    if not state:
        return "Unknown"
    if city:
        label = f"{city}, {state}"
    elif location.get("region"):
        label = f"{location['region']}, {state} (city unknown)"
    else:
        return "Unknown"
    country = location.get("country")
    if country and country not in ("US", "USA"):
        label += f", {country}"
    return label


def home_label(team_id):
    return format_location(location_for(team_id))
