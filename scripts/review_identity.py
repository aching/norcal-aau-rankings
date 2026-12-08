#!/usr/bin/env python3
"""Inspect and record human identity decisions from the generated audit.

Examples (all from repo root, after data_quality.py):
    python3 scripts/review_identity.py list --kind unclassified_fragment
    python3 scripts/review_identity.py show identity:abc123
    python3 scripts/review_identity.py approve identity:abc123 \
      --target-team-id 'example:14u' --reviewer Avery \
      --evidence 'https://official.example/team-page' --note 'Official roster link'

    python3 scripts/review_identity.py reject identity:abc123 \
      --reviewer Avery --note 'Distinct squads in the same registration'

Approval affects only the candidate's exact raw name AND division. It does not
merge a whole program, infer age continuity, or edit any raw provider result.
"""
import argparse
import json
import sqlite3
from datetime import datetime
from pathlib import Path

from storage import atomic_write_json
from team_identity import (REVIEW_CONFIG, load_reviewed_aliases,
                           validate_reviewed_alias, validate_review_payload)

ROOT = Path(__file__).resolve().parent.parent


def decisions(path=REVIEW_CONFIG):
    if not Path(path).exists():
        return {"version": 1, "decisions": []}
    return json.loads(Path(path).read_text(encoding="utf-8"))


def selected_candidate(report, candidate_id, raw_name=None):
    rows = [row for row in report["identity_candidates"]
            if row["candidate_id"] == candidate_id]
    if raw_name:
        rows = [row for row in rows if row["raw_name"] == raw_name]
    if not rows:
        raise ValueError("candidate/raw-label not found; refresh data_quality.py or use show exactly")
    if len(rows) > 1:
        raise ValueError("candidate has multiple raw labels; pass --raw-name exactly")
    return rows[0]


def record_decision(config_path, decision):
    """Atomically persist then validate the human decision (not the corpus)."""
    config_path = Path(config_path)
    payload = decisions(config_path)
    if payload.get("version") != 1:
        raise ValueError("unsupported identity-review config version")
    rows = payload["decisions"]
    rows[:] = [row for row in rows if not (
        row.get("candidate_id") == decision["candidate_id"]
        and row.get("raw_name") == decision["raw_name"])]
    rows.append(decision)
    # Validate the complete prospective document BEFORE replacing a valid
    # review history. Invalid evidence or aliases are never persisted.
    validate_review_payload(payload)
    atomic_write_json(config_path, payload)
    return decision


def _decision_row(rows, candidate_id, raw_name):
    return next((row for row in rows if row.get("candidate_id") == candidate_id
                 and row.get("raw_name") == raw_name), None)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", default=str(ROOT / "data/quality_reports/latest.json"))
    parser.add_argument("--db", default=str(ROOT / "data/aau.db"))
    parser.add_argument("--config", default=str(REVIEW_CONFIG))
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("list")
    listing.add_argument("--kind")
    listing.add_argument("--limit", type=int, default=100)
    show = commands.add_parser("show")
    show.add_argument("candidate_id")
    show.add_argument("--raw-name")
    approve = commands.add_parser("approve")
    approve.add_argument("candidate_id")
    approve.add_argument("--raw-name")
    approve.add_argument("--target-team-id", required=True)
    approve.add_argument("--evidence", required=True, action="append")
    approve.add_argument("--reviewer", required=True)
    approve.add_argument("--note", required=True)
    reject = commands.add_parser("reject")
    reject.add_argument("candidate_id")
    reject.add_argument("--raw-name")
    reject.add_argument("--reviewer", required=True)
    reject.add_argument("--note", required=True)
    args = parser.parse_args(argv)
    report = json.loads(Path(args.report).read_text(encoding="utf-8"))
    recorded = decisions(args.config)["decisions"]
    if args.command == "list":
        rows = [row for row in report["identity_candidates"]
                if not args.kind or row["kind"] == args.kind]
        for row in rows[:args.limit]:
            decision = _decision_row(recorded, row["candidate_id"], row["raw_name"])
            status = f" [{decision['status']}]" if decision else ""
            print(f"{row['candidate_id']} {row['kind']}: {row['raw_name']}"
                  f" | {row['division_hint']} | {row['team_id']}{status}")
        print(f"showing {min(args.limit, len(rows))} of {len(rows)} candidates")
        return
    if args.command == "show":
        row = selected_candidate(report, args.candidate_id, args.raw_name)
        print(json.dumps({**row, "decision": _decision_row(
            recorded, row["candidate_id"], row["raw_name"])}, indent=2))
        return
    row = selected_candidate(report, args.candidate_id, args.raw_name)
    decision = {
        "candidate_id": row["candidate_id"], "kind": row["kind"],
        "raw_name": row["raw_name"], "division_hint": row["division_hint"],
        "previous_team_id": row["team_id"], "reviewed_by": args.reviewer,
        "reviewed_at": datetime.now().astimezone().isoformat(),
        "note": args.note,
    }
    if args.command == "approve":
        validate_reviewed_alias(row["raw_name"], row["division_hint"],
                                args.target_team_id)
        if args.target_team_id == row["team_id"]:
            parser.error("target is already this exact label's canonical team")
        con = sqlite3.connect(f"file:{Path(args.db).resolve()}?mode=ro", uri=True)
        try:
            exists = con.execute("SELECT 1 FROM teams WHERE team_id=?",
                                 (args.target_team_id,)).fetchone()
        finally:
            con.close()
        if not exists:
            parser.error("target team must already exist in the database; no new identity inferred")
        decision.update(status="approved", action="merge_alias",
                        target_team_id=args.target_team_id,
                        evidence=args.evidence)
    else:
        decision.update(status="rejected", action="reject")
    record_decision(args.config, decision)
    print(json.dumps(decision, indent=2))
    if args.command == "approve":
        print("Next: python3 scripts/build_db.py && python3 scripts/data_quality.py "
              "&& python3 scripts/build_reports.py --refresh && "
              "python3 scripts/build_site.py && python3 scripts/build_organizers.py "
              "&& python3 scripts/build_clubs.py && python3 scripts/build_quality_site.py")


if __name__ == "__main__":
    main()
