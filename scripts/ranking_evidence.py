"""Reviewable championship and prestige evidence with scoped overrides.

An empty registry preserves existing detection. Overrides only affect their
specified source-qualified event, or event+division title. Verified/rejected
records require a public evidence URL and an explanatory note.
"""
import json
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config" / "ranking_evidence.json"


def load_registry(path=CONFIG):
    path = Path(path)
    if not path.exists():
        return {"version": 1, "event_overrides": {}, "title_overrides": {}}
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("version") != 1:
        raise ValueError("ranking evidence registry must use version 1")
    for kind in ("event_overrides", "title_overrides"):
        rules = data.get(kind)
        if not isinstance(rules, dict):
            raise ValueError(f"{kind} must be an object")
        for key, rule in rules.items():
            if kind == "event_overrides" and key.split(":", 1)[0] not in ("ee", "bt", "fb"):
                raise ValueError("event override must start ee:, bt:, or fb:")
            if kind == "title_overrides" and (not key.startswith("ee:") or "|" not in key):
                raise ValueError("title overrides are EE-scoped and must include |division")
            if not rule.get("note"):
                raise ValueError(f"{key} requires an explanatory note")
            url = str(rule.get("evidence_url") or "")
            if (urlsplit(url).scheme not in ("http", "https")
                    or not urlsplit(url).netloc):
                raise ValueError(f"{key} requires an http(s) evidence_url")
            if rule.get("status") not in ("reviewed", "verified", "rejected"):
                raise ValueError(f"{key} needs reviewed, verified, or rejected status")
            if "include" in rule and not isinstance(rule["include"], bool):
                raise ValueError(f"{key}.include must be boolean")
            if "prestige" in rule and not isinstance(rule["prestige"], bool):
                raise ValueError(f"{key}.prestige must be boolean")
    return data


def title_key(source, event_id, division):
    return f"{source}:{event_id}|{division or ''}"


def event_override(source, event_id, path=CONFIG):
    registry = load_registry(path)
    return registry["event_overrides"].get(f"{source}:{event_id}")


def title_override(source, event_id, division, path=CONFIG):
    return load_registry(path)["title_overrides"].get(
        title_key(source, event_id, division))


def event_decision(source, event_id, detected=False, path=CONFIG):
    rule = event_override(source, event_id, path=path)
    if not rule:
        return {"include": bool(detected), "status": "heuristic" if detected else "not_classified",
                "basis": "existing organizer/title detection", "override": None}
    return {"include": rule.get("prestige", rule.get(
                "include", False if rule.get("status") == "rejected" else bool(detected))),
            "status": rule.get("status", "reviewed"), "basis": rule["note"],
            "evidence_url": rule.get("evidence_url"), "override": rule}


def title_decision(source, event_id, division, path=CONFIG):
    rule = title_override(source, event_id, division, path=path)
    if not rule:
        return {"include": True, "status": "inferred",
                "basis": "last game in eligible championship bracket; review source evidence",
                "override": None}
    return {"include": rule.get("include", rule.get("status") != "rejected"),
            "status": rule.get("status", "reviewed"),
            "basis": rule["note"], "evidence_url": rule.get("evidence_url"),
            "override": rule}
