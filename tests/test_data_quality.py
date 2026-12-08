import sqlite3
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from build_db import SCHEMA
from data_quality import (rebuild_audits, ranking_exclusions, make_report,
                          prioritized_backlog)
from rank_teams import games_for_team


class DataQualityTests(unittest.TestCase):
    def setUp(self):
        self.con = sqlite3.connect(":memory:")
        self.con.executescript(SCHEMA)
        self.cur = self.con.cursor()
        self.add_team("Alpha", "11u Boys", "alpha:11u")
        self.add_team("Beta", "11u Boys", "beta:11u")
        self.cur.execute("INSERT INTO ee_tournaments VALUES(?,?,?,?)",
                         ("1", "alpha-beta", "Alpha Beta", "2026-12-01T00:00:00"))

    def tearDown(self):
        self.con.close()

    def add_team(self, raw, division, team_id, confidence="normalized"):
        self.cur.execute("INSERT INTO teams VALUES(?,?,?,?,?)",
                         (team_id, raw, "11u", confidence, None))
        self.cur.execute("INSERT INTO team_names VALUES(?,?,?,?)",
                         (raw, division, team_id, confidence))
        self.cur.execute("INSERT INTO team_name_parts VALUES(?,?,?,?,?,?,?,?,?,?)",
                         (raw, division, None, None, None, None, None,
                          "11u", None, None))

    def ee(self, game_id="1", date="11/14/2026", home="Alpha", away="Beta",
           hs="60", aws="55", hw=1, aw=0, event="1", division="11u Boys",
           status="Final", dt=None, away_dt=None):
        self.cur.execute(
            "INSERT INTO ee_games(tournament_id,game_id,date,division_name,home_team,"
            "away_team,home_score,away_score,home_won,away_won,status,home_dt_id,away_dt_id) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (event, game_id, date, division, home, away, hs, aws, hw, aw, status, dt, away_dt))

    def bt(self, game_id="1", date="2026-11-14", home="Alpha", away="Beta",
           hs=60, aws=55, winner="H", event="500", division="11u Boys"):
        self.cur.execute("INSERT OR REPLACE INTO bt_events VALUES(?,?,?,?,?)",
                         (event, "BT event", "2026-11-14", "2026-11-14", None))
        self.cur.execute(
            "INSERT INTO bt_games(event_id,match_id,date,division_name,home_team,"
            "away_team,home_score,away_score,winner,has_result) VALUES(?,?,?,?,?,?,?,?,?,1)",
            (event, game_id, date, division, home, away, hs, aws, winner))

    def raw_games(self):
        return self.con.execute("SELECT * FROM ee_games ORDER BY tournament_id,game_id").fetchall()

    def test_missing_winner_is_not_a_phantom_loss_and_raw_row_is_unchanged(self):
        self.ee(hw=0, aw=0)
        before = self.raw_games()
        rebuild_audits(self.cur, state={}, today="2026-12-07")
        self.assertEqual(before, self.raw_games())
        self.assertEqual([], games_for_team(self.cur, "alpha:11u", None, "boys"))
        finding = self.cur.execute(
            "SELECT category,rank_exclude FROM game_quality").fetchone()
        self.assertEqual(("no_decisive_winner", 1), finding)

    def test_score_winner_conflict_is_conservative_exclusion(self):
        self.ee(hs="20", aws="30", hw=1, aw=0)
        rebuild_audits(self.cur, state={})
        finding = self.cur.execute(
            "SELECT category,rank_exclude FROM game_quality").fetchone()
        self.assertEqual(("score_winner_conflict", 1), finding)

    def test_tied_score_with_one_winner_is_review_only(self):
        self.ee(hs="20", aws="20", hw=1, aw=0)
        rebuild_audits(self.cur, state={})
        finding = self.cur.execute(
            "SELECT category,rank_exclude FROM game_quality").fetchone()
        self.assertEqual(("tied_score_with_winner", 0), finding)
        self.assertEqual(1, len(games_for_team(self.cur, "alpha:11u", None, "boys")))

    def test_exact_cross_provider_duplicate_is_counted_once_even_if_reversed(self):
        self.ee()
        self.bt(home="Beta", away="Alpha", hs=55, aws=60, winner="A")
        before = self.raw_games() + self.con.execute("SELECT * FROM bt_games").fetchall()
        rebuild_audits(self.cur, state={})
        after = self.raw_games() + self.con.execute("SELECT * FROM bt_games").fetchall()
        self.assertEqual(before, after)
        self.assertEqual(2, self.cur.execute("SELECT COUNT(*) FROM match_links").fetchone()[0])
        self.assertEqual(1, self.cur.execute(
            "SELECT COUNT(*) FROM match_links WHERE is_representative=0").fetchone()[0])
        self.assertEqual(1, len(games_for_team(self.cur, "alpha:11u", None, "boys")))
        self.assertEqual(1, len(games_for_team(self.cur, "beta:11u", None, "boys")))
        self.assertEqual(0, self.cur.execute("SELECT COUNT(*) FROM match_review").fetchone()[0])

    def test_repeated_same_provider_candidate_is_not_auto_linked(self):
        self.ee()
        self.bt()
        self.bt(game_id="2")
        rebuild_audits(self.cur, state={})
        self.assertEqual(0, self.cur.execute("SELECT COUNT(*) FROM match_links").fetchone()[0])
        self.assertEqual(3, len(games_for_team(self.cur, "alpha:11u", None, "boys")))

    def test_same_day_different_scores_are_review_not_auto_link(self):
        self.ee()
        self.bt(hs=61)
        rebuild_audits(self.cur, state={})
        self.assertEqual(0, self.cur.execute("SELECT COUNT(*) FROM match_links").fetchone()[0])
        self.assertEqual(1, self.cur.execute("SELECT COUNT(*) FROM match_review").fetchone()[0])
        self.assertEqual(2, len(games_for_team(self.cur, "alpha:11u", None, "boys")))

    def test_bare_resolved_names_do_not_auto_link(self):
        self.cur.execute("UPDATE team_names SET confidence='bare'")
        self.ee()
        self.bt()
        rebuild_audits(self.cur, state={})
        self.assertEqual(0, self.cur.execute("SELECT COUNT(*) FROM match_links").fetchone()[0])

    def test_fastbreak_has_source_game_identity_and_uses_quality_filter(self):
        self.cur.execute("INSERT INTO fb_events VALUES(?,?,?,?,?,?,?,?,?)",
                         ("7", "seven", "Seven", "2026-11-14", "2026-11-14",
                          "Oakland", "1", "", None))
        self.cur.execute(
            "INSERT INTO fb_games(event_id,game_id,date,division_name,home_team,"
            "away_team,home_score,away_score,home_won,away_won,status) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            ("7", 937, "Nov 14", "11u Boys", "Alpha", "Beta",
             60, 55, 1, 0, "FINAL"))
        rebuild_audits(self.cur, state={})
        rows = games_for_team(self.cur, "alpha:11u", None, "boys")
        self.assertEqual(1, len(rows))
        self.assertEqual("fb", rows[0][11]["source"])
        self.assertEqual(937, rows[0][11]["gid"])
        self.assertEqual("2026-11-14", rows[0][0])
        self.cur.execute("INSERT INTO game_quality VALUES('fb','7','937',"
                         "'no_decisive_winner',1,'test exclusion','{}')")
        self.assertEqual([], games_for_team(self.cur, "alpha:11u", None, "boys"))

    def test_zero_game_id_is_not_treated_as_missing(self):
        self.ee(game_id=0)
        rebuild_audits(self.cur, state={})
        rows = games_for_team(self.cur, "alpha:11u", None, "boys")
        self.assertEqual(1, len(rows))
        self.cur.execute("INSERT INTO game_quality VALUES('ee','1','0',"
                         "'invalid_numeric_score',1,'test exclusion','{}')")
        self.assertEqual([], games_for_team(self.cur, "alpha:11u", None, "boys"))

    def test_provider_registration_conflict_creates_both_review_items(self):
        self.add_team("Alpha Black", "11u Boys", "alpha-black:11u")
        self.add_team("Alpha Select", "11u Boys", "alpha-select:11u")
        self.ee(home="Alpha Black", dt=99)
        self.ee(game_id="different-ee", home="Alpha Select", dt=99)
        rebuild_audits(self.cur, state={})
        rows = self.cur.execute(
            "SELECT raw_name,team_id FROM identity_review "
            "WHERE kind='registration_identity_conflict' ORDER BY raw_name").fetchall()
        self.assertEqual([("Alpha Black", "alpha-black:11u"),
                          ("Alpha Select", "alpha-select:11u")], rows)

    def test_unclassified_and_bare_fragments_are_reviewable(self):
        self.cur.execute("UPDATE team_names SET confidence='bare'")
        self.cur.execute("UPDATE team_name_parts SET unclassified='coach unclear'")
        rebuild_audits(self.cur, state={})
        counts = self.con.execute(
            "SELECT kind,COUNT(*) FROM identity_review GROUP BY kind ORDER BY kind").fetchall()
        self.assertIn(("bare_program", 2), counts)
        self.assertIn(("unclassified_fragment", 2), counts)

    def test_upcoming_at_scrape_does_not_claim_event_was_empty_when_played(self):
        self.cur.execute("DELETE FROM ee_games")
        state = {"events": {"ee1": {"source": "ee", "eid": "1", "start": "2026-05-30",
                                     "status": "processed"}}}
        rebuild_audits(self.cur, state=state, today="2026-12-07")
        self.cur.execute("UPDATE ee_tournaments SET scraped_at='2026-05-01T00:00:00' WHERE tournament_id='1'")
        rebuild_audits(self.cur, state=state, today="2026-12-07")
        self.assertEqual("upcoming_at_scrape", self.cur.execute(
            "SELECT category FROM event_coverage").fetchone()[0])

    def test_prioritized_queue_is_explicit_and_scoped(self):
        state = {"events": {
            "1": {"source": "ee", "eid": "261356", "name": "Rising Stars",
                   "start": "2026-05-30", "city": "Oakland, CA", "status": "pending",
                   "slug": "rising-stars"},
            "2": {"source": "ee", "eid": "2", "start": "2026-05-30",
                   "city": "Los Angeles, CA", "status": "pending"},
            "3": {"source": "bt", "eid": "3", "start": "2026-05-30",
                   "city": "Oakland, CA", "status": "pending"},
        }}
        queue = prioritized_backlog(state, today="2026-12-07")
        self.assertEqual(1, len(queue))
        self.assertEqual("261356", queue[0]["event_id"])
        self.assertIn("scrape_tournament.py 261356 rising-stars", queue[0]["command"])

    def test_report_exposes_exclusion_policy_and_counts(self):
        self.ee(hw=0, aw=0)
        self.bt()
        rebuild_audits(self.cur, state={})
        report = make_report(self.con, today="2026-12-07")
        self.assertFalse(report["policy"]["raw_data_modified"])
        self.assertFalse(report["policy"]["automatic_identity_merges"])
        self.assertEqual(1, report["summary"]["excluded_games"])
        self.assertEqual(1, report["summary"]["quality_findings"]["no_decisive_winner"])


if __name__ == "__main__":
    unittest.main()
