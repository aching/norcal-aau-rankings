import sqlite3
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from build_db import SCHEMA, build_teams
from team_classification import classify


class TeamClassificationTests(unittest.TestCase):
    def assert_components(self, name, division="", **expected):
        actual = classify(name, division)
        for field, value in expected.items():
            with self.subTest(name=name, division=division, field=field):
                self.assertEqual(actual[field], value, actual)

    def test_club_team_subteam_age_and_grade(self):
        self.assert_components(
            "TM Falcons Black 14U", club="TM", team_name="Falcons",
            subteam="Black", coach=None, age="14u", grade=None,
            unclassified=None)
        self.assert_components(
            "TM Griffins Red", "11U/5TH GRADE - BOYS", club="TM",
            team_name="Griffins", subteam="Red", age="11u", grade="5th",
            unclassified=None)
        self.assert_components(
            "BMG Soldier Select 6th/12U", club="BMG", team_name="Soldiers",
            subteam="Select", age="12u", grade="6th", unclassified=None)
        self.assert_components(
            "BMG 14U National", club="BMG", team_name=None,
            subteam="National", age="14u", unclassified=None)

    def test_no_team_name_is_not_invented(self):
        self.assert_components(
            "Oakland Soldiers 14U", club="Oakland Soldiers", team_name=None,
            subteam=None, coach=None, age="14u", unclassified=None)
        self.assert_components(
            "Oakland Soldiers", "8th Grade (14U) Boys Division",
            club="Oakland Soldiers", team_name=None, age="14u", grade="8th")

    def test_coach_labels_and_known_unmarked_coaches(self):
        self.assert_components(
            "norcal elite allocco:14u", club="NorCal Elite", team_name=None,
            subteam=None, coach="Allocco", age="14u", unclassified=None)
        self.assert_components(
            "NorCal Elite 14u (Allocco) 8th/14U", club="NorCal Elite",
            coach="Allocco", age="14u", grade="8th", unclassified=None)
        self.assert_components(
            "TM Dashawn", "8th Grade (14U) Boys", club="TM",
            team_name=None, coach="Dashawn", age="14u", grade="8th",
            unclassified=None)
        self.assert_components(
            "Team UNEQLD (Marques) 8th/14U", club="Team Unequal",
            coach="Marques", age="14u", grade="8th", unclassified=None)
        self.assert_components(
            "Vision (Edwards) Black 14U", club="Vision", coach="Edwards",
            subteam="Black", age="14u", unclassified=None)

    def test_unknown_suffix_is_not_guessed_to_be_a_coach(self):
        self.assert_components(
            "1891 Basketball - Jones", club="1891 Basketball", team_name=None,
            coach=None, subteam=None, unclassified="Jones")

    def test_circuit_is_separate_from_subteam(self):
        self.assert_components(
            "Bay City 8th Jr 3SSB", club="Bay City", circuit="Jr 3SSB",
            subteam=None, team_name=None, grade="8th", unclassified=None)
        self.assert_components(
            "Bay City 8th 3SSB", club="Bay City", circuit="3SSB",
            subteam=None, grade="8th", unclassified=None)
        self.assert_components(
            "All In Elite UAA 14U", club="All In Elite", circuit="UAA",
            subteam=None, age="14u", unclassified=None)
        self.assert_components(
            "Peninsula Gold 7th UA Future", club="Peninsula Gold",
            circuit="UA Future", grade="7th", unclassified=None)
        self.assert_components(
            "NBBA 8th UA (K. Winter) 8th/14U", club="NBBA", circuit="UA",
            subteam=None, coach="K. Winter", age="14u", grade="8th",
            unclassified=None)

    def test_division_alone_does_not_establish_circuit_membership(self):
        self.assert_components(
            "Example Club", "Jr. 3SSB 14U Boys", club="Example Club",
            circuit=None, age="14u")

    def test_regions_are_not_coaches_and_suffix_splitting_is_conservative(self):
        self.assert_components(
            "03 Elite - Black (AZ)", club="03 Elite", subteam="Black",
            coach=None, unclassified=None)
        self.assert_components("03 Elite", club="03 Elite", subteam=None)
        self.assert_components(
            "#13 SV Soldiers 13u Premier", club="SV Soldiers",
            subteam="Premier", age="13u", unclassified=None)

    def test_region_and_school_annotations_are_not_coaches(self):
        for name in ("2026 FL Triple Threat Matkin (CO)", "502 Elite (KY)",
                     "ELEVATE (JV GIRLS)", "AS ONE FAMILY (MS GIRLS)"):
            with self.subTest(name=name):
                self.assertIsNone(classify(name)["coach"])

    def test_combined_age_and_grade_designations_are_preserved(self):
        self.assert_components(
            "209 Heat 11U/12U", club="209 Heat", age="11u/12u",
            unclassified=None)
        self.assert_components(
            "Bay City 3rd/4th", club="Bay City", grade="3rd/4th",
            unclassified=None)

    def test_spaced_circuit_alias_and_parenthetical_circuit(self):
        self.assert_components(
            "4S ELITE 3 Stripes Gold 15u", club="4S ELITE",
            circuit="3SSB Gold", age="15u", unclassified=None)
        self.assert_components(
            "All In Elite (UAA) 14U", club="All In Elite", coach=None,
            circuit="UAA", age="14u", unclassified=None)

    def test_alphanumeric_rank_is_removed_as_one_token(self):
        self.assert_components(
            "#2B NP Force 4th/5th", club="NP Force", grade="4th/5th",
            unclassified=None)

    def test_team_level_takes_precedence_over_play_up_division(self):
        self.assert_components(
            "Bay City 8th Jr 3SSB", "15U", circuit="Jr 3SSB",
            age=None, grade="8th")
        self.assert_components(
            "209 Heat 11U/12U", "6th Grade", age="11u/12u", grade=None)

    def test_event_level_and_location_annotations_are_not_coaches(self):
        for name in ("L1 (Championship)", "L1 (Consolations)",
                     "Lincoln (Stockton)", "Fremont High (Oakland)",
                     "Just Breathe Elite (Marin)", "DRIVE Basketball (CAN)",
                     "BNE Royals (AUS)", "All Starz 2030 (DFW)",
                     "Dreamers Elite Mexico (MEX)",
                     "EAST BAY TIGERS (VAR GIRLS)"):
            with self.subTest(name=name):
                self.assertIsNone(classify(name)["coach"])
        # Brown is a real coach in this source label, not a blanket color rule.
        self.assert_components(
            "ALAMEDA VIPERS (Brown) - 14U GIRLS", club="ALAMEDA VIPERS",
            coach="Brown", subteam=None, age="14u")

    def test_new_color_subteams_are_not_coaches(self):
        self.assert_components(
            "W5 (Platinum )", club="W5", subteam="Platinum", coach=None,
            unclassified=None)
        self.assert_components(
            "GBA Select (yellow)", club="GBA Select", subteam="Yellow",
            coach=None, unclassified=None)
        self.assert_components(
            "BMG Navy 8th/14U", club="BMG", subteam="Navy",
            age="14u", grade="8th", unclassified=None)

    def test_additional_circuit_statuses_and_aliases(self):
        self.assert_components(
            "Peninsula Gold 16U UA Rise", club="Peninsula Gold",
            circuit="UA Rise", subteam=None, age="16u", unclassified=None)
        self.assert_components(
            "Idaho Premier UA Rise", club="Idaho Premier", circuit="UA Rise",
            unclassified=None)
        self.assert_components(
            "Bay City Warriors 15U 3SGB", club="Bay City",
            team_name="Warriors", circuit="3SSB", age="15u",
            unclassified=None)
        self.assert_components(
            "Bay City 16u 3GSB", club="Bay City", circuit="3SSB",
            age="16u", unclassified=None)
        self.assert_components(
            "Always Family Adidas Gold 16U", club="Always Family",
            circuit="Adidas Gold", subteam=None, age="16u",
            unclassified=None)

    def test_compact_age_syntax_is_extracted_without_club_residue(self):
        self.assert_components(
            "DRIVE adidas U15 Black", club="DRIVE adidas", age="15u",
            subteam="Black", unclassified=None)
        self.assert_components(
            "DRIVE Selects U12 (B.C.)", club="DRIVE Selects", age="12u",
            coach=None, unclassified=None)
        self.assert_components(
            "Team Infinity 12U13U", club="Team Infinity", age="12u/13u",
            unclassified=None)
        self.assert_components(
            "TriVision Elite U16/17B", club="TriVision Elite",
            age="16u/17u", unclassified=None)

    def test_corroborated_team_and_coach_vocabulary(self):
        self.assert_components(
            "Bay City Warriors 15u Blue", club="Bay City",
            team_name="Warriors", subteam="Blue", age="15u",
            unclassified=None)
        self.assert_components(
            "Bay City City Warriors Gold", club="Bay City",
            team_name="Warriors", subteam="Gold", unclassified=None)
        for name in ("Lakeshow - Johnson 14U", "Lakeshow 11U Johnson",
                     "Lakeshow (Johnson) 11U"):
            with self.subTest(name=name):
                self.assertEqual(classify(name)["coach"], "Johnson")

    def test_empty_name_is_safe(self):
        result = classify("")
        self.assertEqual(result["raw_name"], "")
        self.assertIsNone(result["club"])


