#!/usr/bin/env python3
"""Report database contents and outstanding events after a successful build.

Stand-alone use (reads only the DB and ledger):
    python3 scripts/db_update_report.py [--db data/aau.db]

build_db.py calls report_after_update() after atomically replacing the DB and
attempting the processed-event ledger sweep. Each invocation appends one JSON
record and refreshes a human-readable Markdown report under data/db_reports/.
"""
import argparse
from collections import Counter
from datetime import datetime
import glob
from html import escape as html_escape
import json
from pathlib import Path
import re
import sqlite3

from batch_scrape import is_norcal
from scrape_state import load as load_state
from storage import atomic_write_json, file_lock

DEFAULT_REPORT_DIR = Path("data/db_reports")
SOURCE_SPECS = {
    "ee": {
        "name": "Exposure Events",
        "glob": "data/[0-9]*.json",
        "id_col": "tournament_id",
        "final_sql": "lower(COALESCE(status, '')) = 'final'",
        "scheduled_sql": "lower(COALESCE(status, '')) IN ('scheduled', 'upcoming')",
        "skip_key": "hide_scores_skipped",
    },
    "bt": {
        "name": "Bracket Team",
        "glob": "data/bt_*.json",
        "id_col": "event_id",
        "final_sql": "COALESCE(has_result, 0) = 1",
        "scheduled_sql": "has_result = 0",
        "skip_key": None,
    },
    "fb": {
        "name": "FastBreak",
        "glob": "data/fb_*.json",
        "id_col": "event_id",
        "final_sql": ("lower(COALESCE(status, '')) = 'final' OR "
                      "home_won IS NOT NULL OR away_won IS NOT NULL"),
        "scheduled_sql": ("lower(COALESCE(status, '')) = 'scheduled' AND "
                          "home_won IS NULL AND away_won IS NULL"),
        "skip_key": None,
    },
}


def discover_source_files():
    return {source: sorted(Path(path) for path in glob.glob(spec["glob"]))
            for source, spec in SOURCE_SPECS.items()}


def _single(con, sql):
    return con.execute(sql).fetchone()[0]


def summarize_database(con, source_files, load_stats=None):
    """Count stored rows exactly; do not reinterpret unknown game statuses."""
    load_stats = load_stats or {}
    sources = {}
    for source, spec in SOURCE_SPECS.items():
        games = f"{source}_games"
        divisions = f"{source}_divisions"
        id_col = spec["id_col"]
        game_rows = _single(con, f"SELECT count(*) FROM {games}")
        results = _single(con, f"SELECT count(*) FROM {games} WHERE {spec['final_sql']}")
        scheduled = _single(con, f"SELECT count(*) FROM {games} WHERE {spec['scheduled_sql']}")
        skip_key = spec["skip_key"]
        hidden_skipped = (load_stats.get(source, {}).get(skip_key)
                          if skip_key else None)
        sources[source] = {
            "name": spec["name"],
            "event_files": len(source_files[source]),
            "events_with_game_rows": _single(
                con, f"SELECT count(DISTINCT {id_col}) FROM {games}"),
            "divisions": _single(con, f"SELECT count(*) FROM {divisions}"),
            "game_rows": game_rows,
            "result_games": results,
            "scheduled_games": scheduled,
            "other_or_unclassified_games": game_rows - results - scheduled,
            "distinct_home_teams": _single(
                con, f"SELECT count(DISTINCT home_team) FROM {games}"),
            "hide_scores_skipped_this_build": hidden_skipped,
            "latest_game": _latest_game(con, source, source_files[source]),
            "latest_result_game": _latest_game(con, source, source_files[source],
                                                spec["final_sql"]),
        }
    sources["totals"] = {
        "event_files": sum(row["event_files"] for row in sources.values()),
        "events_with_game_rows": sum(row["events_with_game_rows"] for row in sources.values()),
        "divisions": sum(row["divisions"] for row in sources.values()),
        "game_rows": sum(row["game_rows"] for row in sources.values()),
        "result_games": sum(row["result_games"] for row in sources.values()),
        "scheduled_games": sum(row["scheduled_games"] for row in sources.values()),
        "other_or_unclassified_games": sum(
            row["other_or_unclassified_games"] for row in sources.values()),
        "hide_scores_skipped_this_build": None,
    }
    return {
        "sources": sources,
        "teams": {
            "canonical_teams": _single(con, "SELECT count(*) FROM teams"),
            "raw_name_division_pairs": _single(con, "SELECT count(*) FROM team_names"),
            "classified_pairs": _single(con, "SELECT count(*) FROM team_name_parts"),
        },
        "integrity": _single(con, "PRAGMA integrity_check"),
    }


