import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import export_circuits_2026 as exporter


class WinterLeagueExportTests(unittest.TestCase):
    def test_adapter_normalizes_ids_genders_schedules_and_hidden_scores(self):
        payload = {
            "metadata": {
                "title": "Jr. EYBL Winter League - West - Schedule - Dec 5 - Feb 21, 2027"
            },
            "games": [
                {
                    "Id": 43400183, "Status": "Final", "DateFormatted": "12/5/2026",
                    "TimeFormatted": "9:00 AM PST", "GameTypeName": "Pool A",
                    "HomeTeamName": "Oakland Soldiers Navy", "AwayTeamName": "UPLAY West",
                    "HomeTeamScoreDisplay": "62", "AwayTeamScoreDisplay": "20",
                    "HomeTeamIsWinner": True, "AwayTeamIsWinner": False,
                    "HomeDivisionTeamId": 5622844, "AwayDivisionTeamId": 5622846,
                    "_division_name": "Jr. EYBL 8th Grade Boys (2031)",
                    "VenueName": "Seal Beach", "CourtName": "Court 1", "HideScores": False,
                },
                {
                    "Id": 43830641, "Status": None, "DateFormatted": "1/16/2027",
                    "HomeTeamName": "Girls Team", "AwayTeamName": "Other Team",
                    "HomeTeamIsWinner": False, "AwayTeamIsWinner": False,
                    "_division_name": "Jr. EYBL 8th Grade Girls (2031)",
                },
                {
                    "Id": 3, "Status": "Final", "DateFormatted": "12/5/2026",
                    "HomeTeamName": "Secret", "AwayTeamName": "Hidden",
                    "_division_name": "Jr. EYBL 8th Grade Boys (2031)",
                    "HideScores": True,
                },
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "winter.json"
            path.write_text(json.dumps(payload))
            rows = exporter.load_winter_league(path)
        self.assertEqual(len(rows), 2)
        self.assertEqual(set(rows[0]), set(exporter.FIELDS))
        self.assertEqual(rows[0]["game_id"], "43400183")
        self.assertEqual(rows[0]["event_id"], "279569")
        self.assertEqual(rows[0]["home_team_id"], "5622844")
        self.assertEqual(rows[0]["date"], "2026-12-05")
        self.assertEqual(rows[0]["gender"], "boys")
        self.assertEqual(rows[0]["home_won"], 1)
        self.assertEqual(rows[1]["status"], "")
        self.assertEqual(rows[1]["date"], "2027-01-16")
        self.assertEqual(rows[1]["gender"], "girls")


if __name__ == "__main__":
    unittest.main()
