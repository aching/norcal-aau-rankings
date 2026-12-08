#!/usr/bin/env python3
"""Derived, reviewable data-quality audits for EE/BT/FB.

Raw source JSON and raw database rows are never edited. Only derived audit
rows are rebuilt; rank exclusions identify records without reliable outcome
evidence or non-representative exact cross-provider duplicates.

Usage after build_db.py:
    python3 scripts/data_quality.py
    python3 scripts/data_quality.py --db data/aau.db --out data/quality_reports
"""
import argparse
import hashlib
import json
import re
import shlex
import sqlite3
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path

from scrape_state import load as load_state
from storage import atomic_write_json
from team_identity import age_cohort, division_age
from upcoming_games import fastbreak_date

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "aau.db"
OUT = ROOT / "data" / "quality_reports"
TABLES = (
    """CREATE TABLE IF NOT EXISTS game_quality(
       source TEXT, event_id TEXT, game_id TEXT, category TEXT,
       rank_exclude INTEGER, reason TEXT, evidence TEXT,
       PRIMARY KEY(source,event_id,game_id,category))""",
    """CREATE TABLE IF NOT EXISTS match_links(
       canonical_game_id TEXT, source TEXT, event_id TEXT, game_id TEXT,
       is_representative INTEGER, confidence TEXT, basis TEXT, evidence TEXT,
       PRIMARY KEY(source,event_id,game_id))""",
    """CREATE TABLE IF NOT EXISTS match_review(
       review_id TEXT, left_source TEXT, left_event_id TEXT, left_game_id TEXT,
       right_source TEXT, right_event_id TEXT, right_game_id TEXT,
       basis TEXT, evidence TEXT, PRIMARY KEY(review_id))""",
    """CREATE TABLE IF NOT EXISTS event_coverage(
       source TEXT, event_id TEXT, title TEXT, start_date TEXT, end_date TEXT,
       scraped_at TEXT, divisions INTEGER, games INTEGER, category TEXT,
       next_action TEXT, PRIMARY KEY(source,event_id))""",
    """CREATE TABLE IF NOT EXISTS identity_review(
       candidate_id TEXT, kind TEXT, raw_name TEXT, division_hint TEXT,
       team_id TEXT, evidence TEXT, PRIMARY KEY(candidate_id))""",
    "CREATE INDEX IF NOT EXISTS idx_game_quality_exclude ON game_quality(rank_exclude)",
    "CREATE INDEX IF NOT EXISTS idx_match_links_representative ON match_links(is_representative)",
)
EXCLUDE_REASONS = {
    "conflicting_winner_flags", "no_decisive_winner", "score_winner_conflict",
    "missing_numeric_score", "invalid_numeric_score",
}


def _identifier(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:20]


def game_key(source, event_id, game_id):
    """One string-normalized key across all ingestion vintages.

    Rank tuples expose FB events as fb<ID>; their database/audit keys use
    the bare provider ID. Normalize here rather than at individual call sites.
    """
    source = str(source)
    event = str(event_id)
    if source == "fb" and event.startswith("fb"):
        event = event[2:]
    return (source, event, str(game_id))


def metadata_game_id(metadata):
    """Return a native game ID without treating numeric zero as missing."""
    for name in ("gid", "mid"):
        value = metadata.get(name)
        if value is not None:
            return value
    return ""