def _normalized_id(source, event_id):
    """Match build_db's file-ID convention at the ledger boundary."""
    value = str(event_id)
    return str(int(value)) if source in ("ee", "bt") else value


def _file_event_key(source, path):
    stem = path.stem
    event_id = stem if source == "ee" else stem[3:]
    return f"{source}:{_normalized_id(source, event_id)}"


def _source_path(source, event_id, paths):
    key = f"{source}:{_normalized_id(source, event_id)}"
    return next((path for path in paths if _file_event_key(source, path) == key), None)


def _event_year(source, event_id, paths):
    """FastBreak omits years; use its event metadata, never file-mtime guesswork."""
    if source != "fb":
        return None
    path = _source_path(source, event_id, paths)
    if path is None:
        return None
    try:
        metadata = json.loads(path.read_text()).get("metadata") or {}
        match = re.match(r"(\d{4})-\d{2}-\d{2}", str(metadata.get("start_date") or ""))
        return int(match.group(1)) if match else None
    except (OSError, TypeError, ValueError):
        return None


def _source_updated_at(source, event_id, paths):
    path = _source_path(source, event_id, paths)
    if path is None:
        return None
    try:
        return datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat(timespec="seconds")
    except OSError:
        return None


def _normalized_game_date(value, event_year=None):
    """Return (ISO date, whether the year came from event metadata)."""
    text = str(value or "").strip()
    if re.match(r"\d{4}-\d{2}-\d{2}(?:$|[ T])", text):
        try:
            return datetime.fromisoformat(text[:10]).date().isoformat(), False
        except ValueError:
            return None
    for fmt, includes_year in (("%m/%d/%Y", True), ("%m/%d/%y", True),
                               ("%b %d, %Y", True), ("%B %d, %Y", True),
                               ("%b %d", False), ("%B %d", False)):
        # Current Python versions reject month/day without a year directive.
        candidate = text if includes_year else "2000 " + text
        parse_format = fmt if includes_year else "%Y " + fmt
        try:
            parsed = datetime.strptime(candidate, parse_format).date()
        except ValueError:
            continue
        if includes_year:
            return parsed.isoformat(), False
        if event_year is not None:
            return parsed.replace(year=event_year).isoformat(), True
    return None


def _normalized_game_time(value):
    text = str(value or "").strip()
    match = re.search(r"\d{1,2}:\d{2}(?::\d{2})?(?:\s*[AP]M)?", text, re.I)
    if not match:
        return 0, text
    value = match.group(0).upper()
    for fmt in ("%H:%M:%S", "%H:%M", "%I:%M:%S %p", "%I:%M %p"):
        try:
            return 1, datetime.strptime(value, fmt).strftime("%H:%M:%S")
        except ValueError:
            pass
    return 0, text


