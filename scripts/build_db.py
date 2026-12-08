#!/usr/bin/env python3
"""
Load data/*.json (exposureevents) + data/bt_*.json (bracketteam) into SQLite.

Usage:
  python3 build_db.py [db_path]     # default: data/aau.db (rebuilt from scratch)

Per PRD: skips games with HideScores=true, dedups identical rows, preserves
raw team-name strings for later identity resolution. Bracketteam matches round
to winner by score (no isWinner flag); forfeits and sets stored as-is.

Schema:
  ee_tournaments(tournament_id, slug, title, scraped_at)
  ee_divisions(tournament_id, division_id, name)
  ee_games(tournament_id, game_id, date, time, time_zone, game_type, division_id, division_name,
           home_team, away_team, home_score, away_score, home_won, away_won,
           status, venue, court, day_group)
  bt_events(event_id, name, start_date, end_date)
  bt_divisions(event_id, division_id, name)
  bt_teams(event_id, team_id, name, alias, main_team)
  bt_games(event_id, match_id, date, start_hour, division_id, division_name,
           pool, bracket_id, home_team, away_team, home_score, away_score,
           winner ('H'/'A'/NULL), forfeit_winner, is_exhibition, unscheduled,
           has_result, venue, court, home_team_id, away_team_id)
"""
import json, glob, os, sqlite3, stat, sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scrape_state import load as load_state
from team_classification import classify as classify_team_name
from team_identity import event_provider_alias, resolve as resolve_team, SUCCESSORS

SCHEMA = """
CREATE TABLE ee_tournaments(tournament_id TEXT PRIMARY KEY, slug TEXT, title TEXT, scraped_at TEXT);
CREATE TABLE ee_divisions(tournament_id TEXT, division_id INTEGER, name TEXT,
  PRIMARY KEY(tournament_id, division_id));
CREATE TABLE ee_games(tournament_id TEXT, game_id INTEGER, date TEXT, time TEXT, time_zone TEXT,
  game_type TEXT, division_id INTEGER, division_name TEXT,
  home_team TEXT, away_team TEXT, home_score TEXT, away_score TEXT,
  home_won INTEGER, away_won INTEGER, status TEXT, venue TEXT, court TEXT, day_group TEXT,
  home_slug TEXT, away_slug TEXT, home_dt_id INTEGER, away_dt_id INTEGER,
  PRIMARY KEY(tournament_id, game_id));
CREATE TABLE bt_events(event_id INTEGER PRIMARY KEY, name TEXT, start_date TEXT, end_date TEXT,
  scraped_at TEXT);
CREATE TABLE scrape_runs(source TEXT, job TEXT, started_at TEXT, finished_at TEXT,
  status TEXT, stats TEXT, note TEXT, PRIMARY KEY(source, job));
CREATE TABLE scrape_content(source TEXT PRIMARY KEY, last_event_end TEXT, last_event_id TEXT,
  last_game_date TEXT, updated_at TEXT);
CREATE TABLE teams(team_id TEXT PRIMARY KEY, program TEXT, level TEXT,
  confidence TEXT, successor_of TEXT);
CREATE TABLE team_names(raw_name TEXT, division_hint TEXT, team_id TEXT, confidence TEXT,
  PRIMARY KEY(raw_name, division_hint));
CREATE TABLE team_name_parts(raw_name TEXT, division_hint TEXT,
  club TEXT, team_name TEXT, subteam TEXT, circuit TEXT, coach TEXT,
  age TEXT, grade TEXT, unclassified TEXT,
  PRIMARY KEY(raw_name, division_hint));
CREATE TABLE bt_divisions(event_id INTEGER, division_id INTEGER, name TEXT,
  PRIMARY KEY(event_id, division_id));
CREATE TABLE bt_teams(event_id INTEGER, team_id INTEGER, name TEXT, alias TEXT, main_team TEXT,
  PRIMARY KEY(event_id, team_id));
CREATE TABLE bt_games(event_id INTEGER, match_id INTEGER, date TEXT, start_hour TEXT,
  division_id INTEGER, division_name TEXT, pool TEXT, bracket_id INTEGER,
  home_team TEXT, away_team TEXT, home_score INTEGER, away_score INTEGER,
  winner TEXT, forfeit_winner TEXT, is_exhibition INTEGER, unscheduled INTEGER,
  has_result INTEGER, venue TEXT, court TEXT, home_team_id INTEGER, away_team_id INTEGER,
  PRIMARY KEY(event_id, match_id));
CREATE TABLE fb_events(event_id TEXT PRIMARY KEY, slug TEXT, title TEXT,
  start_date TEXT, end_date TEXT, city TEXT, tenant INTEGER, url TEXT, scraped_at TEXT);
CREATE TABLE fb_divisions(event_id TEXT, division_id INTEGER, name TEXT,
  games INTEGER, scored INTEGER, PRIMARY KEY(event_id, division_id));
CREATE TABLE fb_games(event_id TEXT, game_id INTEGER, date TEXT, weekday TEXT,
  time TEXT, division_name TEXT, pool TEXT, home_team TEXT, away_team TEXT,
  home_score INTEGER, away_score INTEGER, home_won INTEGER, away_won INTEGER,
  status TEXT, venue TEXT, court TEXT,
  PRIMARY KEY(event_id, game_id));
CREATE TABLE fb_team_links(event_id TEXT, game_id INTEGER, side TEXT,
  provider_team_id TEXT, team_id TEXT, confidence TEXT,
  PRIMARY KEY(event_id, game_id, side));
CREATE INDEX idx_ee_team_home ON ee_games(home_team);
CREATE INDEX idx_ee_team_away ON ee_games(away_team);
CREATE INDEX idx_ee_date ON ee_games(date);
CREATE INDEX idx_bt_team_home ON bt_games(home_team);
CREATE INDEX idx_bt_team_away ON bt_games(away_team);
CREATE INDEX idx_bt_date ON bt_games(date);
CREATE INDEX idx_fb_team_home ON fb_games(home_team);
CREATE INDEX idx_fb_team_away ON fb_games(away_team);
CREATE INDEX idx_fb_date ON fb_games(date);
"""


