import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from storage import atomic_write_json
from build_quality_site import build_quality_pages


class QualitySiteTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.report = {
            "summary": {
                "excluded_games": 1, "deduplicated_game_records": 0,
                "empty_events": {"upcoming_at_scrape": 1},
                "identity_candidates": {"bare_program": 1},
                "quality_findings": {"no_decisive_winner": 1},
            },
            "policy": {"raw_data_modified": False, "automatic_identity_merges": False},
            "quality_findings": [{"source": "ee", "event_id": "1", "game_id": "2",
                                  "category": "no_decisive_winner", "rank_exclude": True,
                                  "reason": "flags cannot identify a winner", "evidence": {}}],
            "coverage": [{"source": "bt", "event_id": "1", "title": "Future event",
                          "start_date": "2027-01-01", "games": 0, "divisions": 4,
                          "category": "upcoming_at_scrape", "next_action": "recheck"}],
            "identity_candidates": [{"candidate_id": "identity:1", "kind": "bare_program",
                                     "raw_name": "<script>alert('x')</script>",
                                     "division_hint": "11U Boys", "team_id": "prog:alpha",
                                     "evidence": {"reason": "no explicit cohort",
                                                   "raw": "<img src=x onerror=alert(1)>"}}],
            "scrape_queue": [{"priority": 1, "event_id": "1", "name": "Past event",
                               "start": "2026-10-01", "attempts": 0,
                               "command": "python3 scripts/scrape_tournament.py 1 slug data"}],
            "match_links": [], "match_review": [],
        }
        atomic_write_json(self.root / "latest.json", self.report)

    def test_outputs_include_workflow_and_escape_untrusted_source_text(self):
        paths = build_quality_pages(self.root / "latest.json", self.root / "site",
                                    config_path=self.root / "config.json")
        self.assertEqual({"data-quality.html", "identity-review.html"},
                         {path.name for path in paths})
        overview = (self.root / "site/data-quality.html").read_text()
        identity = (self.root / "site/identity-review.html").read_text()
        self.assertIn("python3 scripts/scrape_tournament.py 1 slug data", overview)
        self.assertIn("flags cannot identify a winner", overview)
        self.assertIn("review_identity.py approve ID", identity)
        for html in (overview, identity):
            self.assertNotIn("<script>alert", html)
            self.assertNotIn("<img src=x", html)
        self.assertIn("&lt;script&gt;", identity)

    def test_optional_evidence_report_is_rendered(self):
        evidence = {"events": [{"event_id": "ee:1", "name": "Event",
                                "status": "heuristic", "include": True,
                                "basis": "existing title", "evidence_url": None}],
                    "titles": [{"event_id": "1", "division": "11U Boys",
                                "team_id": "a:11u", "role": "champ",
                                "final_game_id": "22", "status": "inferred",
                                "used_in_ranking": True, "evidence_url": None,
                                "basis": "last championship game"}]}
        atomic_write_json(self.root / "evidence.json", evidence)
        paths = build_quality_pages(self.root / "latest.json", self.root / "site",
                                    evidence_path=self.root / "evidence.json",
                                    config_path=self.root / "config.json")
        self.assertEqual(3, len(paths))
        html = (self.root / "site/ranking-evidence.html").read_text()
        self.assertIn("Championship", html)
        self.assertIn("inferred", html)
        self.assertIn("final game", html.lower())


if __name__ == "__main__":
    unittest.main()