def _latest_game(con, source, paths, where=""):
    table = f"{source}_games"
    event_col = SOURCE_SPECS[source]["id_col"]
    game_col = "match_id" if source == "bt" else "game_id"
    time_col = "start_hour" if source == "bt" else "time"
    status_col = "has_result" if source == "bt" else "status"
    suffix = f" AND ({where})" if where else ""
    year_cache = {}
    candidates = []
    for event_id, raw_date in con.execute(
            f"SELECT {event_col}, date FROM {table} WHERE date IS NOT NULL "
            f"AND trim(date) != ''{suffix} GROUP BY {event_col}, date"):
        if source == "fb" and event_id not in year_cache:
            year_cache[event_id] = _event_year(source, event_id, paths)
        normalized = _normalized_game_date(raw_date, year_cache.get(event_id))
        if normalized:
            candidates.append((normalized[0], event_id, raw_date, normalized[1]))
    if not candidates:
        return None
    latest_date = max(candidate[0] for candidate in candidates)
    best = None
    for date_iso, event_id, raw_date, inferred_year in candidates:
        if date_iso != latest_date:
            continue
        for home, away, time_value, status_value, game_id in con.execute(
                f"SELECT home_team, away_team, {time_col}, {status_col}, {game_col} "
                f"FROM {table} WHERE {event_col} = ? AND date = ?{suffix}",
                (event_id, raw_date)):
            value = (date_iso, _normalized_game_time(time_value),
                     str(event_id), str(game_id))
            if best is None or value > best[0]:
                if source == "bt":
                    status = {0: "Scheduled", 1: "Result"}.get(status_value, "Unspecified")
                else:
                    status = status_value or "Unspecified"
                best = (value, {
                    "date": date_iso, "raw_date": raw_date, "time": time_value,
                    "status": status, "event_id": str(event_id), "game_id": str(game_id),
                    "matchup": f"{home or 'TBD'} vs {away or 'TBD'}",
                    "year_from_event_metadata": inferred_year,
                    "source_file_updated_at": _source_updated_at(source, event_id, paths),
                })
    return best[1] if best else None