def load_ee(cur, path):
    d = json.load(open(path))
    tid = str(d["tournament_id"])
    title = ((d.get("metadata") or {}).get("title", "").replace("&#39;", "'"))
    cur.execute("INSERT OR REPLACE INTO ee_tournaments VALUES (?,?,?,?)",
                (tid, d.get("tournament_slug"), title, d.get("scraped_at")))
    for dv in d.get("divisions", []):
        cur.execute("INSERT OR REPLACE INTO ee_divisions VALUES (?,?,?)",
                    (tid, dv["Id"], dv.get("Name")))
    n = skipped = 0
    for g in d.get("games", []):
        if g.get("HideScores"):
            skipped += 1
            continue
        cur.execute("""INSERT OR REPLACE INTO ee_games VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
            tid, g.get("Id"), g.get("DateFormatted"), g.get("TimeFormatted"),
            g.get("TimeZone"), g.get("GameTypeName"), g.get("DivisionId"),
            g.get("_division_name") or g.get("DivisionName"),
            g.get("HomeTeamName"), g.get("AwayTeamName"),
            g.get("HomeTeamScoreDisplay"), g.get("AwayTeamScoreDisplay"),
            None if g.get("HomeTeamIsWinner") is None else int(g["HomeTeamIsWinner"]),
            None if g.get("AwayTeamIsWinner") is None else int(g["AwayTeamIsWinner"]),
            g.get("Status"), g.get("Venue") or g.get("VenueName"), g.get("CourtName"),
            g.get("_day_group"),
            g.get("HomeTeamNameSlug"), g.get("AwayTeamNameSlug"),
            g.get("HomeDivisionTeamId"), g.get("AwayDivisionTeamId")))
        n += 1
    return n, skipped


def load_bt(cur, path):
    d = json.load(open(path))
    eid = int(d["event_id"])
    cur.execute("INSERT OR REPLACE INTO bt_events VALUES (?,?,?,?,?)",
                (eid, d.get("event_name"), d.get("start_date"), d.get("end_date"),
                 d.get("scraped_at")))
    for dv in d.get("divisions", []):
        cur.execute("INSERT OR REPLACE INTO bt_divisions VALUES (?,?,?)",
                    (eid, dv["id"], dv.get("division_name")))
    for tm in d.get("teams", []):
        cur.execute("INSERT OR REPLACE INTO bt_teams VALUES (?,?,?,?,?)",
                    (eid, tm["id"], tm.get("name"), tm.get("alias"), tm.get("main_team")))
    n = 0
    for m in d.get("games", []):
        hs, aws = m.get("score_home_team"), m.get("score_away_team")
        winner = None
        if isinstance(hs, int) and isinstance(aws, int) and m.get("has_result"):
            winner = "H" if hs > aws else ("A" if aws > hs else None)
        court = m.get("court") or {}
        venue = (court.get("venue") or {}).get("name")
        cur.execute("""INSERT OR REPLACE INTO bt_games VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
            eid, m.get("id"), m.get("date"), m.get("start_hour"),
            m.get("_division_id"), m.get("_division_name"),
            (m.get("pool") or {}).get("pool_name"),
            m.get("bracket_id"), m.get("top"), m.get("bottom"), hs, aws,
            winner, m.get("forfeit_winner"),
            int(bool(m.get("is_exhibition") or m.get("home_exhibition") or m.get("away_exhibition"))),
            int(bool(m.get("unscheduled"))), int(bool(m.get("has_result"))),
            venue, court.get("court_name"), m.get("home_team_id"), m.get("away_team_id")))
        n += 1
    return n


