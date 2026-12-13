import sqlite3
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from build_db import SCHEMA, build_teams
from build_site import render_identity_section, render_team_heading
from team_classification import classify
from team_display import summarize, team_displays


def classified_row(raw, division="", **changes):
    result = classify(raw, division)
    result.update(changes)
    return result


class TeamDisplayTests(unittest.TestCase):
    def test_canonical_club_then_team_never_duplicates_the_subteam(self):
        display = summarize("bmg prospects:14u", [
            classified_row("BMG 14U Prospects"),
            classified_row("BMG Prospects"),
            classified_row("Silicon Soldiers - Prospects"),
        ])
        self.assertEqual(display["primary"], "BMG Prospects")
        self.assertEqual(display["identity"]["club"], "BMG")
        self.assertEqual(display["identity"]["team_name"], "Prospects")
        self.assertIsNone(display["identity"]["subteam"])
        # The source program spelling remains a disclosed alias, not a
        # conflicting label in the canonical club→team→subteam headline.
        self.assertIn("Silicon Soldiers - Prospects", display["aliases"])
        self.assertEqual(render_team_heading(display), "BMG Prospects")
        identity = render_identity_section(display)
        self.assertIn("<dt>Club</dt><dd>BMG<span", identity)
        self.assertIn("Source club aliases: Silicon Soldiers", identity)
        self.assertNotIn("<dd>BMG / Silicon Soldiers", identity)
        self.assertIn("<dt>Team name</dt><dd>Prospects</dd>", identity)
        self.assertIn("<dt>Subteam</dt><dd>&mdash;</dd>", identity)

    def test_distinct_club_team_and_subteam_remain_in_order(self):
        display = summarize("bmg soldier select:12u", [
            classified_row("BMG Soldier Select 6th/12U"),
        ])
        self.assertEqual(display["primary"], "BMG Soldiers Select")
        self.assertEqual(display["identity"]["club"], "BMG")
        self.assertEqual(display["identity"]["team_name"], "Soldiers")
        self.assertEqual(display["identity"]["subteam"], "Select")
        self.assertEqual(display["identity"]["age"], "12u")
        self.assertEqual(display["identity"]["grade"], "6th")

    def test_coach_aliases_form_one_canonical_label(self):
        display = summarize("norcal elite allocco:14u", [
            classified_row("NorCal Elite 14U (Allocco)"),
            classified_row("NorCal Elite 14u (Allocco) 8th/14U"),
            classified_row("NorCal Elite 14u - Allocco"),
        ])
        self.assertEqual(display["primary"], "NorCal Elite")
        self.assertEqual(display["meta"], ["Coach Allocco"])
        self.assertEqual(display["label"], "NorCal Elite · Coach Allocco")
        self.assertEqual(display["identity"]["age"], "14u")
        self.assertEqual(display["identity"]["grade"], "8th")
        self.assertEqual(len(display["aliases"]), 3)
        self.assertEqual(display["variations"], {})

    def test_curated_club_spelling_normalizes_hyphen_aliases_and_circuit(self):
        display = summarize("all in elite:14u", [
            classified_row("All In Elite 14U"),
            classified_row("All-In Elite UAA"),
        ])
        self.assertEqual(display["label"], "All In Elite · UAA")
        self.assertEqual(display["identity"]["circuit"], "UAA")
        self.assertEqual(display["identity"]["club"], "All In Elite")

    def test_junior_circuit_is_more_specific_than_bare_3ssb(self):
        display = summarize("bay city 8th jr 3ssb:8th", [
            classified_row("Bay City 8th Jr 3SSB"),
            classified_row("Bay City 8th 3SSB"),
        ])
        self.assertEqual(display["label"], "Bay City · Jr 3SSB")
        self.assertIsNone(display["identity"]["age"])
        self.assertEqual(display["identity"]["grade"], "8th")
        self.assertEqual(display["variations"], {})

    def test_ua_future_label_resolves_to_the_under_armour_league_tag(self):
        # UA is the Under Armour league tag; "UA Future" is that league's
        # registration label, so the pair is not a circuit conflict.
        display = summarize("nbba:14u", [
            classified_row("NBBA 8th UA (K. Winter) 8th/14U", "14u Gold"),
            classified_row("NBBA UA Future", "14u Division 1"),
        ])
        self.assertEqual(display["identity"]["circuit"], "UA")
        self.assertEqual(display["variations"], {})
        self.assertIn("UA", display["meta"])

    def test_conflicting_coaches_are_visible_but_not_arbitrarily_selected(self):
        display = summarize("lakeshow merged:14u", [
            classified_row("Lakeshow (Fuca) 14U"),
            classified_row("Lakeshow (Duckett) 14U"),
        ])
        self.assertEqual(display["label"], "Lakeshow")
        self.assertEqual(display["meta"], [])
        self.assertIsNone(display["identity"]["coach"])
        self.assertEqual(display["variations"]["coach"], ["Duckett", "Fuca"])

    def test_same_raw_name_conflicts_across_divisions_are_not_dropped(self):
        display = summarize("conflict jones:14u", [
            classified_row("Conflict (Jones)", "14U", coach="Jones"),
            classified_row("Conflict (Jones)", "15U", coach="Smith"),
        ])
        self.assertEqual(display["variations"]["coach"], ["Jones", "Smith"])
        self.assertEqual(display["aliases"], ["Conflict (Jones)"])

    def test_empty_classification_falls_back_to_stable_team_id(self):
        display = summarize("tm falcons black:14u", [])
        self.assertEqual(display["label"], "tm falcons black")
        self.assertIsNone(display["identity"]["club"])
        self.assertEqual(display["identity"]["age"], "14u")
        self.assertIn('<dt>Club</dt><dd>&mdash;</dd>',
                      render_identity_section(display))
        self.assertEqual(display["meta"], [])

    def test_heading_and_identity_values_are_escaped(self):
        display = summarize("example:14u", [])
        display["primary"] = "Fury <Elite>"
        display["variations"]["coach"] = ["<Ann & Bob>"]
        heading = render_team_heading(display)
        identity = render_identity_section(display)
        self.assertIn("Fury &lt;Elite&gt;", heading)
        self.assertIn("&lt;Ann &amp; Bob&gt;", identity)
        self.assertNotIn("<Ann & Bob>", identity)

    def test_age_formatting_only_uppercases_the_unit(self):
        display = summarize("example:14u", [])
        display["identity"]["age"] = "Two 11u"
        html = render_identity_section(display)
        self.assertIn("Two 11U", html)
        self.assertNotIn("22U", html)


class TeamDisplayDatabaseTests(unittest.TestCase):
    def test_database_alias_groups_share_display_and_raw_search(self):
        con = sqlite3.connect(":memory:")
        self.addCleanup(con.close)
        con.executescript(SCHEMA)
        rows = [
            (1, 1, "NorCal Elite 14U (Allocco)", "Fury", "14U Boys"),
            (1, 2, "NorCal Elite 14u - Allocco", "Fury", "14U Boys"),
        ]
        for event_id, match_id, home, away, division in rows:
            con.execute("""
                INSERT INTO bt_games(event_id, match_id, home_team, away_team,
                                     division_name) VALUES (?,?,?,?,?)""",
                        (event_id, match_id, home, away, division))
        build_teams(con.cursor())
        displays = team_displays(con)
        display = displays["norcal elite allocco:14u"]
        self.assertEqual(display["label"], "NorCal Elite · Coach Allocco")
        self.assertIn("NorCal Elite 14u - Allocco", display["search"])
        self.assertIn("norcal elite allocco:14u", display["search"])


if __name__ == "__main__":
    unittest.main()