def _event_date(event):
    try:
        return datetime.strptime(str(event.get("start") or "")[:10],
                                 "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def _empty_bucket():
    return {"total": 0, "due_now": 0, "historical": 0,
            "historical_before_current_year": 0, "upcoming": 0,
            "undated": 0, "out_of_scope": 0, "statuses": Counter(),
            "historical_by_year": {}}


def _public_bucket(bucket):
    return {
        "total": bucket["total"], "due_now": bucket["due_now"],
        "historical": bucket["historical"],
        "historical_before_current_year": bucket["historical_before_current_year"],
        "upcoming": bucket["upcoming"], "undated": bucket["undated"],
        "out_of_scope": bucket["out_of_scope"],
        "statuses": dict(sorted(bucket["statuses"].items())),
        "historical_by_year": dict(sorted(bucket["historical_by_year"].items())),
    }


def summarize_backlog(state, today):
    """Outstanding work in refresh.py's NorCal scope, with yearly history.

    Outstanding follows scrape_state.event_backlog(): everything except
    downloaded/processed. due_now additionally respects next_retry. Historical
    requires an explicit start date before today; undated rows never become
    historical by inference.
    """
    events = list(state.get("events", {}).values())
    buckets = {source: _empty_bucket() for source in SOURCE_SPECS}
    buckets["totals"] = _empty_bucket()
    all_outstanding = 0
    examples = []
    statuses = Counter(str(event.get("status") or "?") for event in events)
    for event in events:
        status = event.get("status")
        if status in ("processed", "downloaded"):
            continue
        all_outstanding += 1
        source = event.get("source") if event.get("source") in SOURCE_SPECS else "other"
        scoped = is_norcal(event.get("city") or "")
        targets = [] if not scoped else [buckets["totals"]]
        if source in buckets and scoped:
            targets.append(buckets[source])
        else:
            buckets["totals"]["out_of_scope"] += 1
            if source in buckets:
                buckets[source]["out_of_scope"] += 1
        for bucket in targets:
            bucket["total"] += 1
            bucket["statuses"][status or "?"] += 1
            if (event.get("next_retry") or "") <= today:
                bucket["due_now"] += 1
            start = _event_date(event)
            if start is None:
                bucket["undated"] += 1
            elif start.isoformat() >= today:
                bucket["upcoming"] += 1
            else:
                bucket["historical"] += 1
                if start.year < int(today[:4]):
                    bucket["historical_before_current_year"] += 1
                year = bucket["historical_by_year"].setdefault(
                    str(start.year), {"events": 0, "due_now": 0,
                                      "statuses": Counter()})
                year["events"] += 1
                year["statuses"][status or "?"] += 1
                if (event.get("next_retry") or "") <= today:
                    year["due_now"] += 1
                if bucket is buckets["totals"]:
                    # Each historical event appears once despite contributing
                    # to both the provider and aggregate buckets.
                    examples.append(event)

    for bucket in buckets.values():
        years = bucket["historical_by_year"]
        bucket["historical_by_year"] = {
            year: {**values, "statuses": dict(sorted(values["statuses"].items()))}
            for year, values in years.items()}
    examples.sort(key=lambda event: (event.get("start") or "",
                                     event.get("source") or "",
                                     event.get("eid") or ""))
    return {
        "scope": "NorCal city filter (batch_scrape.is_norcal)",
        "definitions": {
            "outstanding": "status other than downloaded/processed; future retries included",
            "due_now": "outstanding with blank next_retry or next_retry <= report date",
            "historical": "known start date before report date",
        },
        "ledger_events": len(events),
        "ledger_statuses_all_scopes": dict(sorted(statuses.items())),
        "all_discovered_outstanding": all_outstanding,
        **{source: _public_bucket(bucket) for source, bucket in buckets.items()},
        "oldest_historical_examples": [
            {"key": f"{event.get('source')}:{event.get('eid')}",
             "start": event.get("start"), "status": event.get("status"),
             "city": event.get("city"), "name": event.get("name"),
             "attempts": event.get("attempts", 0),
             "next_retry": event.get("next_retry")}
            for event in examples[:10]],
    }


def reconcile_files(state, source_files):
    ledger = {}
    for event in state.get("events", {}).values():
        source = event.get("source")
        if source in SOURCE_SPECS:
            key = f"{source}:{_normalized_id(source, event.get('eid'))}"
            ledger[key] = event
    result = {}
    for source, paths in source_files.items():
        keys = {_file_event_key(source, path) for path in paths}
        missing = sorted(key for key in keys if key not in ledger)
        not_processed = sorted(
            key for key in keys
            if key not in ledger or ledger[key].get("status") != "processed")
        result[source] = {
            "event_files": len(keys),
            "ledger_processed_files": sum(
                ledger.get(key, {}).get("status") == "processed" for key in keys),
            "files_without_ledger_entry": len(missing),
            "loaded_files_not_ledger_processed": len(not_processed),
            "missing_ledger_examples": missing[:10],
            "not_processed_examples": not_processed[:10],
        }
    return result


def make_report(con, source_files=None, state=None, load_stats=None,
                ledger_synced=None, generated_at=None):
    now = generated_at or datetime.now().astimezone()
    source_files = source_files or discover_source_files()
    state = state if state is not None else load_state()
    return {
        "generated_at": now.isoformat(timespec="seconds"),
        "report_date": now.date().isoformat(),
        "ledger_processed_sweep_succeeded": ledger_synced,
        "database": summarize_database(con, source_files, load_stats),
        "backlog": summarize_backlog(state, now.date().isoformat()),
        "file_ledger_reconciliation": reconcile_files(state, source_files),
    }


def render_report(report):
    database = report["database"]
    totals = database["sources"]["totals"]
    synced = report["ledger_processed_sweep_succeeded"]
    sync_label = ("yes" if synced is True else
                  "FAILED" if synced is False else "not run (manual snapshot)")
    lines = [
        "# Database update report", "",
        f"Generated: {report['generated_at']}",
        f"SQLite integrity: **{database['integrity']}**",
        f"Ledger processed sweep succeeded: **{sync_label}**", "",
        "## Corpus", "",
        f"**{totals['event_files']:,} source events**, "
        f"**{totals['events_with_game_rows']:,} with game rows**, "
        f"**{totals['game_rows']:,} games loaded** "
        f"({totals['result_games']:,} final/result; "
        f"{totals['scheduled_games']:,} scheduled; "
        f"{totals['other_or_unclassified_games']:,} other/unclassified).", "",
        "| Source | Events files | With game rows | Divisions | Games | Final/result | Scheduled | Other | Home teams | HideScores skipped |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for source in (*SOURCE_SPECS, "totals"):
        row = database["sources"][source]
        name = row.get("name", "TOTAL")
        skipped = row["hide_scores_skipped_this_build"]
        home_teams = row.get("distinct_home_teams")
        home_text = f"{home_teams:,}" if home_teams is not None else "—"
        lines.append(
            f"| {name} | {row['event_files']:,} | {row['events_with_game_rows']:,} | "
            f"{row['divisions']:,} | {row['game_rows']:,} | {row['result_games']:,} | "
            f"{row['scheduled_games']:,} | {row['other_or_unclassified_games']:,} | "
            f"{home_text} | {skipped if skipped is not None else '—'} |")
    def md_text(value):
        text = str(value) if value not in (None, "") else "—"
        return html_escape(text).replace("|", "\\|").replace("\n", " ")

    lines += ["", "## Most recent game by source", "",
              "| Source | Latest game date | Matchup | Event/game | Status | Latest result | Source JSON updated |",
              "|---|---|---|---|---|---|---|"]
    for source, spec in SOURCE_SPECS.items():
        row = database["sources"][source]
        game = row["latest_game"]
        result = row["latest_result_game"]
        if game:
            game_start = game["date"] + (" " + str(game["time"]) if game["time"] else "")
            reference = f"{source}:{game['event_id']} / {game['game_id']}"
            lines.append(
                f"| {spec['name']} | {md_text(game_start)} | {md_text(game['matchup'])} | "
                f"{md_text(reference)} | {md_text(game['status'])} | "
                f"{md_text(result['date'] if result else None)} | "
                f"{md_text(game['source_file_updated_at'])} |")
        else:
            lines.append(f"| {spec['name']} | — | — | — | — | "
                         f"{md_text(result['date'] if result else None)} | — |")
    lines.append("_Latest game uses the normalized event date and may be scheduled. "
                 "Latest result uses explicit final/result flags. FastBreak dates missing "
                 "a year use event metadata. Source JSON updated is the local artifact's "
                 "last write time, not necessarily the first scrape._")
    teams = database["teams"]
    lines += ["", "## Team resolution", "",
              f"- Canonical teams: **{teams['canonical_teams']:,}**",
              f"- Raw name/division pairs resolved: **{teams['raw_name_division_pairs']:,}**",
              f"- Pairs with structured classifications: **{teams['classified_pairs']:,}**"]
    backlog = report["backlog"]
    total = backlog["totals"]
    lines += ["", "## Outstanding events (NorCal scope)", "",
              f"Outstanding: **{total['total']:,}**; due now: **{total['due_now']:,}**; "
              f"historical: **{total['historical']:,}** "
              f"(prior to {report['report_date'][:4]}: {total['historical_before_current_year']:,}).",
              f"Upcoming: {total['upcoming']:,}; undated: {total['undated']:,}; "
              f"out-of-scope discoveries outstanding: {total['out_of_scope']:,}.",
              f"All discovered outstanding, including out of scope: **{backlog['all_discovered_outstanding']:,}**.", "",
              "| Source | Outstanding | Due now | Historical | Before current year | Upcoming | Undated |",
              "|---|---:|---:|---:|---:|---:|---:|"]
    for source in (*SOURCE_SPECS, "totals"):
        row = backlog[source]
        name = SOURCE_SPECS.get(source, {}).get("name", "TOTAL")
        lines.append(f"| {name} | {row['total']:,} | {row['due_now']:,} | "
                     f"{row['historical']:,} | {row['historical_before_current_year']:,} | "
                     f"{row['upcoming']:,} | {row['undated']:,} |")
    years = total["historical_by_year"]
    lines += ["", "### Historical backlog by start year", "",
              "| Year | Events | Due now | Statuses |", "|---|---:|---:|---|"]
    if years:
        for year, row in years.items():
            statuses = ", ".join(f"{key}={value}" for key, value in row["statuses"].items())
            lines.append(f"| {year} | {row['events']:,} | {row['due_now']:,} | {statuses} |")
    else:
        lines.append("| None | 0 | 0 | All historical events processed/downloaded |")
    lines += ["", "## File/ledger reconciliation", "",
              "| Source | Event files | Ledger-processed files | Missing ledger entry | Not marked processed |",
              "|---|---:|---:|---:|---:|"]
    for source, spec in SOURCE_SPECS.items():
        row = report["file_ledger_reconciliation"][source]
        lines.append(f"| {spec['name']} | {row['event_files']:,} | "
                     f"{row['ledger_processed_files']:,} | {row['files_without_ledger_entry']:,} | "
                     f"{row['loaded_files_not_ledger_processed']:,} |")
    missing = [example for source in SOURCE_SPECS
               for example in report["file_ledger_reconciliation"][source]["missing_ledger_examples"]]
    if missing:
        lines += ["", "Files missing ledger entries (first 10): " + ", ".join(f"`{key}`" for key in missing[:10])]
    examples = backlog["oldest_historical_examples"]
    if examples:
        lines += ["", "### Oldest historical outstanding (up to 10)", "",
                  "| Event | Start | Status | Attempts | Name |", "|---|---|---|---:|---|"]
        for event in examples:
            name = (event.get("name") or "").replace("|", "\\|")
            lines.append(f"| {event['key']} | {event.get('start') or '—'} | "
                         f"{event.get('status') or '?'} | {event.get('attempts') or 0} | {name} |")
    lines += ["", "Notes: EE `NULL` statuses remain in Other/unclassified rather than being labeled scheduled. "
                   "Pending/failed/empty/gone events all follow the existing event_backlog definition.",
              "A manual report does not mark events processed; only build_db's successful ledger sweep does."]
    return "\n".join(lines) + "\n"


def _store_report(report, markdown, report_dir):
    """Write while the caller holds report.lock."""
    report_dir.mkdir(parents=True, exist_ok=True)
    markdown_path = report_dir / "latest.md"
    json_path = report_dir / "latest.json"
    history_path = report_dir / "history.jsonl"
    report["artifacts"] = {"latest_markdown": str(markdown_path),
                           "latest_json": str(json_path),
                           "history_jsonl": str(history_path)}
    markdown_tmp = markdown_path.with_suffix(".md.tmp")
    markdown_tmp.write_text(markdown if markdown is not None else render_report(report))
    markdown_tmp.replace(markdown_path)
    atomic_write_json(json_path, report)
    with history_path.open("a", encoding="utf-8") as history:
        history.write(json.dumps(report, sort_keys=True) + "\n")
    return report


def write_report(report, markdown=None, report_dir=DEFAULT_REPORT_DIR):
    report_dir = Path(report_dir)
    report_dir.mkdir(parents=True, exist_ok=True)
    with file_lock(report_dir / "report.lock"):
        return _store_report(report, markdown, report_dir)


def report_after_update(db_path="data/aau.db", report_dir=None,
                        source_files=None, state=None, load_stats=None,
                        ledger_synced=None, generated_at=None):
    """Read one post-build snapshot and retain its report from inside one lock.

    Generating and writing under the same lock prevents concurrent invocations
    from replacing latest.* out of order or appending history out of order.
    """
    report_dir = (Path(report_dir) if report_dir is not None else
                  Path(db_path).parent / "db_reports")
    report_dir.mkdir(parents=True, exist_ok=True)
    db_uri = Path(db_path).resolve().as_uri() + "?mode=ro"
    with file_lock(report_dir / "report.lock"):
        con = sqlite3.connect(db_uri, uri=True)
        try:
            report = make_report(con, source_files=source_files, state=state,
                                 load_stats=load_stats, ledger_synced=ledger_synced,
                                 generated_at=generated_at)
        finally:
            con.close()
        return _store_report(report, render_report(report), report_dir)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="data/aau.db")
    parser.add_argument("--report-dir", default=None,
                        help="default: db_reports beside the database")
    args = parser.parse_args(argv)
    report = report_after_update(args.db, args.report_dir)
    print(render_report(report), end="")
    print("Report files:", json.dumps(report["artifacts"]))


if __name__ == "__main__":
    main()
