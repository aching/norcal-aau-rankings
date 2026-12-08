#!/usr/bin/env python3
"""Export detected championships/prestige events with review evidence."""
import argparse
import json
import sqlite3
from datetime import date, datetime
from pathlib import Path
from urllib.parse import quote, urlencode

from data_quality import ranking_exclusions
from rank_teams import prestige_events, title_events
from ranking_evidence import (CONFIG, event_decision, load_registry,
                              title_decision)
from storage import atomic_write_json

ROOT = Path(__file__).resolve().parent.parent


def _ee_url(event_id, slug, team_slug=None, dt=None):
    if not slug:
        return ""  # never invent a tournament-slug/schedule URL
    base = f"https://basketball.exposureevents.com/{quote(str(event_id), safe='')}/{quote(slug, safe='')}"
    if team_slug and dt:
        return base + "/teams/" + quote(str(team_slug), safe="") + "?" + urlencode({"divisionteamid": str(dt)})
    return base + "/schedule"


def make_report(con, min_title_teams=8, as_of=None):
    as_of = as_of or date.today().isoformat()
    cur = con.cursor()
    ee = {str(row[0]): (row[1], row[2]) for row in cur.execute(
        "SELECT tournament_id,slug,title FROM ee_tournaments")}
    bt = {str(row[0]): row[1] for row in cur.execute("SELECT event_id,name FROM bt_events")}
    d_ee, d_bt = prestige_events(cur, respect_registry=False)
    events = []
    for source, event_id in sorted([("ee", x) for x in d_ee] + [("bt", x) for x in d_bt]):
        decision = event_decision(source, event_id, detected=True)
        slug, name = ee.get(event_id, ("", event_id)) if source == "ee" else ("", bt.get(event_id, event_id))
        source_url = (_ee_url(event_id, slug) if source == "ee"
                      else f"https://bracketteam.com/event/{quote(str(event_id), safe='')}")
        if decision.get("evidence_url"):
            source_url = decision["evidence_url"]
        events.append({"event_id": f"{source}:{event_id}", "name": name,
                       "source_url": source_url, **decision})
    # Add explicit registry-only records, including a review that confirmed an
    # event that organizer/title heuristics had not detected.
    for key in load_registry()["event_overrides"]:
        if key in {row["event_id"] for row in events}:
            continue
        source, event_id = key.split(":", 1)
        decision = event_decision(source, event_id, detected=False)
        slug, name = ee.get(event_id, ("", event_id)) if source == "ee" else ("", bt.get(event_id, event_id))
        fallback = (_ee_url(event_id, slug) if source == "ee" else
                    f"https://bracketteam.com/event/{quote(str(event_id), safe='')}")
        events.append({"event_id": key, "name": name,
                       "source_url": decision.get("evidence_url") or fallback, **decision})
    raw_titles = title_events(cur, min_teams=min_title_teams,
                             excluded_games=ranking_exclusions(cur),
                             as_of=as_of, respect_registry=False)
    rows = []
    for team_id in sorted(raw_titles):
        for detected in raw_titles[team_id]:
            event_id = str(detected["tid"])
            slug, name = ee.get(event_id, ("", event_id))
            decision = title_decision("ee", event_id, detected["div"])
            source_url = decision.get("evidence_url") or _ee_url(
                event_id, slug, detected.get("slug"), detected.get("dt"))
            rows.append({"event_id": event_id, "event_name": name,
                         "team_id": team_id, "division": detected["div"],
                         "role": detected["role"], "date": detected["date"],
                         "final_game_id": str(detected.get("final_game_id") or ""),
                         "evidence_url": source_url, "basis": decision["basis"],
                         "status": decision["status"],
                         "used_in_ranking": decision["include"],
                         "detection": "last eligible championship-family result after >=8 teams on >=2 dates"})
    rows.sort(key=lambda row: (row["event_id"], row["division"], row["team_id"], row["role"]))
    return {
        "schema_version": 1, "as_of": as_of,
        "generated_at": datetime.now().astimezone().isoformat(),
        "registry": str(CONFIG.relative_to(ROOT)),
        "registry_version": load_registry()["version"],
        "policy": {
            "preserves_legacy_detection_without_overrides": True,
            "prestige_event_multiplier_scope": "wins at qualifying EE/BT events, including pool play",
            "championship_detection": "heuristic candidate until reviewed; last game is not independent official confirmation",
        },
        "summary": {"prestige_events": len(events), "title_records": len(rows),
                    "inferred_title_records": sum(row["status"] == "inferred" for row in rows),
                    "excluded_title_records": sum(not row["used_in_ranking"] for row in rows)},
        "events": events, "titles": rows,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=str(ROOT / "data/aau.db"))
    parser.add_argument("--out", default=str(ROOT / "data/quality_reports/ranking_evidence.json"))
    parser.add_argument("--as-of", default=date.today().isoformat())
    args = parser.parse_args(argv)
    con = sqlite3.connect(f"file:{Path(args.db).resolve()}?mode=ro", uri=True)
    try:
        report = make_report(con, as_of=args.as_of)
    finally:
        con.close()
    atomic_write_json(args.out, report)
    print(json.dumps(report["summary"], indent=2))


if __name__ == "__main__":
    main()
