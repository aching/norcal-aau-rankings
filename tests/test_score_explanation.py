import sqlite3
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from build_db import SCHEMA
from build_site import team_page
from current_team_notes import current_note
from score_explanation import render_score_explanation, source_event_link


def components():
    return {"model": "form_and_resume_composite", "as_of": "2026-12-07",
            "seed": 0.9, "iterated_pre_ceiling": 0.3,
            "shrink_factor": 0.5, "iteration_after_shrinking": 0.15,
            "sos": 0.1, "win_pct_multiplier": 0.7, "ceiling": None,
            "circuit_floor": {"applied": False},
            "score_after_all_adjustments": 0.105,
            "per_game": [{"date": "2026-12-01", "opponent": "<script>alert(1)</script>",
                          "won": True, "source": "ee", "event_id": "123", "game_id": "9",
                          "tier_weight": 1.0, "decay": 1.0, "margin_multiplier": 0.85,
                          "title_prestige_multiplier": 1.25, "opponent_strength_in_pass": 0.2,
                          "points": 0.25, "source_detail": {"slug": "alpha-team", "dt": 27}}],
            "per_game_basis": "final scoring pass"}


class ScoreExplanationTests(unittest.TestCase):
    def test_rendered_trace_is_current_and_escapes_source_names(self):
        html = render_score_explanation(components())
        self.assertIn("How this composite score was built", html)
        self.assertIn("2026-12-01", html)
        self.assertIn("0.250", html)
        self.assertIn("divisionteamid=27", html)
        self.assertNotIn("<script>alert", html)
        self.assertNotIn("javascript:", html)
        self.assertEqual("", render_score_explanation(None))

    def test_floor_h2h_explanation_preserves_scores_and_escapes_ids(self):
        data = components()
        data["placement_overrides"] = [{
            "kind": "fresh_series_over_floor", "winner": "winner:14u",
            "loser": "<loser>&:14u", "winner_wins": 1, "loser_wins": 0}]
        html = render_score_explanation(data)
        self.assertIn("Placement correction", html)
        self.assertIn("1-0", html)
        self.assertIn("numerical scores below remain unchanged", html)
        self.assertNotIn("<loser>", html)

    def test_source_links_use_known_provider_metadata_only(self):
        for source in ("fb", "unknown", "ee"):
            with self.subTest(source=source):
                row = {"source": source, "event_id": "3", "game_id": "4",
                       "source_detail": {}}
                label = source_event_link(row)
                self.assertIn("game 4", label)
                if source == "ee":
                    self.assertNotIn("<a", label)

    def test_profile_includes_collapsible_score_trace(self):
        record = {"rank": 1, "score": 0.105, "team": "<alpha>&:8th", "wl": "1-0 (last 1)",
                  "tier": "gold", "sos": 0.1, "titles": 0, "titlelist": [],
                  "why": ["Current evidence"], "confidence": None,
                  "log": [], "ppg": 1.0, "oppg": 1.0, "diff": 0.0,
                  "strk": "W1", "l10": "1-0", "score_components": components()}
        with patch("build_site.all_pages_map", return_value={}), patch("build_site.location_for", return_value={}):
            html = team_page("14u", "14U", record, "2026-12-07", {}, {})
        self.assertIn("How this composite score was built", html)
        self.assertNotIn("<script>alert", html)
        self.assertNotIn("<alpha>", html)


class CurrentTeamNoteTests(unittest.TestCase):
    def setUp(self):
        self.con = sqlite3.connect(":memory:")
        self.con.executescript(SCHEMA)
        for team, name in (("tm:griffins-12u", "TM Griffins"), ("rivals:12u", "Rivals")):
            self.con.execute("INSERT INTO teams VALUES(?,?,?,?,?)", (team, name, "12u", "normalized", None))
            self.con.execute("INSERT INTO team_names VALUES(?,?,?,?)", (name, "12U Boys", team, "normalized"))
        self.addCleanup(self.con.close)

    def game(self, game_id, day, hs=66, aws=62):
        self.con.execute("INSERT INTO ee_games(tournament_id,game_id,date,division_name,"
                         "home_team,away_team,home_score,away_score,home_won,away_won,status) "
                         "VALUES('event',?,?, '12U Boys','TM Griffins','Rivals',?,?,1,0,'Final')",
                         (game_id, day, str(hs), str(aws)))

    def test_current_note_uses_only_games_available_at_as_of(self):
        self.game(1, "12/05/2026")
        self.game(2, "12/10/2026", 70, 62)
        note = current_note("12u", self.con.cursor(), as_of="2026-12-07")
        self.assertIn("1-0 usable recorded results", note)
        self.assertIn("+4.0", note)
        self.assertIn("latest 2026-12-05", note)
        later = current_note("12u", self.con.cursor(), as_of="2026-12-12")
        self.assertIn("2-0 usable recorded results", later)
        self.assertIn("+6.0", later)

    def test_other_cohort_does_not_borrow_program_history(self):
        note = current_note("13u", self.con.cursor(), as_of="2026-12-07")
        self.assertIn("never borrowed across squads", note)


if __name__ == "__main__":
    unittest.main()