def load_fb(cur, path):
    """Load a FastBreak Compete scrape (data/fb_<event_id>.json)."""
    d = json.load(open(path))
    meta = d.get("metadata", {})
    eid = str(meta.get("event_id"))
    event_url = meta.get("url") or (
        f"https://events.fastbreakcompete.ai/event/{eid}-{meta.get('slug', '')}")
    cur.execute("INSERT OR REPLACE INTO fb_events VALUES (?,?,?,?,?,?,?,?,?)",
                (eid, meta.get("slug"), meta.get("title"),
                 meta.get("start_date"), meta.get("end_date"),
                 meta.get("city"), meta.get("tenant"), event_url,
                 d.get("scraped_at")))
    for dv in d.get("divisions", []):
        cur.execute("INSERT OR REPLACE INTO fb_divisions VALUES (?,?,?,?,?)",
                    (eid, dv["Id"], dv.get("Name"), dv.get("games"),
                     dv.get("scored")))
    n = 0
    for g in d.get("games", []):
        hw = 1 if g.get("home_winner") else (0 if g.get("away_winner") else None)
        aw = 1 if g.get("away_winner") else (0 if g.get("home_winner") else None)
        cur.execute("""INSERT OR REPLACE INTO fb_games VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
            eid, int(g.get("game_id") or 0), g.get("date"),
            g.get("weekday"), g.get("time"), g.get("division_name"),
            g.get("pool"), g.get("home_team"), g.get("away_team"),
            g.get("home_score"),             g.get("away_score"), hw, aw,
            g.get("status"), g.get("venue"), g.get("court")))
        for side in ("home", "away"):
            team_id = event_provider_alias(eid, g.get(side + "_team_id"))
            if team_id:
                cur.execute("INSERT OR REPLACE INTO fb_team_links VALUES (?,?,?,?,?,?)",
                            (eid, int(g["game_id"]), side,
                             str(g.get(side + "_team_id") or ""), team_id, "curated"))
        n += 1
    return n


def build_teams(cur):
    """Resolve every distinct (raw name, division) pair to a team_id.

    teams: one row per team_id (program + level split on last ':').
    team_names: the mapping actually used at query time.
    team_name_parts: source-label components, independent of identity.
    """
    pairs = set()
    for tbl, hcol, acol, dcol in [
            ("ee_games", "home_team", "away_team", "division_name"),
            ("bt_games", "home_team", "away_team", "division_name"),
            ("fb_games", "home_team", "away_team", "division_name")]:
        for col in (hcol, acol):
            for (name, div) in cur.execute(
                    f"SELECT DISTINCT {col}, {dcol} FROM {tbl} WHERE {col} IS NOT NULL AND {col} != ''"):
                pairs.add((name.strip(), (div or "").strip()))
    for raw, div in sorted(pairs):
        team_id, conf = resolve_team(raw, div)
        if ":" in team_id:
            program, level = team_id.rsplit(":", 1)
        else:
            program, level = team_id, ""
        succ = SUCCESSORS.get(team_id)
        cur.execute("INSERT OR IGNORE INTO teams VALUES (?,?,?,?,?)",
                    (team_id, program, level,
                     "curated" if conf == "override" else conf, succ))
        cur.execute("INSERT OR REPLACE INTO team_names VALUES (?,?,?,?)",
                    (raw, div, team_id, conf))
        parts = classify_team_name(raw, div)
        cur.execute("""
            INSERT OR REPLACE INTO team_name_parts(
                raw_name, division_hint, club, team_name, subteam, circuit,
                coach, age, grade, unclassified)
            VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (raw, div, parts["club"], parts["team_name"],
                     parts["subteam"], parts["circuit"], parts["coach"],
                     parts["age"], parts["grade"], parts["unclassified"]))
    return len(pairs)