class TeamClassificationDatabaseTests(unittest.TestCase):
    def test_build_teams_persists_parts_without_changing_identity_table(self):
        con = sqlite3.connect(":memory:")
        self.addCleanup(con.close)
        con.executescript(SCHEMA)
        pairs = [
            ("TM Falcons Black 14U", "NorCal Elite Allocco:14U",
             "Boys - 14U/8th Grade - 2030"),
            ("Bay City 8th Jr 3SSB", "Oakland Soldiers 14U", "8th Grade"),
        ]
        for event_id, (home, away, division) in enumerate(pairs, 1):
            con.execute("""
                INSERT INTO bt_games(event_id, match_id, home_team, away_team,
                                     division_name)
                VALUES (?,?,?,?,?)""", (event_id, event_id, home, away, division))

        self.assertEqual(build_teams(con.cursor()), 4)
        self.assertEqual(con.execute(
            "SELECT count(*) FROM team_names").fetchone()[0], 4)
        self.assertEqual(con.execute(
            "SELECT count(*) FROM team_name_parts").fetchone()[0], 4)
        self.assertEqual(con.execute("""
            SELECT club, coach, age, grade FROM team_name_parts
            WHERE raw_name='NorCal Elite Allocco:14U'""").fetchone(),
            ("NorCal Elite", "Allocco", "14u", None))
        self.assertEqual(con.execute("""
            SELECT club, circuit, subteam, grade FROM team_name_parts
            WHERE raw_name='Bay City 8th Jr 3SSB'""").fetchone(),
            ("Bay City", "Jr 3SSB", None, "8th"))
        self.assertEqual(con.execute("""
            SELECT team_id FROM team_names
            WHERE raw_name='TM Falcons Black 14U'""").fetchone()[0],
            "tm:falcons-14u")


if __name__ == "__main__":
    unittest.main()
