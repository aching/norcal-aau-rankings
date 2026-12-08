import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from ranking_release import (MODEL_FILES, build_release_site, capture,
                             read_export)


class RankingReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "scripts").mkdir()
        (self.root / "data").mkdir()
        (self.root / "config").mkdir()
        for file in MODEL_FILES:
            (self.root / "scripts" / file).write_text("deterministic model fixture")
        (self.root / "data/123.json").write_text('{"tournament_id":123,"games":[]}')
        self.cache = self.root / "cache"
        self.cache.mkdir()
        self.write_rows([
            self.row("alpha", 1, "g1", True, 0.20),
            self.row("beta", 2, "g2", False, 0.10),
        ])

    def row(self, team, rank, game_id, won, score):
        game = {"source": "ee", "event_id": "123", "game_id": game_id,
                "opponent_id": "other:11u", "won": won, "date": "2026-12-01",
                "points": score}
        return {"rank": rank, "team": team,
                "score_components": {"as_of": "2026-12-07", "published_rank": rank,
                                     "published_score": score,
                                     "score_after_all_adjustments": score,
                                     "window_record": {"games": 1, "wins": int(won)},
                                     "per_game": [game]}}

    def write_rows(self, rows):
        (self.cache / "games_11u.jsonl").write_text(
            "\n".join(json.dumps(row) for row in rows))

    def capture(self):
        return capture(None, {"11u": "11u,5th"}, self.cache, self.root,
                       snapshots=self.root / "snapshots", releases=self.root / "releases")

    def test_initial_snapshot_is_reproducibly_attributed(self):
        report = self.capture()
        self.assertEqual(["initial_snapshot"], report["changes_from_previous"])
        self.assertEqual(0, report["summary"]["review_warnings"])
        loaded = json.loads((self.root / "snapshots/latest.json").read_text())
        self.assertTrue(Path(loaded).is_dir())

    def test_next_release_flags_large_unexplained_movement(self):
        self.test_initial_snapshot_is_reproducibly_attributed()
        # Same training games, but Alpha falls seven places: flag review,
        # without claiming a particular result caused the move.
        self.write_rows([
            self.row("alpha", 8, "g1", True, 0.05),
            self.row("beta", 1, "g2", False, 0.21),
        ])
        report = self.capture()
        self.assertIn("no_input_or_model_change_detected", report["changes_from_previous"])
        self.assertEqual(1, report["summary"]["review_warnings"])
        warning = report["cohorts"]["11u"]["warnings"][0]
        self.assertEqual(("alpha", -7), (warning["team_id"], warning["rank_delta"]))
        self.assertIn("inspect opponent", warning["review"])
        site = build_release_site(self.root / "releases/latest.json", self.root / "site/release.html")
        self.assertIn("Alpha", site.read_text().replace("alpha", "Alpha"))

    def test_mixed_as_of_or_old_cache_fails_instead_of_faking_snapshot(self):
        rows = [self.row("alpha", 1, "g1", True, 0.2),
                self.row("beta", 2, "g2", False, 0.1)]
        rows[1]["score_components"]["as_of"] = "2026-12-08"
        self.write_rows(rows)
        self.assertRaises(ValueError, capture, None, {"11u": "11u,5th"}, self.cache,
                          self.root, snapshots=self.root / "snapshots",
                          releases=self.root / "releases")
        (self.cache / "games_11u.jsonl").write_text('{"rank":1,"team":"alpha","games":[]}')
        self.assertRaises(ValueError, read_export,
                          self.cache / "games_11u.jsonl", "11u")

    def test_human_name_is_escaped_in_release_page(self):
        self.test_initial_snapshot_is_reproducibly_attributed()
        self.write_rows([self.row("<new-team>", 1, "g1", True, 0.2)])
        report = self.capture()
        page = build_release_site(self.root / "releases/latest.json", self.root / "site/release.html")
        html = page.read_text()
        self.assertIn("&lt;new-team&gt;", html)
        self.assertNotIn("<new-team>", html)


if __name__ == "__main__":
    unittest.main()