def iso_date(source, value, event_start=None):
    text = str(value or "").strip()
    if source == "fb":
        parsed = fastbreak_date(text, event_start)
        return parsed.isoformat() if parsed else ""
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text[:10]):
        return text[:10]
    match = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", text[:10])
    if match:
        month, day, year = map(int, match.groups())
        try:
            return date(year, month, day).isoformat()
        except ValueError:
            return ""
    for fmt in ("%b %d, %Y", "%B %d, %Y"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            pass
    return ""


def _number(value):
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    return None


def _resolved(cur, raw, division):
    row = cur.execute(
        "SELECT team_id, confidence FROM team_names WHERE raw_name=? "
        "AND division_hint=?", (raw or "", division or "")).fetchone()
    return row if row else (None, None)


def game_records(cur):
    """Flatten source results with normalized IDs, dates, teams and outcomes."""
    starts = {str(row[0]): row[1] for row in cur.execute(
        "SELECT event_id,start_date FROM fb_events")}
    specs = (
        ("ee", "tournament_id", "game_id", "status='Final'"),
        ("bt", "event_id", "match_id", "has_result=1"),
        ("fb", "event_id", "game_id", "status='FINAL'"),
    )
    for source, event_col, game_col, result_filter in specs:
        extra = ",Winner,forfeit_winner" if source == "bt" else ""
        query = (f"SELECT {event_col},{game_col},date,division_name,home_team,away_team,"
                 f"home_score,away_score{extra} FROM bt_games" if source == "bt" else
                 f"SELECT {event_col},{game_col},date,division_name,home_team,away_team,"
                 f"home_score,away_score,home_won,away_won FROM {source}_games "
                 f"WHERE {result_filter}")
        if source == "bt":
            query += " WHERE has_result=1"
        # Nested identity lookups reuse this cursor. Fetch the provider rows
        # first so those lookups cannot reset the outer result set.
        for row in cur.execute(query).fetchall():
            event_id, game_id, raw_date, division, home, away, hs, aws = row[:8]
            if source == "bt":
                winner = row[8]
                hw, aw = (1, 0) if winner == "H" else (
                    (0, 1) if winner == "A" else (None, None))
            else:
                hw, aw = row[8:10]
            home_id, home_conf = _resolved(cur, home, division)
            away_id, away_conf = _resolved(cur, away, division)
            if home_id and home_id == away_id:
                # A self-game is never reconciled as a normal match. Its raw
                # result remains independently reviewable by provider.
                home_id = away_id = None
            winner_id = (home_id if hw == 1 else away_id if aw == 1 else None)
            if home_id and away_id and home_id != away_id:
                teams = tuple(sorted((home_id, away_id)))
                if (home_id, away_id) == teams:
                    scores = (_number(hs), _number(aws))
                else:
                    scores = (_number(aws), _number(hs))
            else:
                teams, scores, winner_id = (), (None, None), None
            yield {
                "key": game_key(source, event_id, game_id),
                "source": source, "event": str(event_id), "game": str(game_id),
                "date": iso_date(source, raw_date, starts.get(str(event_id))),
                "division": division, "home": home, "away": away,
                "home_id": home_id, "away_id": away_id,
                "home_conf": home_conf, "away_conf": away_conf,
                "hs": _number(hs), "aws": _number(aws),
                "hw": hw, "aw": aw, "winner_id": winner_id,
                "teams": teams, "scores": scores,
            }


def _quality_for(record):
    """Return conservative, explainable evidence checks for one result."""
    findings = []
    hw, aw = record["hw"], record["aw"]
    hs, aws = record["hs"], record["aws"]

    def add(category, reason, exclude=True):
        findings.append((category, reason, int(exclude)))

    if hw == 1 and aw == 1:
        add("conflicting_winner_flags", "both teams are marked as the winner")
    elif hw not in (0, 1) or aw not in (0, 1) or hw == aw:
        if record["source"] == "bt":
            add("no_decisive_winner", "result flag has no H/A winner")
        elif record["source"] == "fb" and (hs is None or aws is None):
            add("missing_numeric_score", "final game lacks two numeric scores")
        else:
            add("no_decisive_winner",
                "winner flags do not identify exactly one winner; no loss is inferred")
    if hs is not None and aws is not None:
        if hs < 0 or aws < 0:
            add("invalid_numeric_score", "a numeric score is negative")
        score_winner = 1 if hs > aws else 0 if aws > hs else None
        flag_winner = 1 if hw == 1 and aw != 1 else 0 if aw == 1 and hw != 1 else None
        if score_winner is not None and flag_winner is not None and score_winner != flag_winner:
            add("score_winner_conflict", "numeric scores and winner flags disagree")
        elif score_winner is None and flag_winner is not None:
            add("tied_score_with_winner",
                "numeric scores are tied despite a winner flag; review without overriding the flag",
                exclude=False)
    return findings


def audit_results(cur):
    records = list(game_records(cur))
    quality, eligible = [], []
    for record in records:
        findings = _quality_for(record)
        record["excluded"] = any(finding[2] for finding in findings)
        if not findings:
            eligible.append(record)
        for category, reason, exclude in findings:
            evidence = {key: record[key] for key in
                        ("date", "division", "home", "away", "hs", "aws", "hw", "aw")}
            quality.append((*record["key"], category, exclude, reason,
                            json.dumps(evidence, sort_keys=True)))
    cur.execute("DELETE FROM game_quality")
    cur.executemany("INSERT INTO game_quality VALUES(?,?,?,?,?,?,?)", quality)
    return eligible


def reconcile_matches(cur, eligible):
    """Link only unanimous exact results; never fuzzy-merge a game.

    Every provider in an automatic cluster has exactly one record. Both
    resolved team IDs, date, oriented numeric scores and winning team agree.
    Repeated candidates within a provider remain review-only, preventing a
    same-day doubleheader from being collapsed accidentally.
    """
    groups = defaultdict(list)
    for record in eligible:
        if (len(record["teams"]) != 2 or not record["date"]
                or not record["winner_id"] or None in record["scores"]
                or "bare" in (record["home_conf"], record["away_conf"])):
            continue
        pair_key = (record["date"], record["teams"])
        groups[pair_key].append(record)
    fingerprints = defaultdict(list)
    for (day, teams), records in groups.items():
        if len({r["source"] for r in records}) < 2:
            continue
        for record in records:
            signature = (day, teams, record["scores"], record["winner_id"])
            fingerprints[signature].append(record)
    links, auto_records = [], set()
    for signature, records in sorted(fingerprints.items(), key=lambda item: repr(item[0])):
        sources = {record["source"] for record in records}
        if len(sources) < 2 or len(sources) != len(records):
            continue
        canonical_id = "match:" + _identifier(repr(signature))
        records.sort(key=lambda record: (("ee", "bt", "fb").index(record["source"]),
                                         record["event"], record["game"]))
        basis = "same resolved teams, date, oriented scores and winner; one game per provider"
        evidence = json.dumps({"records": [
            {"source": r["source"], "event_id": r["event"], "game_id": r["game"],
             "home": r["home"], "away": r["away"]} for r in records
        ]}, sort_keys=True)
        for index, record in enumerate(records):
            links.append((canonical_id, *record["key"], int(index == 0),
                          "exact", basis, evidence))
            auto_records.add(record["key"])
    review, seen = [], set()
    for (day, teams), records in sorted(groups.items(), key=lambda item: repr(item[0])):
        if len({r["source"] for r in records}) < 2:
            continue
        for i, left in enumerate(records):
            for right in records[i + 1:]:
                if left["source"] == right["source"]:
                    continue
                keys = tuple(sorted((left["key"], right["key"])))
                if keys in seen or (left["key"] in auto_records and right["key"] in auto_records):
                    continue
                seen.add(keys)
                same_exact = (left["scores"] == right["scores"]
                              and left["winner_id"] == right["winner_id"])
                if same_exact and left["key"] in auto_records and right["key"] not in auto_records:
                    continue
                review_id = "match-review:" + _identifier(repr(keys))
                if same_exact:
                    basis = "exact result, but a provider has multiple eligible candidates"
                else:
                    basis = "same resolved teams and date; score/winner evidence differs"
                review.append((review_id, *left["key"], *right["key"], basis,
                               json.dumps({"left": {k: left[k] for k in
                                                   ("home", "away", "hs", "aws", "hw", "aw")},
                                           "right": {k: right[k] for k in
                                                    ("home", "away", "hs", "aws", "hw", "aw")}},
                                          sort_keys=True)))
    cur.execute("DELETE FROM match_links")
    cur.execute("DELETE FROM match_review")
    cur.executemany("INSERT INTO match_links VALUES(?,?,?,?,?,?,?,?)", links)
    cur.executemany("INSERT INTO match_review VALUES(?,?,?,?,?,?,?,?,?)", review)


def audit_coverage(cur, state=None, today=None):
    state = state if state is not None else load_state()
    today = today or date.today().isoformat()
    ledger = {}
    for event in state.get("events", {}).values():
        source = event.get("source")
        eid = str(event.get("eid") or event.get("id") or "")
        if source in ("ee", "bt", "fb") and eid:
            ledger[(source, eid)] = event
    specs = (
        ("ee", "ee_tournaments", "tournament_id", "title", "ee_divisions", "tournament_id", "ee_games", "tournament_id"),
        ("bt", "bt_events", "event_id", "name", "bt_divisions", "event_id", "bt_games", "event_id"),
        ("fb", "fb_events", "event_id", "title", "fb_divisions", "event_id", "fb_games", "event_id"),
    )
    rows = []
    for source, events, event_id, title, divs, did, games, gid in specs:
        for event in cur.execute(
                f"SELECT CAST(e.{event_id} AS TEXT),e.{title},"
                + ("e.start_date,e.end_date," if source != "ee" else "'','',")
                + ("e.scraped_at," if source != "fb" else "'',")
                + f"(SELECT COUNT(*) FROM {divs} d WHERE d.{did}=e.{event_id}),"
                  f"(SELECT COUNT(*) FROM {games} g WHERE g.{gid}=e.{event_id}) "
                  f"FROM {events} e"):
            eid, name, start, end, scraped, n_divs, n_games = event
            saved = ledger.get((source, str(eid)), {})
            start = start or saved.get("start") or ""
            end = end or saved.get("end") or ""
            scraped = scraped or saved.get("checked_at") or saved.get("finished_at") or ""
            if n_games:
                category, action = "has_games", "none"
            elif re.search(r"\b(cancel(?:led|ed|canceled)|postponed)\b", name or "", re.I):
                category, action = "cancellation_label", "verify status at source; do not infer a result"
            elif start and scraped and start[:10] > scraped[:10]:
                category, action = "upcoming_at_scrape", "recheck near event start"
            elif not n_divs:
                category, action = "no_divisions_published", "recheck; registration-only stub is possible"
            elif start and start < today:
                category, action = "past_event_no_game_rows", "review source schedule and rescrape if published"
            elif start and start >= today:
                category, action = "future_event_no_game_rows", "recheck near event start"
            else:
                category, action = "no_game_rows_unexplained", "review source event date and schedule publication"
            rows.append((source, str(eid), name, start, end, scraped, n_divs,
                         n_games, category, action))
    cur.execute("DELETE FROM event_coverage")
    cur.executemany("INSERT INTO event_coverage VALUES(?,?,?,?,?,?,?,?,?,?)", rows)


def discovery_slugs(paths=None):
    """Read cached EE discovery records; never fetch or modify source data."""
    slugs = {}
    paths = (sorted((ROOT / "data").glob("events_ca*.json"),
                    key=lambda path: path.stat().st_mtime, reverse=True)
             if paths is None else [Path(path) for path in paths])
    for path in paths:
        try:
            events = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(events, list):
            continue
        for event in events:
            eid = str(event.get("Id") or "")
            slug = event.get("Slug")
            if eid and slug and eid not in slugs:
                slugs[eid] = (str(slug), str(path))
    return slugs


def prioritized_backlog(state=None, today=None, limit=100, discovery_paths=None):
    """A read-only queue with cached slugs/commands where available.

    A missing slug is disclosed rather than filled with a fabricated URL.
    """
    from batch_scrape import is_norcal
    state = state if state is not None else load_state()
    today = today or date.today().isoformat()
    queue = []
    for event in state.get("events", {}).values():
        start = str(event.get("start") or "")
        if (event.get("source") != "ee" or not is_norcal(event.get("city") or "")
                or event.get("status") in ("processed", "downloaded")
                or not start or start >= today
                or (event.get("next_retry") or "") > today):
            continue
        attempts = int(event.get("attempts") or 0)
        try:
            age = max(0, (date.fromisoformat(today)
                          - date.fromisoformat(start[:10])).days)
        except ValueError:
            continue
        score = 100 + (50 if attempts == 0 else 0) + min(50, age // 7)
        eid = str(event.get("eid") or "")
        slug = str(event.get("slug") or "")
        queue.append({
            "priority": len(queue) + 1, "score": score, "source": "ee",
            "event_id": eid, "name": event.get("name"), "start": start,
            "city": event.get("city"), "status": event.get("status"),
            "attempts": attempts, "reason": "past NorCal discovery with no processed result",
            "slug": slug, "has_slug": bool(slug),
            "command": (f"python3 scripts/scrape_tournament.py "
                        f"{shlex.quote(eid)} {shlex.quote(slug)} data"
                        if slug else None),
        })
    missing = {item["event_id"] for item in queue if not item["has_slug"]}
    cached = discovery_slugs(discovery_paths) if missing else {}
    for item in queue:
        found = cached.get(item["event_id"])
        if found:
            slug, evidence_path = found
            item["slug"] = slug
            item["has_slug"] = True
            item["command"] = (f"python3 scripts/scrape_tournament.py "
                               f"{shlex.quote(item['event_id'])} {shlex.quote(slug)} data")
            item["discovery_evidence"] = evidence_path
        if not item["has_slug"]:
            item["reason"] += "; slug absent from cached discovery"
    queue.sort(key=lambda item: (-item["score"], item["start"], item["event_id"]))
    for rank, item in enumerate(queue, 1):
        item["priority"] = rank
    return queue[:limit]


def _cohort(team_id):
    level = team_id.split(":", 1)[1].split(" girls")[0] if ":" in team_id else ""
    match = re.search(r"(?:^|[- ])(\d{1,2}u|\d{1,2}(?:th|st|nd|rd))(?:$|[- ])", level)
    return age_cohort(match.group(1)) if match else None


def audit_identity(cur):
    """Prepare review evidence, not merge decisions or similarity guesses."""
    candidates = []

    def add(kind, raw, division, team, evidence):
        identity = json.dumps([kind, raw or "", division or "", team,
                               evidence.get("group", "")], sort_keys=True)
        candidates.append(("identity:" + _identifier(identity), kind, raw,
                           division, team, json.dumps(evidence, sort_keys=True)))

    for raw, division, team, confidence in cur.execute(
            "SELECT raw_name,division_hint,team_id,confidence FROM team_names"):
        if confidence == "bare":
            add("bare_program", raw, division, team, {
                "reason": "no explicit age or division cohort; never auto-merge across programs",
                "division_age": division_age(division)})
    for raw, division, unclassified in cur.execute(
            "SELECT raw_name,division_hint,unclassified FROM team_name_parts "
            "WHERE unclassified IS NOT NULL AND trim(unclassified)<>''").fetchall():
        row = cur.execute("SELECT team_id FROM team_names WHERE raw_name=? "
                          "AND division_hint=?", (raw, division)).fetchone()
        add("unclassified_fragment", raw, division, row[0] if row else "", {
            "fragment": unclassified,
            "reason": "conservative parser retained unknown text; inspect source label"})
    seen = set()
    for source, event, dt, division, team, raw in cur.execute(
            "SELECT 'ee',tournament_id,home_dt_id,division_name,n.team_id,home_team "
            "FROM ee_games JOIN team_names n ON(n.raw_name=home_team AND n.division_hint=division_name) "
            "WHERE home_dt_id IS NOT NULL UNION ALL "
            "SELECT 'ee',tournament_id,away_dt_id,division_name,n.team_id,away_team "
            "FROM ee_games JOIN team_names n ON(n.raw_name=away_team AND n.division_hint=division_name) "
            "WHERE away_dt_id IS NOT NULL"):
        seen.add((str(event), str(dt), division, team, raw))
    by_registration = defaultdict(list)
    for event, dt, division, team, raw in seen:
        if team and raw:
            by_registration[(event, dt, division)].append((team, raw))
    for (event, dt, division), aliases in sorted(by_registration.items()):
        teams = sorted({team for team, _ in aliases})
        if len(teams) < 2 or len({_cohort(team) for team in teams}) > 1:
            continue
        evidence = {"registration": {"event_id": event, "divisionteamid": dt,
                                     "division": division},
                    "raw_aliases": sorted({raw for _, raw in aliases}),
                    "team_ids": teams,
                    "reason": "one provider registration resolves to several IDs in one division; review for name change or incorrect split"}
        for team, raw in aliases:
            add("registration_identity_conflict", raw, division, team, evidence)
    cur.execute("DELETE FROM identity_review")
    cur.executemany("INSERT INTO identity_review VALUES(?,?,?,?,?,?)", candidates)


def rebuild_audits(cur, state=None, today=None):
    for statement in TABLES:
        cur.execute(statement)
    audit_identity(cur)
    audit_coverage(cur, state=state, today=today)
    eligible = audit_results(cur)
    reconcile_matches(cur, eligible)


def ranking_exclusions(cur):
    """Source-qualified exclusions; absent audit tables safely mean none."""
    # Small query-adapter fixtures used by the ranker expose only provider
    # queries, not sqlite_master. Actual sqlite cursors always inspect tables.
    if not isinstance(cur, sqlite3.Cursor):
        return set()
    names = {row[0] for row in cur.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    exclusions = set()
    if "game_quality" in names:
        exclusions.update(game_key(*row) for row in cur.execute(
            "SELECT source,event_id,game_id FROM game_quality "
            "WHERE rank_exclude=1 GROUP BY source,event_id,game_id"))
    if "match_links" in names:
        exclusions.update(game_key(*row) for row in cur.execute(
            "SELECT source,event_id,game_id FROM match_links WHERE is_representative=0"))
    return exclusions


def make_report(con, today=None, limit=None):
    today = today or date.today().isoformat()
    cur = con.cursor()
    quality = [dict(zip(("source", "event_id", "game_id", "category", "rank_exclude",
                         "reason", "evidence"), row)) for row in cur.execute(
        "SELECT * FROM game_quality ORDER BY rank_exclude DESC,source,event_id,game_id")]
    for row in quality:
        row["rank_exclude"] = bool(row["rank_exclude"])
        row["evidence"] = json.loads(row["evidence"])
    coverage = [dict(zip(("source", "event_id", "title", "start_date", "end_date",
                          "scraped_at", "divisions", "games", "category", "next_action"), row))
                for row in cur.execute("SELECT * FROM event_coverage ORDER BY source,start_date,event_id")]
    candidates = [dict(zip(("candidate_id", "kind", "raw_name", "division_hint", "team_id",
                            "evidence"), row)) for row in cur.execute(
        "SELECT * FROM identity_review ORDER BY kind,team_id,raw_name,division_hint")]
    for row in candidates:
        row["evidence"] = json.loads(row["evidence"])
    reviews = [dict(zip(("review_id", "left_source", "left_event_id", "left_game_id",
                         "right_source", "right_event_id", "right_game_id", "basis", "evidence"), row))
               for row in cur.execute("SELECT * FROM match_review ORDER BY review_id")]
    for row in reviews:
        row["evidence"] = json.loads(row["evidence"])
    links = [dict(zip(("canonical_game_id", "source", "event_id", "game_id",
                       "is_representative", "confidence", "basis", "evidence"), row))
             for row in cur.execute("SELECT * FROM match_links ORDER BY canonical_game_id,source")]
    for row in links:
        row["evidence"] = json.loads(row["evidence"])
        row["is_representative"] = bool(row["is_representative"])
    if limit:
        quality, candidates, reviews = quality[:limit], candidates[:limit], reviews[:limit]
    return {
        "schema_version": 1, "generated_at": datetime.now().astimezone().isoformat(),
        "as_of": today,
        "policy": {
            "raw_data_modified": False, "automatic_identity_merges": False,
            "automatic_match_basis": "same resolved teams/date/oriented scores/winner; unique per provider",
            "ranking_exclusions": sorted(EXCLUDE_REASONS) + ["non_representative_exact_duplicate"],
            "ambiguous_results": "preserved in corpus; no outcome inferred from mutually false flags",
        },
        "summary": {
            "quality_findings": dict(sorted(Counter(row["category"] for row in quality).items())),
            "excluded_games": cur.execute("SELECT COUNT(DISTINCT source||':'||event_id||':'||game_id) "
                                          "FROM game_quality WHERE rank_exclude=1").fetchone()[0],
            "linked_game_records": len(links),
            "deduplicated_game_records": sum(not row["is_representative"] for row in links),
            "empty_events": dict(sorted(Counter(row["category"] for row in coverage
                                                 if row["games"] == 0).items())),
            "identity_candidates": dict(sorted(Counter(row["kind"] for row in candidates).items())),
            "match_review_candidates": len(reviews),
        },
        "quality_findings": quality, "coverage": coverage,
        "identity_candidates": candidates, "match_review": reviews,
        "match_links": links, "scrape_queue": prioritized_backlog(today=today),
    }


def _table(headers, rows):
    out = ["| " + " | ".join(headers) + " |",
           "|" + "|".join("---" for _ in headers) + "|"]
    out += ["| " + " | ".join(str(value).replace("|", "\\|") for value in row) + " |"
            for row in rows]
    return "\n".join(out)


def render_markdown(report):
    summary = report["summary"]
    lines = ["# Corpus and ranking data quality", "",
             f"Generated: {report['generated_at']}", "",
             "Raw JSON is unchanged. Empty events are classified from observed metadata; they are not proof of a completed empty tournament.", "",
             "## Result evidence", "",
             _table(["Reason", "Records"], summary["quality_findings"].items()),
             "", f"**{summary['excluded_games']} result records excluded from ranking inputs.**", "",
             "## Cross-provider reconciliation", "",
             f"{summary['linked_game_records']} linked records; {summary['deduplicated_game_records']} exact duplicate records excluded from ranking inputs. "
             f"{summary['match_review_candidates']} candidate pairs require review.", "",
             "## Events without game rows", "",
             _table(["Observed category", "Events"], summary["empty_events"].items()), "",
             "## Identity review", "",
             _table(["Review kind", "Candidates"], summary["identity_candidates"].items()), "",
             "## Prioritized historical scrape queue", ""]
    queue = report["scrape_queue"]
    if queue:
        lines.append(_table(["#", "Event", "Start", "Attempts", "Command"],
                            [(item["priority"], item["event_id"], item["start"], item["attempts"],
                              f"`{item['command']}`" if item["command"] else "source slug required")
                             for item in queue[:25]]))
    else:
        lines.append("No eligible past-due NorCal discoveries remain in the queue.")
    return "\n".join(lines) + "\n"


def write_reports(report, out_dir=OUT):
    out_dir = Path(out_dir)
    atomic_write_json(out_dir / "latest.json", report)
    target = out_dir / "latest.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_markdown(report), encoding="utf-8")
    atomic_write_json(out_dir / "scrape_queue.json", report["scrape_queue"])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=str(DB))
    parser.add_argument("--out", default=str(OUT))
    parser.add_argument("--limit", type=int, help="truncate detailed JSON findings for a diagnostic sample")
    parser.add_argument("--queue-only", action="store_true")
    args = parser.parse_args(argv)
    if args.queue_only:
        print(json.dumps(prioritized_backlog(), indent=2))
        return
    con = sqlite3.connect(f"file:{Path(args.db).resolve()}?mode=ro", uri=True)
    try:
        report = make_report(con, limit=args.limit)
    finally:
        con.close()
    write_reports(report, args.out)
    print(render_markdown(report))


if __name__ == "__main__":
    main()
