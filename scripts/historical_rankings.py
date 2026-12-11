#!/usr/bin/env python3
"""Reconstruct bounded ranking-history artifacts without changing live rankings.

These are retrospective calculations using current identities and configuration.
They are not representations of site rankings as published on earlier dates.
The boys default and all existing ranking coefficients remain unchanged.
"""
import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path

from backtest_rankings import LEVELS, export_cutoff
from ranking_release import fingerprints
from storage import atomic_write_json
from team_analytics import _number

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "aau.db"
OUT = ROOT / "data" / "team_history"


def history_board(rows, cutoff, level, gender="boys"):
    """Validate one complete cutoff export and retain reproducible rank facts."""
    if gender not in ("boys", "girls"):
        raise ValueError("history requires an explicit boys or girls scope")
    teams = {}
    ranks = set()
    for row in rows:
        components = row.get("components") or {}
        if components.get("as_of") != cutoff:
            raise ValueError(f"history contains mixed as-of dates for {level}: {cutoff}")
        rank = int(row.get("rank") or 0)
        team = str(row.get("team") or "")
        score = _number(row.get("score"))
        if rank <= 0 or not team or score is None:
            raise ValueError(f"invalid ranked row at {level} {cutoff}: {team}")
        if team in teams or rank in ranks:
            raise ValueError(f"duplicate team or rank at {level} {cutoff}: {team}")
        teams[team] = {"rank": rank, "score": score, "sos": _number(components.get("sos"))}
        ranks.add(rank)
    return {"as_of": cutoff, "gender": gender,
            "model_command": [f"--level={level}", "--last=15", f"--{gender}-only",
                              f"--as-of={cutoff}", "--dump-scores"],
            "teams": teams}


def capture_history(db=DB, cutoffs=("2026-10-01", "2026-11-01"), cohorts=None,
                    gender="boys", out_dir=OUT, repo=ROOT, export_fn=export_cutoff):
    cohorts = cohorts or LEVELS
    unknown = set(cohorts) - set(LEVELS)
    if unknown:
        raise ValueError(f"unknown cohorts: {sorted(unknown)}")
    for cutoff in cutoffs:
        day = date.fromisoformat(cutoff)
        if day > date.today():
            raise ValueError(f"future rankings are not historical archives: {cutoff}")
    provenance = fingerprints(repo=repo)
    outputs = []
    for cohort in cohorts:
        path = Path(out_dir) / gender / f"{cohort}.json" if gender == "girls" else Path(out_dir) / f"{cohort}.json"
        existing = None
        if path.exists():
            existing = json.loads(path.read_text(encoding="utf-8"))
            if existing.get("cohort") != cohort or existing.get("gender") != gender:
                raise ValueError(f"scope mismatch in existing history: {path}")
        boards = dict((existing or {}).get("boards") or {})
        for cutoff in cutoffs:
            level = LEVELS[cohort]
            rows = export_fn(db, level, cutoff, args=(), gender=gender)
            boards[cutoff] = history_board(rows, cutoff, level, gender)
            print(f"{gender} {cohort} {cutoff}: {len(rows)} reconstructed ranks",
                  file=sys.stderr, flush=True)
        payload = {"schema_version": 1, "cohort": cohort, "gender": gender,
                   "generated_at": datetime.now().astimezone().isoformat(),
                   "limitation": "retrospective calculations with current corpus, identities and configuration; not contemporaneously published rankings",
                   "input_fingerprints": provenance, "boards": dict(sorted(boards.items()))}
        atomic_write_json(path, payload)
        outputs.append(path)
    return outputs


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=str(DB))
    parser.add_argument("--cutoffs", default="2026-10-01,2026-11-01")
    parser.add_argument("--cohorts", default=",".join(LEVELS))
    parser.add_argument("--gender", choices=("boys", "girls"), default="boys")
    parser.add_argument("--out", default=str(OUT))
    args = parser.parse_args(argv)
    cohorts = [value.strip() for value in args.cohorts.split(",") if value.strip()]
    try:
        outputs = capture_history(args.db, args.cutoffs.split(","), cohorts,
                                  args.gender, args.out)
    except ValueError as error:
        parser.error(str(error))
    for path in outputs:
        print(path)


if __name__ == "__main__":
    main()
