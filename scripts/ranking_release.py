#!/usr/bin/env python3
"""Capture reproducible ranking snapshots and compare consecutive releases.

Default input is the synchronized cache from build_reports.py --refresh:
/tmp/rankings/<cohort>.md and /tmp/games_<cohort>.jsonl. Only machine-readable
JSON is used for scores/ranks; Markdown is never parsed for arithmetic.
"""
import argparse
import hashlib
import json
import sqlite3
from datetime import datetime
from pathlib import Path

from storage import atomic_write_json

ROOT = Path(__file__).resolve().parent.parent
COHORT_LEVELS = {"11u": "11u,5th", "12u": "12u,6th", "13u": "13u,7th",
                 "14u": "14u,8th", "15u": "15u,9th"}
MODEL_FILES = ("rank_teams.py", "data_quality.py", "team_identity.py",
               "team_classification.py", "team_locations.py", "rank_confidence.py",
               "upcoming_games.py", "game_time.py")


def file_hash(paths):
    digest = hashlib.sha256()
    for name, path in sorted(paths, key=lambda item: str(item[0])):
        digest.update(name.encode())
        digest.update(b"\0")
        with Path(path).open("rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(block)
        digest.update(b"\0")
    return digest.hexdigest()


def fingerprints(repo=ROOT, db_path=None):
    data = Path(repo) / "data"
    sources = [(path.name, path) for path in data.glob("[0-9]*.json")]
    sources += [(path.name, path) for pattern in ("bt_*.json", "fb_*.json", "events_ca*.json")
                for path in data.glob(pattern)]
    ledger = data / "scrape_state.json"
    if ledger.exists():
        sources.append((ledger.name, ledger))
    models = [(name, Path(repo) / "scripts" / name) for name in MODEL_FILES]
    config_dir = Path(repo) / "config"
    config = [(path.name, path) for path in config_dir.glob("*.json")]
    return {"source_corpus": file_hash(sources), "model_and_identity_code": file_hash(models),
            "review_configuration": file_hash(config)}


def read_export(path, cohort):
    records = {}
    as_of = None
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.startswith("{"):
            continue
        row = json.loads(line)
        if not row.get("rank"):
            continue
        components = row.get("score_components", row.get("components"))
        if not components:
            raise ValueError(f"{path} predates score components; rerun build_reports.py --refresh")
        score = row.get("score", components.get("published_score",
                                               components["score_after_all_adjustments"]))
        if "published_rank" in components and row.get("rank") != components["published_rank"]:
            raise ValueError(f"rank mismatch in {path}")
        as_of = as_of or components["as_of"]
        if as_of != components["as_of"]:
            raise ValueError(f"mixed as-of dates in {path}")
        records[row["team"]] = {"rank": row["rank"], "score": score,
                                "components": components}
    return {"cohort": cohort, "as_of": as_of, "teams": records,
            "ranked_teams": len(records),
            "model_command": [f"--level={COHORT_LEVELS[cohort]}", "--last=15",
                              "--boys-only", f"--as-of={as_of}", "--dump-scores"]}


def source_summary(db_path):
    if not db_path or not Path(db_path).exists():
        return {}
    con = sqlite3.connect(f"file:{Path(db_path).resolve()}?mode=ro", uri=True)
    try:
        tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        excluded = 0
        if "game_quality" in tables:
            excluded = con.execute("SELECT COUNT(DISTINCT source||':'||event_id||':'||game_id) "
                                   "FROM game_quality WHERE rank_exclude=1").fetchone()[0]
        duplicates = 0
        if "match_links" in tables:
            duplicates = con.execute("SELECT COUNT(*) FROM match_links WHERE is_representative=0").fetchone()[0]
        return {"loaded_game_rows": sum(con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                                        for table in ("ee_games", "bt_games", "fb_games")
                                        if table in tables),
                "result_quality_exclusions": excluded,
                "exact_duplicate_exclusions": duplicates}
    finally:
        con.close()


def compare_manifests(previous, current):
    reasons = []
    if previous is None:
        return ["initial_snapshot"]
    for key, label in (("source_corpus", "source_corpus_changed"),
                       ("model_and_identity_code", "model_or_identity_changed"),
                       ("review_configuration", "review_configuration_changed")):
        if previous.get(key) != current.get(key):
            reasons.append(label)
    if previous.get("as_of") != current.get("as_of"):
        reasons.append("as_of_date_changed")
    return reasons or ["no_input_or_model_change_detected"]


def compare_snapshots(previous, current):
    if previous is None:
        return {"previous_run_id": None, "changes": [], "warnings": []}
    before, after = previous["teams"], current["teams"]
    changes, warnings = [], []
    for team in sorted(before.keys() | after.keys()):
        old, new = before.get(team), after.get(team)
        old_rank = old["rank"] if old else 0
        new_rank = new["rank"] if new else 0
        delta = old_rank - new_rank if old and new else None
        old_games = ((old or {}).get("components", {}).get("per_game") or [])
        new_games = ((new or {}).get("components", {}).get("per_game") or [])
        old_keys = {(g.get("source"), g.get("event_id"), g.get("game_id")) for g in old_games}
        new_keys = {(g.get("source"), g.get("event_id"), g.get("game_id")) for g in new_games}
        change = {"team_id": team, "old_rank": old_rank, "new_rank": new_rank,
                  "rank_delta": delta,
                  "old_score": old["score"] if old else None,
                  "new_score": new["score"] if new else None,
                  "old_sample_games": len(old_games), "new_sample_games": len(new_games),
                  "new_sample_keys": len(new_keys - old_keys),
                  "dropped_sample_keys": len(old_keys - new_keys)}
        if old_rank != new_rank or old_games != new_games:
            changes.append(change)
        if old and new and abs(delta or 0) >= 5 and not (new_keys - old_keys):
            warnings.append({**change,
                             "review": "rank moved >=5 places without a new game in the selected sample; inspect opponent, identity, source correction or model inputs"})
    changes.sort(key=lambda row: (-abs(row["rank_delta"] or 10000),
                                  -abs((row["new_score"] or 0) - (row["old_score"] or 0)), row["team_id"]))
    return {"previous_run_id": previous.get("run_id"), "changes": changes,
            "warnings": sorted(warnings, key=lambda row: -abs(row["rank_delta"] or 0))}


def capture(db, cohorts=COHORT_LEVELS, cache_dir=Path("/tmp"), repo=ROOT,
            snapshots=None, releases=None):
    snapshots = snapshots or Path(repo) / "data/ranking_snapshots"
    releases = releases or Path(repo) / "data/ranking_releases"
    previous_pointer = snapshots / "latest.json"
    previous_dir = Path(json.loads(previous_pointer.read_text())) if previous_pointer.exists() else None
    previous_manifest_path = previous_dir / "manifest.json" if previous_dir else None
    previous_manifest = (json.loads(previous_manifest_path.read_text())
                         if previous_manifest_path and previous_manifest_path.exists() else None)
    fingerprints_now = fingerprints(repo=repo, db_path=db)
    boards = {cohort: read_export(Path(cache_dir) / f"games_{cohort}.jsonl", cohort)
              for cohort in cohorts}
    as_of_dates = {board["as_of"] for board in boards.values()}
    if len(as_of_dates) != 1:
        raise ValueError("all cohorts in a release must share one as-of date")
    as_of = as_of_dates.pop()
    manifest = {"schema_version": 1, "as_of": as_of,
                "generated_at": datetime.now().astimezone().isoformat(),
                **fingerprints_now,
                "source_summary": source_summary(db),
                "model": "form_and_resume_composite; existing coefficients preserved",
                "model_args": {cohort: board["model_command"] for cohort, board in boards.items()}}
    run_id = (as_of + "-" + hashlib.sha256(json.dumps(
        {**manifest, "as_of": as_of, "cohorts": sorted(boards)},
        sort_keys=True).encode()).hexdigest()[:16])
    base = Path(snapshots) / run_id
    manifest["run_id"] = run_id
    atomic_write_json(base / "manifest.json", manifest)
    old_boards = {}
    for cohort, board in boards.items():
        if previous_dir and (previous_dir / f"{cohort}.json").exists():
            old_boards[cohort] = json.loads((previous_dir / f"{cohort}.json").read_text())
        board.update(run_id=run_id, as_of=as_of, **fingerprints_now)
        atomic_write_json(base / f"{cohort}.json", board)
    report = {"schema_version": 1, "run_id": run_id,
              "previous_run_id": previous_dir.name if previous_dir else None,
              "generated_at": manifest["generated_at"], "as_of": as_of,
              "changes_from_previous": compare_manifests(
                  previous_manifest or next(iter(old_boards.values()), None), manifest)
              if previous_dir else ["initial_snapshot"],
              "input_fingerprints": fingerprints_now,
              "source_summary": manifest["source_summary"],
              "cohorts": {cohort: {"run_id": run_id,
                                   **compare_snapshots(old_boards.get(cohort), board)}
                          for cohort, board in boards.items()},
              "limitations": [
                  "rank/record comparisons reveal changes, not proof of a particular cause",
                  "sampled-game diff compares old and new last-15 scoring windows, not all new source events",
                  "initial snapshot has no previous ranking to compare against",
              ]}
    atoms = []
    for cohort, values in report["cohorts"].items():
        atoms.append({"cohort": cohort, "ranked_teams": boards[cohort]["ranked_teams"],
                      "changed_teams": len(values["changes"]),
                      "review_warnings": len(values["warnings"])})
    report["summary"] = {"total_changes": sum(row["changed_teams"] for row in atoms),
                         "review_warnings": sum(row["review_warnings"] for row in atoms)}
    atomic_write_json(Path(releases) / run_id / "report.json", report)
    atomic_write_json(previous_pointer, str(base))
    atomic_write_json(Path(releases) / "latest.json", report)
    return report


def _team_list(report, limit=60):
    all_changes = []
    for cohort, values in report["cohorts"].items():
        for row in values["changes"]:
            all_changes.append({**row, "cohort": cohort})
    all_changes.sort(key=lambda row: -abs(row["rank_delta"] or 10000))
    return all_changes[:limit]


def render_markdown(report):
    lines = ["# Ranking release regression", "", f"Run: `{report['run_id']}`", "",
             f"Previous: `{report.get('previous_run_id')}`", "",
             f"As-of: `{report['as_of']}`", "",
             f"Changes from previous: {', '.join(report['changes_from_previous'])}", "",
             f"{report['summary']['total_changes']} team/rank-or-sample changes; "
             f"{report['summary']['review_warnings']} large-movement review warnings.", "",
             "Sample diffs compare scoring windows, not all newly added source events. Initial captures have no prior model comparison.", "",
             "| Cohort | Team | Old rank | New rank | Sample games | New in sample |",
             "|---|---|---:|---:|---:|---:|"]
    for row in _team_list(report):
        lines.append(f"| {row['cohort']} | {row['team_id']} | {row['old_rank'] or 'unranked'} "
                     f"| {row['new_rank'] or 'unranked'} | {row['old_sample_games']}→{row['new_sample_games']} "
                     f"| {row['new_sample_keys']} |")
    return "\n".join(lines) + "\n"


def build_release_site(report_path=None, out_path=None):
    from html_utils import esc
    from build_quality_site import layout
    report_path = Path(report_path or ROOT / "data/ranking_releases/latest.json")
    out_path = Path(out_path or ROOT / "site/ranking-releases.html")
    report = json.loads(report_path.read_text())
    rows = ["<table><thead><tr><th>Cohort</th><th>Team</th><th>Old rank</th><th>New rank</th>"
            "<th>Sample games</th><th>New sample games</th><th>Review</th></tr></thead><tbody>"]
    for row in _team_list(report):
        review = "yes" if any(cohort == row["cohort"] and w["team_id"] == row["team_id"]
                              for cohort, values in report["cohorts"].items()
                              for w in values["warnings"]) else ""
        rows.append(f"<tr><td>{esc(row['cohort'])}</td><td>{esc(row['team_id'])}</td>"
                    f"<td>{row['old_rank'] or 'unranked'}</td><td>{row['new_rank'] or 'unranked'}</td>"
                    f"<td>{row['old_sample_games']}→{row['new_sample_games']}</td>"
                    f"<td>{row['new_sample_keys']}</td><td>{esc(review)}</td></tr>")
    rows.append("</tbody></table>")
    body = (f'<p class="note">Run <code>{esc(report["run_id"])}</code>; previous '
            f'<code>{esc(report.get("previous_run_id"))}</code>; as-of {esc(report["as_of"])}.</p>'
            f'<h2>Inputs changed</h2><p>{esc(", ".join(report["changes_from_previous"]))}</p>'
            f'<p>{report["summary"]["total_changes"]} team/rank-or-sample changes; '
            f'{report["summary"]["review_warnings"]} large-movement warnings.</p>'
            '<p class="note">Changes are evidence for review, not proof of cause. '
            'Sample diffs compare last-15 scoring windows, not every new game in the corpus.</p>'
            + "".join(rows) + '<p><a href="ranking_evaluation.md">Walk-forward evaluation</a></p>')
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(layout("Ranking releases & regression", body, active="ranking-releases"), encoding="utf-8")
    (report_path.parent / "latest.md").write_text(render_markdown(report), encoding="utf-8")
    return out_path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("capture", "site"))
    parser.add_argument("--db", default=str(ROOT / "data/aau.db"))
    parser.add_argument("--cohorts", default=",".join(COHORT_LEVELS))
    parser.add_argument("--cache-dir", default="/tmp")
    parser.add_argument("--repo", default=str(ROOT))
    args = parser.parse_args(argv)
    if args.command == "site":
        print(build_release_site())
        return
    cohorts = [value for value in args.cohorts.split(",") if value]
    unknown = set(cohorts) - set(COHORT_LEVELS)
    if unknown:
        parser.error(f"unknown cohorts: {sorted(unknown)}")
    report = capture(args.db, cohorts, args.cache_dir, args.repo)
    (Path(args.repo) / "data/ranking_releases/latest.md").write_text(render_markdown(report))
    print(build_release_site())
    print(json.dumps({"run_id": report["run_id"], **report["summary"]}, indent=2))


if __name__ == "__main__":
    main()
