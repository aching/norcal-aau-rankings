import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_db
from build_db import SCHEMA
from db_update_report import (
    _normalized_game_date, make_report, reconcile_files, render_report,
    report_after_update, summarize_backlog, summarize_database, write_report)


NOW = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)


def event(source, eid, status="pending", start=None, city="San Jose", retry=""):
    return {"source": source, "eid": str(eid), "status": status,
            "start": start, "city": city, "name": f"Event {eid}",
            "next_retry": retry, "attempts": 1}


class DatabaseReportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db_path = Path(self.temp.name) / "aau.db"
        self.con = sqlite3.connect(self.db_path)
        self.addCleanup(self.con.close)
        self.con.executescript(SCHEMA)
        # EE: two files and two divisions but only one event with game rows.
        self.con.execute("INSERT INTO ee_divisions VALUES ('1',1,'14U')")
        self.con.execute("INSERT INTO ee_divisions VALUES ('1',2,'13U')")
        self.con.execute("""INSERT INTO ee_games(tournament_id, game_id, date, status,
                            home_team) VALUES ('1',100,'9/7/2026','Final','EE Home')""")
        self.con.execute("""INSERT INTO ee_games(tournament_id, game_id, date, status,
                            home_team) VALUES ('1',101,'9/20/2026',NULL,'EE Home 2')""")
        # BT: one explicit result and one scheduled match.
        self.con.execute("INSERT INTO bt_divisions VALUES ('2',1,'14U')")
        self.con.execute("""INSERT INTO bt_games(event_id, match_id, date, has_result,
                            home_team) VALUES (2,200,'2026-11-20',1,'BT Home')""")
        self.con.execute("""INSERT INTO bt_games(event_id, match_id, date, has_result,
                            home_team) VALUES (2,201,'2026-12-05',0,'BT Home')""")
        # FB: explicit final and scheduled states.
        self.con.execute("INSERT INTO fb_divisions VALUES ('3',1,'14U',2,1)")
        self.con.execute("""INSERT INTO fb_games(event_id, game_id, date, status,
                            home_won, home_team) VALUES ('3',300,'Sep 20','FINAL',1,'FB Home')""")
        self.con.execute("""INSERT INTO fb_games(event_id, game_id, date, status,
                            home_team) VALUES ('3',301,'Nov 15','Scheduled','FB Home')""")
        self.con.execute("INSERT INTO teams(team_id) VALUES ('one')")
        self.con.execute("INSERT INTO team_names VALUES ('Raw','14U','one','manual')")
        self.con.execute("INSERT INTO team_name_parts(raw_name,division_hint) VALUES ('Raw','14U')")
        self.con.commit()
        source_dir = Path(self.temp.name) / "source_json"
        source_dir.mkdir()
        self.files = {"ee": [source_dir / "1.json", source_dir / "99.json"],
                      "bt": [source_dir / "bt_2.json"], "fb": [source_dir / "fb_3.json"]}
        for path in self.files["ee"] + self.files["bt"]:
            path.write_text("{}")
        self.files["fb"][0].write_text(json.dumps(
            {"metadata": {"start_date": "2026-09-19T00:00:00.000000Z"}}))
        self.load_stats = {"ee": {"hide_scores_skipped": 7}}

    def test_database_metrics_distinguish_files_games_and_statuses(self):
        summary = summarize_database(self.con, self.files, self.load_stats)
        self.assertEqual(summary["integrity"], "ok")
        ee = summary["sources"]["ee"]
        self.assertEqual((ee["event_files"], ee["events_with_game_rows"]), (2, 1))
        self.assertEqual(ee["divisions"], 2)
        self.assertEqual(ee["game_rows"], 2)
        self.assertEqual(ee["result_games"], 1)
        self.assertEqual(ee["scheduled_games"], 0)
        self.assertEqual(ee["other_or_unclassified_games"], 1)
        self.assertEqual(ee["hide_scores_skipped_this_build"], 7)
        bt = summary["sources"]["bt"]
        self.assertEqual((bt["result_games"], bt["scheduled_games"]), (1, 1))
        fb = summary["sources"]["fb"]
        self.assertEqual((fb["result_games"], fb["scheduled_games"]), (1, 1))
        totals = summary["sources"]["totals"]
        self.assertEqual(totals["event_files"], 4)
        self.assertEqual(totals["events_with_game_rows"], 3)
        self.assertEqual(totals["divisions"], 4)
        self.assertEqual(totals["game_rows"], 6)
        self.assertEqual(totals["result_games"], 3)
        self.assertEqual(totals["scheduled_games"], 2)
        self.assertEqual(totals["other_or_unclassified_games"], 1)
        self.assertEqual(summary["teams"]["classified_pairs"], 1)

    def test_game_categories_never_overlap_and_null_flags_stay_unknown(self):
        # Pathological FB flags must not count Scheduled as both final/result
        # and scheduled. A missing BT has_result flag is not evidence either way.
        self.con.execute("""INSERT INTO fb_games(event_id, game_id, status,
                            home_won, home_team) VALUES ('3',302,'Scheduled',1,'FB Home')""")
        self.con.execute("""INSERT INTO bt_games(event_id, match_id, has_result,
                            home_team) VALUES (2,202,NULL,'BT Home')""")
        summary = summarize_database(self.con, self.files)["sources"]
        fb = summary["fb"]
        self.assertEqual((fb["result_games"], fb["scheduled_games"],
                          fb["other_or_unclassified_games"]), (2, 1, 0))
        bt = summary["bt"]
        self.assertEqual((bt["result_games"], bt["scheduled_games"],
                          bt["other_or_unclassified_games"]), (1, 1, 1))

    def test_latest_games_normalize_dates_and_separate_later_schedules(self):
        summary = summarize_database(self.con, self.files)["sources"]
        ee = summary["ee"]
        self.assertEqual(ee["latest_game"]["date"], "2026-09-20")
        self.assertEqual(ee["latest_game"]["raw_date"], "9/20/2026")
        self.assertEqual(ee["latest_result_game"]["date"], "2026-09-07")
        self.assertEqual(ee["latest_game"]["matchup"], "EE Home 2 vs TBD")
        self.assertIsNotNone(ee["latest_game"]["source_file_updated_at"])
        bt = summary["bt"]
        self.assertEqual(bt["latest_game"]["date"], "2026-12-05")
        self.assertEqual(bt["latest_game"]["status"], "Scheduled")
        self.assertEqual(bt["latest_result_game"]["date"], "2026-11-20")
        fb = summary["fb"]
        self.assertEqual(fb["latest_game"]["date"], "2026-11-15")
        self.assertTrue(fb["latest_game"]["year_from_event_metadata"])
        self.assertEqual(fb["latest_result_game"]["date"], "2026-09-20")
        self.assertIsNotNone(fb["latest_game"]["source_file_updated_at"])

    def test_game_date_parser_handles_metadata_and_full_month_name_years(self):
        self.assertEqual(_normalized_game_date("Sep 20", 2026),
                         ("2026-09-20", True))
        self.assertEqual(_normalized_game_date("Nov 21, 2026"),
                         ("2026-11-21", False))
        self.assertIsNone(_normalized_game_date("Not a date", 2026))

    def test_latest_game_orders_same_day_am_pm_times_numerically(self):
        for game_id, value in ((302, "9:50 AM PT"), (303, "10:00 AM PT")):
            self.con.execute("""INSERT INTO fb_games(event_id, game_id, date, time,
                                status, home_team) VALUES ('3',?,'Nov 15',?, 'Scheduled','FB Home')""",
                             (game_id, value))
        latest = summarize_database(self.con, self.files)["sources"]["fb"]["latest_game"]
        self.assertEqual(latest["game_id"], "303")
        self.assertEqual(latest["date"], "2026-11-15")

    def test_backlog_buckets_scope_dates_retries_and_oldest_examples(self):
        state = {"events": {str(i): e for i, e in enumerate([
            event("ee", 1, "processed", "2020-01-01"),
            event("ee", 2, "pending", "2025-01-02", "Sacramento"),
            event("ee", 3, "failed", "2026-10-01", retry="2031-01-01"),
            event("ee", 4, "pending", "2027-01-01"),
            event("ee", 5, "pending", None),
            event("ee", 6, "empty", "2025-01-01", "Las Vegas"),
            event("ee", 7, "downloaded", "2020-01-01"),
            event("ee", 8, "gone", "2024-06-01"),
            # Insert the oldest event later than the other examples to ensure
            # the report sorts candidates before taking its ten oldest.
            event("ee", 9, "pending", "2023-06-01", retry="2030-01-01"),
            event("bt", 10, "pending", "2026-12-01", "Santa Clara"),
        ])}}
        result = summarize_backlog(state, "2026-11-30")
        total = result["totals"]
        self.assertEqual(total["total"], 7)
        self.assertEqual(total["due_now"], 5)
        self.assertEqual(total["historical"], 4)
        self.assertEqual(total["historical_before_current_year"], 3)
        self.assertEqual(total["upcoming"], 2)
        self.assertEqual(total["undated"], 1)
        self.assertEqual(total["out_of_scope"], 1)
        self.assertEqual(result["all_discovered_outstanding"], 8)
        self.assertEqual(result["ee"]["historical"], 4)
        self.assertEqual(result["bt"]["upcoming"], 1)
        self.assertEqual(set(total["historical_by_year"]),
                         {"2023", "2024", "2025", "2026"})
        self.assertEqual(total["historical_by_year"]["2023"]["due_now"], 0)
        self.assertEqual(result["oldest_historical_examples"][0]["key"], "ee:9")
        keys = [example["key"] for example in result["oldest_historical_examples"]]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual(result["ledger_statuses_all_scopes"]["processed"], 1)

    def test_file_ledger_reconciliation_normalizes_numeric_ids(self):
        state = {"events": {
            "ee:0001": event("ee", "0001", "processed"),
            "ee:99": event("ee", 99, "pending"),
            "bt:other": event("bt", 99, "processed"),
        }}
        result = reconcile_files(state, self.files)
        self.assertEqual(result["ee"]["ledger_processed_files"], 1)
        self.assertEqual(result["ee"]["files_without_ledger_entry"], 0)
        self.assertEqual(result["ee"]["loaded_files_not_ledger_processed"], 1)
        self.assertEqual(result["bt"]["files_without_ledger_entry"], 1)
        self.assertEqual(result["bt"]["missing_ledger_examples"], ["bt:2"])
        self.assertEqual(result["fb"]["loaded_files_not_ledger_processed"], 1)

    def test_markdown_and_history_are_retained(self):
        report = make_report(
            self.con, source_files=self.files, state={"events": {}},
            load_stats=self.load_stats, ledger_synced=True, generated_at=NOW)
        markdown = render_report(report)
        self.assertIn("**4 source events**", markdown)
        self.assertIn("**6 games loaded**", markdown)
        self.assertIn("Historical backlog by start year", markdown)
        self.assertIn("HideScores skipped", markdown)
        self.assertIn("Most recent game by source", markdown)
        self.assertIn("2026-09-20", markdown)
        self.assertIn("2026-12-05 | BT Home vs TBD", markdown)
        self.assertIn("2026-11-15 | FB Home vs TBD", markdown)
        self.assertIn("| TOTAL | 4 | 3 | 4 | 6 | 3 | 2 | 1 | — | — |", markdown)
        report_dir = Path(self.temp.name) / "reports"
        write_report(report, markdown, report_dir)
        second = dict(report, generated_at="2026-11-30T12:01:00+00:00")
        write_report(second, report_dir=report_dir)
        self.assertIn("2026-11-30T12:01:00+00:00",
                      (report_dir / "latest.md").read_text())
        lines = (report_dir / "history.jsonl").read_text().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(json.loads(lines[-1])["generated_at"],
                         "2026-11-30T12:01:00+00:00")
        self.assertEqual(json.loads(lines[-1])["database"]["integrity"], "ok")

    def test_report_after_update_reads_db_and_writes_beside_it(self):
        report = report_after_update(
            self.db_path, source_files=self.files, state={"events": {}},
            load_stats=self.load_stats, ledger_synced=False, generated_at=NOW)
        self.assertFalse(report["ledger_processed_sweep_succeeded"])
        expected = Path(self.temp.name) / "db_reports"
        self.assertTrue((expected / "latest.md").exists())
        self.assertTrue((expected / "latest.json").exists())
        self.assertEqual(len((expected / "history.jsonl").read_text().splitlines()), 1)

    def test_concurrent_generation_is_serialized_with_writes(self):
        original_make = make_report
        guard = threading.Lock()
        active = {"now": 0, "maximum": 0}
        errors = []

        def measured_make(*args, **kwargs):
            with guard:
                active["now"] += 1
                active["maximum"] = max(active["maximum"], active["now"])
            time.sleep(0.03)
            try:
                return original_make(*args, **kwargs)
            finally:
                with guard:
                    active["now"] -= 1

        def run():
            try:
                report_after_update(self.db_path, source_files=self.files,
                                    state={"events": {}}, load_stats=self.load_stats)
            except Exception as exc:
                errors.append(exc)

        with mock.patch("db_update_report.make_report", side_effect=measured_make):
            workers = [threading.Thread(target=run) for _ in range(5)]
            for worker in workers:
                worker.start()
            for worker in workers:
                worker.join(5)
        self.assertFalse(errors, errors)
        self.assertTrue(all(not worker.is_alive() for worker in workers))
        self.assertEqual(active["maximum"], 1)
        history = Path(self.temp.name) / "db_reports" / "history.jsonl"
        self.assertEqual(len(history.read_text().splitlines()), 5)


