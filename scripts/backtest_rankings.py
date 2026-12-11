#!/usr/bin/env python3
"""Walk-forward ranking evaluation against transparent simple baselines.

Examples (read-only corpus; subprocesses reconstruct historical cutoffs):
    python3 scripts/backtest_rankings.py --cutoffs 2026-11-01
    python3 scripts/backtest_rankings.py --cutoffs 2026-10-01,2026-11-01 --horizon 30

Only later games between two teams rated at a cutoff are outcome-comparisons.
Win-percentage ties are retained in the denominator report, not silently
counted as correct. No score is represented as a calibrated probability.
"""
import argparse
import json
import math
import sqlite3
import subprocess
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

from data_quality import game_key, game_records, ranking_exclusions
from storage import atomic_write_json

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data/aau.db"
OUT = ROOT / "data/quality_reports"
LEVELS = {"11u": "11u,5th", "12u": "12u,6th", "13u": "13u,7th",
          "14u": "14u,8th", "15u": "15u,9th"}


def export_cutoff(db, level, cutoff, args=(), gender="boys"):
    if gender not in ("boys", "girls"):
        raise ValueError("gender must be boys or girls")
    command = [sys.executable, str(ROOT / "scripts/rank_teams.py"),
               "--db", str(db), "--level", level, "--last", "15",
               f"--{gender}-only", "--as-of", cutoff, "--dump-scores", *args]
    result = subprocess.run(command, cwd=ROOT, check=True,
                            stdout=subprocess.PIPE, text=True)
    exports = []
    for line in result.stdout.splitlines():
        if line.startswith("{"):
            exports.append(json.loads(line))
    return exports


def future_results(cur, cutoff, end, excluded=None):
    """Actual outcomes wholly after the training cutoff, through horizon end."""
    excluded = ranking_exclusions(cur) if excluded is None else excluded
    result = []
    db_future = []
    for record in game_records(cur):
        if (not record["date"] or not cutoff < record["date"] <= end
                or record["key"] in excluded or len(record["teams"]) != 2
                or record["winner_id"] not in record["teams"]):
            continue
        db_future.append({"key": list(record["key"]), "date": record["date"],
                          "teams": list(record["teams"]),
                          "winner_id": record["winner_id"]})
    return db_future


def _baselines(exported, elo_k=24):
    current, win_pct = {}, {}
    games = {}
    for row in sorted(exported, key=lambda row: row["team"]):
        team = row["team"]
        current[team] = -float(row["rank"])
        record = row["components"]["window_record"]
        win_pct[team] = (record["wins"] / record["games"]
                         if record["games"] else 0.0)
        for game in row["components"].get("per_game") or []:
            opponent = game.get("opponent_id")
            if not opponent:
                continue
            key = (game_key(game["source"], game["event_id"], game["game_id"]),
                   tuple(sorted((team, opponent))))
            # The same fixture appears from both teams' perspectives in many
            # boards. Use one orientation only, independent of SQL row order.
            games[key] = (game["date"], team, opponent, bool(game["won"]))
    ratings = defaultdict(lambda: 1500.0)
    for _, team, opponent, won in sorted(games.values()):
        if team == opponent:
            continue
        # Orient the Elo update to the winner, avoiding asymmetric rounding.
        winner, loser = (team, opponent) if won else (opponent, team)
        expected = 1.0 / (1.0 + 10.0 ** ((ratings[loser] - ratings[winner]) / 400.0))
        update = elo_k * (1.0 - expected)
        ratings[winner] += update
        ratings[loser] -= update
    return {"composite": current, "win_percentage": win_pct, "elo": dict(ratings)}


def evaluate(exported, results, elo_k=24):
    """Evaluate one cohort/cutoff; input exports and results are not mutated."""
    scores = _baselines(exported, elo_k=elo_k)
    comparison_records, seen = [], set()
    for result in results:
        teams = tuple(result["teams"])
        if len(teams) != 2 or teams[0] == teams[1]:
            continue
        pair = tuple(sorted(teams))
        if any(team not in scores["composite"] for team in pair):
            continue
        key = tuple(result["key"])
        if key in seen:
            continue
        seen.add(key)
        comparison_records.append(result)
    evaluations = {}
    for model, ratings in scores.items():
        evaluated = correct = tied = 0
        for result in comparison_records:
            winner = result["winner_id"]
            loser = next(team for team in result["teams"] if team != winner)
            if ratings[winner] == ratings[loser]:
                tied += 1
                continue
            evaluated += 1
            correct += int(ratings[winner] > ratings[loser])
        evaluations[model] = {
            "evaluated": evaluated, "correct": correct,
            "incorrect": evaluated - correct, "tied": tied,
            "potential_comparisons": len(comparison_records),
            "accuracy": correct / evaluated if evaluated else None,
            "coverage": evaluated / len(comparison_records) if comparison_records else None,
        }
    return {
        "method": "rank/winner comparison on strictly later games; strictly greater rating predicts winner",
        "evaluated_games": comparison_records,
        "models": evaluations,
    }


def _future_from_test(results, rated, cutoff, end):
    return [row for row in results if cutoff < row["date"] <= end
            and set(row["teams"]).issubset(rated)]


