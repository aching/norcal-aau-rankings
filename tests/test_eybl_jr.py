import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_eybl_jr


SAMPLE_BOARD = """| # | team_id | score | W-L (last N) | tier | sos | vs ranked | avg margin | latest | why |
|---|---|---|---|---|---|---|---|---|---|
| 1 | oakland soldiers camo:14u 🏆 | 0.440 | 8-2 (last 10) | national | 0.100 | beat rival // lost to other | +12.0 | 2026-05-17 | Form 8-2 overall // Title run |
| 2 | program <two>:14u | 0.120 | 1-0 (last 1) | national | 0.000 | - | +4.0 | 2026-04-19 | Form 1-0 overall; 11% sample kept // Alias A | B |

# inactive (>0d since last game, unranked):
"""


class EyblJuniorRankingTests(unittest.TestCase):
    def test_command_includes_all_circuit_participants_and_only_circuit_games(self):
        command = build_eybl_jr.ranking_command("14u", "/tmp/example.db")
        self.assertEqual(command[command.index("--event-ids") + 1],
                         "257749,257751,261349,279569")
        command_11u = build_eybl_jr.ranking_command("11u", "/tmp/example.db")
        self.assertEqual(command_11u[command_11u.index("--level") + 1], "11u,5th")
        self.assertEqual(command[command.index("--last") + 1], "0")
        self.assertEqual(command[command.index("--window-days") + 1], "0")
        self.assertEqual(command[command.index("--active-days") + 1], "0")
        self.assertEqual(command[command.index("--min-games") + 1], "1")
        self.assertEqual(command[command.index("--jr-eybl-weight") + 1], "1")
        self.assertEqual(command[command.index("--jr-eybl-invite-weight") + 1], "1")
        for flag in ("--include-bare", "--no-norcal-gate", "--no-decay",
                     "--no-circuit-floor"):
            self.assertIn(flag, command)

    def test_parse_rankings_keeps_thin_samples_and_titles(self):
        rows = build_eybl_jr.parse_rankings(SAMPLE_BOARD, "14u")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["team_id"], "oakland soldiers camo:14u")
        self.assertTrue(rows[0]["title_holder"])
        self.assertEqual(rows[1]["record"], "1-0 (last 1)")
        self.assertEqual(rows[1]["rank"], 2)

    def test_age_group_selection_uses_grade_in_every_division_style(self):
        games = [
            {"division": "8th Grade Boys (2030)"},
            {"division": "Jr. Open 8th Grade"},
            {"division": "7th Grade Boys (2031)"},
        ]
        self.assertEqual(len(build_eybl_jr.cohort_games(games, "8th")), 2)
        self.assertEqual(len(build_eybl_jr.cohort_games(games, "7th")), 1)

    def test_export_labels_west_coverage_and_escapes_team_labels(self):
        rankings = {cohort: [] for cohort in build_eybl_jr.COHORTS}
        for cohort in rankings:
            rows = build_eybl_jr.parse_rankings(SAMPLE_BOARD, cohort)
            rankings[cohort] = rows
        games = [{
            "event_id": "261349", "event": "2026 Jr. EYBL - West",
            "url": "https://example.com/schedule", "status": "Final",
            "date": "2026-05-17", "series": "Junior EYBL",
            "division": "8th Grade Boys (2030)",
        }]
        displays = {
            "program <two>:14u": {"label": "Program <Two>"},
            "oakland soldiers camo:14u": {"label": "Oakland Soldiers Camo"},
        }
        with tempfile.TemporaryDirectory() as tmp:
            build_eybl_jr.export_site(rankings, games, tmp, displays=displays)
            index = (Path(tmp) / "index.html").read_text()
            board = (Path(tmp) / "14u.html").read_text()
            payload = json.loads((Path(tmp) / "rankings.json").read_text())
            self.assertTrue((Path(tmp) / "rankings.csv").exists())
            self.assertNotIn(b"\r\n", (Path(tmp) / "rankings.csv").read_bytes())
        self.assertIn("2026 Jr. EYBL West Rankings", index)
        self.assertIn("not nationwide rankings", index)
        self.assertIn("Program &lt;Two&gt;", board)
        self.assertNotIn("Program <Two>", board)
        self.assertEqual(payload["coverage"], "2026 Jr. EYBL West")
        self.assertEqual(sum(len(rows) for rows in payload["rankings"].values()),
                         2 * len(build_eybl_jr.COHORTS))


if __name__ == "__main__":
    unittest.main()