class BuildDbReportIntegrationTests(unittest.TestCase):
    def test_successful_build_writes_report_and_preserves_db_on_report_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            cwd = os.getcwd()
            self.addCleanup(os.chdir, cwd)
            os.chdir(directory)
            data = Path("data")
            data.mkdir()
            fixture = [{
                "event_id": 1, "home_team": "TM Falcons Black", "away_team": "Fury",
                "division_name": "14U Boys", "home_score": 40, "away_score": 30,
                "home_winner": True, "status": "final", "home_team_id": "11",
                "date": "2026-05-30"}]
            (data / "fb_event.json").write_text(json.dumps({
                "tournament_id": "fb_event", "event_id": "fb_event", "metadata": {},
                "games": fixture, "divisions": []}))
            with mock.patch("build_db.load_state", return_value={"runs": {}, "content": {}}), \
                 mock.patch("db_update_report.load_state", return_value={"events": {}}), \
                 mock.patch("scrape_state.mark_processed_many"):
                build_db.main("data/aau.db")
                self.assertTrue(Path("data/db_reports/latest.md").exists())
                self.assertTrue(Path("data/db_reports/history.jsonl").exists())
                with mock.patch("sys.stderr", new_callable=io.StringIO) as stderr:
                    with mock.patch("db_update_report.report_after_update",
                                    side_effect=RuntimeError("locked report")):
                        build_db.main("data/aau.db")
                    # Simulate an optional reporting import failure. Ingestion
                    # and the atomic replacement must still complete.
                    with mock.patch.dict(sys.modules, {"db_update_report": None}):
                        build_db.main("data/aau.db")
            self.assertTrue(Path("data/aau.db").exists())
            self.assertEqual(stderr.getvalue().count(
                "database updated, report generation failed"), 2)


if __name__ == "__main__":
    unittest.main()