def _prepare_existing_db_for_replace(db_path):
    """Quiesce an old WAL database and return its permission bits."""
    if not db_path.exists():
        return None
    mode = stat.S_IMODE(db_path.stat().st_mode)
    old_con = sqlite3.connect(db_path)
    was_wal = False
    try:
        row = old_con.execute("PRAGMA journal_mode").fetchone()
        was_wal = bool(row and row[0].lower() == "wal")
        if was_wal:
            try:
                checkpoint = old_con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
                if checkpoint and checkpoint[0]:
                    raise RuntimeError("active WAL readers or writers")
                changed = old_con.execute("PRAGMA journal_mode=DELETE").fetchone()
                if not changed or changed[0].lower() != "delete":
                    raise RuntimeError("could not leave WAL mode")
            except sqlite3.Error as e:
                raise RuntimeError(
                    f"could not quiesce existing database: {e}; "
                    "close active connections; database left unchanged") from e
    finally:
        old_con.close()

    if was_wal:
        # Once checkpointed and converted, no old sidecar may accompany the
        # replacement inode. Switching journal modes normally removes both.
        for suffix in ("-wal", "-shm"):
            try:
                db_path.with_name(db_path.name + suffix).unlink()
            except FileNotFoundError:
                pass
    return mode


def main(db_path="data/aau.db"):
    db_path = Path(db_path)
    ee_files = sorted(glob.glob("data/[0-9]*.json"))
    bt_files = sorted(glob.glob("data/bt_*.json"))
    fb_files = sorted(glob.glob("data/fb_*.json"))
    if not (ee_files or bt_files or fb_files):
        raise RuntimeError("no source tournament files found; database left unchanged")

    fd, tmp_name = tempfile.mkstemp(
        dir=str(db_path.parent), prefix=db_path.name + ".", suffix=".tmp")
    os.close(fd)
    tmp_path = Path(tmp_name)
    con = None
    try:
        con = sqlite3.connect(tmp_path)
        cur = con.cursor()
        cur.executescript(SCHEMA)
        cur.execute("BEGIN")
        ee_n = ee_skip = bt_n = fb_n = 0
        failures = []
        processed = []

        for f in ee_files:
            cur.execute("SAVEPOINT source_file")
            try:
                n, s = load_ee(cur, f)
            except Exception as e:
                cur.execute("ROLLBACK TO source_file")
                cur.execute("RELEASE source_file")
                failures.append(f)
                print(f"EE FAIL {f}: {e}", file=sys.stderr)
            else:
                cur.execute("RELEASE source_file")
                ee_n += n
                ee_skip += s
                processed.append(("ee", Path(f).stem, n))

        for f in bt_files:
            cur.execute("SAVEPOINT source_file")
            try:
                n = load_bt(cur, f)
            except Exception as e:
                cur.execute("ROLLBACK TO source_file")
                cur.execute("RELEASE source_file")
                failures.append(f)
                print(f"BT FAIL {f}: {e}", file=sys.stderr)
            else:
                cur.execute("RELEASE source_file")
                bt_n += n
                processed.append(("bt", Path(f).stem[3:], None))

        for f in fb_files:
            cur.execute("SAVEPOINT source_file")
            try:
                n = load_fb(cur, f)
            except Exception as e:
                cur.execute("ROLLBACK TO source_file")
                cur.execute("RELEASE source_file")
                failures.append(f)
                print(f"FB FAIL {f}: {e}", file=sys.stderr)
            else:
                cur.execute("RELEASE source_file")
                fb_n += n
                processed.append(("fb", Path(f).stem[3:], None))

        if failures:
            raise RuntimeError(
                f"{len(failures)} source file(s) failed to load; database left unchanged")

        state = load_state()
        for key, r in state.get("runs", {}).items():
            cur.execute("INSERT OR REPLACE INTO scrape_runs VALUES (?,?,?,?,?,?,?)",
                        (r.get("source"), r.get("job"), r.get("started_at"),
                         r.get("finished_at"), r.get("status"),
                         json.dumps(r.get("stats", {})), r.get("note")))
        for source, c in state.get("content", {}).items():
            cur.execute("INSERT OR REPLACE INTO scrape_content VALUES (?,?,?,?,?)",
                        (source, c.get("last_event_end"), str(c.get("last_event_id"))
                         if c.get("last_event_id") is not None else None,
                         c.get("last_game_date"), c.get("updated_at")))
        n_pairs = build_teams(cur)
        # Derived audits never edit raw provider rows. Exact duplicate links
        # and missing/conflicting-winner exclusions are shared with rank_teams.
        from data_quality import rebuild_audits
        rebuild_audits(cur, state=state)
        distinct_home_teams = {
            source: cur.execute(
                f"SELECT COUNT(DISTINCT home_team) FROM {source}_games").fetchone()[0]
            for source in ("ee", "bt", "fb")
        }

        integrity = cur.execute("PRAGMA integrity_check").fetchone()
        if not integrity or integrity[0] != "ok":
            raise RuntimeError(f"SQLite integrity check failed: {integrity}")
        foreign_keys = cur.execute("PRAGMA foreign_key_check").fetchall()
        if foreign_keys:
            raise RuntimeError(f"SQLite foreign key check failed: {foreign_keys[:3]}")

        con.commit()
        con.close()
        con = None
        existing_mode = _prepare_existing_db_for_replace(db_path)
        if existing_mode is not None:
            os.chmod(tmp_path, existing_mode)
        os.replace(tmp_path, db_path)

                # Essential side effects happen before optional console reporting.
        # One locked/atomic ledger write avoids hundreds of full-file rewrites.
        ledger_synced = True
        try:
            from scrape_state import mark_processed_many

            mark_processed_many(processed)
        except Exception as exc:
            ledger_synced = False
            print(f"WARNING: database updated, ledger processed sweep failed: {exc}",
                  file=sys.stderr)


        print(f"teams: {n_pairs} (raw name, division) pairs resolved")
        print(f"ee: {len(ee_files)} tournaments, {ee_n} games loaded ({ee_skip} HideScores skipped)")
        print(f"bt: {len(bt_files)} events, {bt_n} games loaded")
        print(f"fb: {len(fb_files)} events, {fb_n} games loaded")
        for source in ("ee", "bt", "fb"):
            print(f"{source} distinct home teams:", distinct_home_teams[source])
        print(f"-> {db_path}")
        try:
            # Optional reporting must not prevent ingestion at import time.
            from db_update_report import render_report, report_after_update
            report = report_after_update(
                db_path,
                source_files={"ee": [Path(f) for f in ee_files],
                              "bt": [Path(f) for f in bt_files],
                              "fb": [Path(f) for f in fb_files]},
                load_stats={"ee": {"hide_scores_skipped": ee_skip}},
                ledger_synced=ledger_synced)
            print(render_report(report), end="")
        except Exception as exc:
            # Optional diagnostics cannot invalidate an atomically replaced DB.
            print(f"WARNING: database updated, report generation failed: {exc}",
                  file=sys.stderr)
    finally:
        if con is not None:
            con.close()
        try:
            tmp_path.unlink()
        except FileNotFoundError:
            pass


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "data/aau.db")