def render_report(report):
    lines = ["# Walk-forward ranking evaluation", "",
             f"Generated: {report['generated_at']}", "",
             "Each cutoff excludes later games from its training board. Comparisons use strictly later games between two rated teams. "
             "This is not calibrated win-probability evaluation. Tie counts and comparison denominators are explicit.", "",
             "**Limitations:** current identity aliases, location and event-tier configuration are used at historical cutoffs. "
             "Recent identity corrections may therefore revise historical teams. Small samples are descriptive, not proof that one model is better.", "",
             "| Cohort | Cutoff | Horizon end | Model | Correct / evaluated | Accuracy | Ties | Coverage |",
             "|---|---|---|---|---:|---:|---:|---:|"]
    for cell in report["cells"]:
        for model, values in cell["evaluation"]["models"].items():
            accuracy = (f"{values['accuracy']:.1%}" if values["accuracy"] is not None else "—")
            coverage = (f"{values['coverage']:.1%}" if values["coverage"] is not None else "—")
            lines.append(f"| {cell['cohort']} | {cell['cutoff']} | {cell['evaluation_end']} "
                         f"| {model} | {values['correct']} / {values['evaluated']} "
                         f"| {accuracy} | {values['tied']} | {coverage} |")
    lines += ["", "## Combined pairwise outcomes", "",
              "| Model | Correct / evaluated | Accuracy | Ties |",
              "|---|---:|---:|---:|"]
    for model, values in report["overall"].items():
        accuracy = f"{values['accuracy']:.1%}" if values["accuracy"] is not None else "—"
        lines.append(f"| {model} | {values['correct']} / {values['evaluated']} | {accuracy} | {values['tied']} |")
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=str(DB))
    parser.add_argument("--cohorts", default=",".join(LEVELS))
    parser.add_argument("--cutoffs", default="2026-10-01,2026-11-01")
    parser.add_argument("--horizon", type=int, default=30)
    parser.add_argument("--elo-k", type=float, default=24)
    parser.add_argument("--today", default=date.today().isoformat(),
                    help="cap observation window for a reproducible evaluation")
    parser.add_argument("--out", default=str(OUT))
    parser.add_argument("--rank-arg", action="append", default=(),
                    help="extra rank_teams argument (repeat; for ablation tests only)")
    args = parser.parse_args(argv)
    if args.horizon < 1 or args.elo_k <= 0:
        parser.error("--horizon and --elo-k must be positive")
    try:
        today = date.fromisoformat(args.today)
        cutoffs = [date.fromisoformat(value) for value in args.cutoffs.split(",") if value]
    except ValueError:
        parser.error("dates must be ISO YYYY-MM-DD")
    levels = [cohort.strip() for cohort in args.cohorts.split(",") if cohort.strip()]
    unknown = set(levels) - set(LEVELS)
    if unknown or not levels or not cutoffs:
        parser.error("unknown/empty cohorts or cutoffs")
    db_future = sqlite3.connect(f"file:{Path(args.db).resolve()}?mode=ro", uri=True)
    cells = []
    try:
        for cutoff in cutoffs:
            end = min(cutoff + timedelta(days=args.horizon), today)
            cutoff_text = cutoff.isoformat()
            if end <= cutoff:
                continue
            excluded = ranking_exclusions(db_future)
            for cohort in levels:
                exported = export_cutoff(args.db, LEVELS[cohort], cutoff_text,
                                         args=args.rank_arg)
                rated = {row["team"] for row in exported}
                candidates = _future_from_test(
                    future_results(db_future, cutoff_text, end.isoformat(), excluded),
                    rated, cutoff_text, end.isoformat())
                evaluated = evaluate(exported, candidates, elo_k=args.elo_k)
                evaluated.pop("evaluated_games")  # source IDs stay in the DB; report aggregates only
                cells.append({"cohort": cohort, "cutoff": cutoff_text,
                              "evaluation_end": end.isoformat(),
                              "rated_teams": len(exported),
                              "evaluation": evaluated})
                print(f"{cohort} {cutoff_text}: {len(exported)} rated, "
                      f"{len(candidates)} later comparisons", file=sys.stderr)
    finally:
        db_future.close()
    overall = {}
    for model in ("composite", "win_percentage", "elo"):
        combined = {key: sum(cell["evaluation"]["models"][model][key] for cell in cells)
                    for key in ("evaluated", "correct", "incorrect", "tied", "potential_comparisons")}
        combined["accuracy"] = (combined["correct"] / combined["evaluated"]
                                if combined["evaluated"] else None)
        combined["coverage"] = (combined["evaluated"] / combined["potential_comparisons"]
                                if combined["potential_comparisons"] else None)
        overall[model] = combined
    report = {
        "schema_version": 1, "generated_at": date.today().isoformat(),
        "as_of": args.today, "horizon_days": args.horizon, "elo_k": args.elo_k,
        "training": {"last_games": 15, "boys_only": True, "extra_rank_args": args.rank_arg},
        "limitations": [
            "historical game cutoff, current identity/tier configuration",
            "comparisons require both teams rated at cutoff",
            "pairwise accuracy only; no probability or placement calibration",
            "win-percentage ties are not counted as correct",
        ],
        "cells": cells, "overall": overall,
    }
    out = Path(args.out)
    atomic_write_json(out / "ranking_evaluation.json", report)
    (out / "ranking_evaluation.md").write_text(render_report(report), encoding="utf-8")
    print(render_report(report))


if __name__ == "__main__":
    main()
