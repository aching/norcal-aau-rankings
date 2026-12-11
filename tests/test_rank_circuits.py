import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from build_reports import refresh_rankings
from rank_teams import (
    CIRCUIT_EVENTS, DEFAULT_WINDOW_DAYS, JR_EYBL_EVENTS, apply_circuit_tier,
    filter_event_games, filter_title_events, jr_eybl_season_eligible, jr_eybl_track,
    participation_floor_score, scope_games, tier_of,
)


class CircuitTierTests(unittest.TestCase):
    def test_default_form_window_is_one_year(self):
        self.assertEqual(DEFAULT_WINDOW_DAYS, 365)

    def game(self, event_id, division="8th Grade Boys (2030)"):
        return ("2026-05-17", True, tier_of("open")[1], "open", event_id,
                division, "Oakland Soldiers Camo", "Rose City Rebels",
                57, 30, "Pool B", {"dt": 4903888, "gid": 38139016})

    def test_verified_circuit_game_becomes_national_without_mutation(self):
        original = self.game("261349")
        changed = apply_circuit_tier([original], {"261349"})[0]
        self.assertEqual(changed[2], tier_of("national")[1])
        self.assertEqual(changed[3], "national")
        self.assertEqual(changed[2] / original[2], 2.0)
        self.assertEqual(changed[4:], original[4:])
        self.assertEqual(original[2:4], (tier_of("open")[1], "open"))

    def test_non_circuit_and_house_events_keep_their_existing_tier(self):
        for event_id in ("264028", "275133", "999999"):
            original = self.game(event_id)
            changed = apply_circuit_tier([original], {"261349"})
            self.assertEqual(changed, [original])

    def test_production_allowlist_excludes_unvetted_travel_events(self):
        for event_id in ("256656", "271003", "271015", "275133", "264028"):
            with self.subTest(event_id=event_id):
                original = self.game(event_id)
                self.assertNotIn(event_id, CIRCUIT_EVENTS)
                self.assertEqual(
                    apply_circuit_tier(
                        [original], CIRCUIT_EVENTS, JR_EYBL_EVENTS),
                    [original])
                self.assertEqual(participation_floor_score(
                    [original], CIRCUIT_EVENTS, JR_EYBL_EVENTS, .04, .08), 0)

    def test_production_allowlist_keeps_vetted_circuit_benefits(self):
        self.assertTrue(CIRCUIT_EVENTS)
        for event_id in sorted(CIRCUIT_EVENTS):
            with self.subTest(event_id=event_id):
                original = self.game(event_id)
                weighted = apply_circuit_tier(
                    [original], CIRCUIT_EVENTS, JR_EYBL_EVENTS)
                self.assertEqual(weighted[0][3], "national")
                self.assertGreater(participation_floor_score(
                    [original], CIRCUIT_EVENTS, JR_EYBL_EVENTS, .04, .08), 0)

    def test_string_id_boundary_does_not_drop_numeric_event_ids(self):
        changed = apply_circuit_tier([self.game(261349)], {"261349"})[0]
        self.assertEqual(changed[3], "national")
        self.assertEqual(changed[4], 261349)

    def test_bt_event_with_same_numeric_id_does_not_inherit_ee_tier(self):
        original = list(self.game("261349"))
        original[11] = {"source": "bt", "divid": 1, "mid": 2}
        original = tuple(original)
        self.assertEqual(apply_circuit_tier([original], {"261349"}), [original])

    def test_event_filter_is_source_safe_and_normalized(self):
        selected = self.game(261349)
        other = self.game("999999")
        bt_collision = list(self.game("261349"))
        bt_collision[11] = {"source": "bt", "divid": 1, "mid": 2}
        games = [selected, other, tuple(bt_collision)]
        self.assertEqual(filter_event_games(games, {"261349"}), [selected])
        self.assertEqual(filter_event_games(games, set()), games)

    def test_scope_zero_limit_keeps_all_selected_window_games(self):
        selected = self.game(261349)
        other = self.game("999999")
        old = self.game("261349")
        old = ("2026-04-01",) + old[1:]
        games = [selected, other, old]
        self.assertEqual(scope_games(games, {"261349"}, 0, "2026-05-01"),
                         [selected])
        self.assertEqual(scope_games(games, {"261349"}, 1), [selected])
        self.assertEqual(scope_games(games, set(), 0), games)

    def test_title_filter_normalizes_ids_and_drops_out_of_scope_titles(self):
        selected = {"tid": 261349, "div": "8th", "role": "champ"}
        other = {"tid": "999999", "div": "15U", "role": "runner-up"}
        titles = {"camo": [selected, other], "other": [other]}
        self.assertEqual(filter_title_events(titles, {"261349"}),
                         {"camo": [selected]})
        self.assertIs(filter_title_events(titles, set()), titles)

    def test_jr_eybl_track_uses_open_events_and_winter_division_labels(self):
        cases = (
            ("261349", "8th Grade Boys (2030)", "invite"),
            ("279569", "Jr. EYBL 8th Grade Boys (2031)", "invite"),
            ("279569", "Jr. EYBL Open 8th Grade Boys (2031)", "open"),
            ("257749", "Jr. Open 8th Grade", "open"),
            ("257751", "8th Grade Boys (2030)", "open"),
            ("999999", "Jr. EYBL 8th Grade Boys (2031)", None),
        )
        for event_id, division, expected in cases:
            with self.subTest(event_id=event_id, division=division):
                self.assertEqual(jr_eybl_track(self.game(event_id, division)),
                                 expected)

    def test_jr_eybl_invite_results_outweigh_open_results(self):
        invite = self.game("279569", "Jr. EYBL 8th Grade Boys (2031)")
        open_game = self.game("279569", "Jr. EYBL Open 8th Grade Boys (2031)")
        weighted = apply_circuit_tier(
            [invite, open_game], {"279569"}, {"279569"}, 1.25, 1.75)
        self.assertEqual(weighted[0][2:4], (1.75, "national"))
        self.assertEqual(weighted[1][2:4], (1.25, "national"))

    def test_jr_eybl_result_premium_is_verified_and_event_specific(self):
        junior = self.game("261349")
        other_circuit = self.game("273271")
        bt_collision = list(self.game("261349"))
        bt_collision[11] = {"source": "bt", "divid": 1, "mid": 2}
        bt_collision = tuple(bt_collision)
        weighted = apply_circuit_tier(
            [junior, other_circuit, bt_collision],
            {"261349", "273271"}, {"261349"}, 1.25)
        self.assertEqual(weighted[0][2:4], (1.25, "national"))
        self.assertEqual(weighted[1][2:4], (1.0, "national"))
        self.assertEqual(weighted[2], bt_collision)

    def test_jr_participation_floor_never_lowers_legacy_circuit_floor(self):
        junior = self.game("261349")
        other = self.game("273271")
        local = self.game("999999")
        bt_collision = list(self.game("261349"))
        bt_collision[11] = {"source": "bt", "divid": 1, "mid": 2}
        self.assertEqual(participation_floor_score(
            [junior], {"261349", "273271"}, {"261349"}, .08, .04), .08)
        self.assertEqual(participation_floor_score(
            [junior], {"261349"}, {"261349"}, .04, .08), .06)
        self.assertEqual(participation_floor_score(
            [junior], {"261349"}, {"261349"}, .04, .08, "gold"), .08)
        self.assertEqual(participation_floor_score(
            [junior], {"261349"}, {"261349"}, .04, .08, "silver"), .04)
        self.assertEqual(participation_floor_score(
            [other], {"273271"}, {"261349"}, .04, .08), .04)
        self.assertEqual(participation_floor_score(
            [local], {"273271"}, {"261349"}, .04, .08), 0)
        self.assertEqual(participation_floor_score(
            [tuple(bt_collision)], {"261349"}, {"261349"}, .04, .08), 0)

    def test_invite_floor_is_above_open_without_lowering_open_floor(self):
        invite = self.game("279569", "Jr. EYBL 8th Grade Boys (2031)")
        open_game = self.game("279569", "Jr. EYBL Open 8th Grade Boys (2031)")

        def floor(games):
            return participation_floor_score(
                games, {"279569"}, {"279569"}, .04, .08,
                "gold-midpoint", "upper-gold-midpoint")

        self.assertEqual(floor([open_game]), .06)
        self.assertEqual(floor([invite]), .07)
        self.assertEqual(floor([open_game, invite]), .07)
        self.assertGreater(floor([invite]), floor([open_game]))
        self.assertEqual(participation_floor_score(
            [invite], {"279569"}, {"279569"}, .04, .08,
            "gold-midpoint", "silver"), .04)

    def test_jr_season_entry_requires_circuit_and_local_evidence(self):
        junior = self.game("261349")
        local = self.game("280000")
        bt_collision = list(self.game("261349"))
        bt_collision[11] = {"source": "bt", "divid": 1, "mid": 2}
        self.assertTrue(jr_eybl_season_eligible(
            [junior, local], {"261349"}, {"275133"}))
        self.assertFalse(jr_eybl_season_eligible(
            [junior], {"261349"}, {"275133"}))
        self.assertFalse(jr_eybl_season_eligible(
            [junior, self.game("250214")], {"261349"},
            {"261349", "250214", "275133"}))
        self.assertTrue(jr_eybl_season_eligible(
            [junior], {"261349"}, {"275133"}, require_local=False))
        self.assertFalse(jr_eybl_season_eligible(
            [local], {"261349"}, {"275133"}))
        self.assertFalse(jr_eybl_season_eligible(
            [tuple(bt_collision), local], {"261349"}, {"275133"}))

    def test_report_refresh_synchronizes_json_and_markdown(self):
        calls = []

        def fake_run(command, check, stdout):
            calls.append(command)
            return mock.Mock(stdout=(b'{"rank":11,"team":"camo","games":[]}\n'
                                     if "--dump-games" in command else b"# ranking\n"))

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch("build_reports.subprocess.run", side_effect=fake_run):
                refresh_rankings({"14u": ("14U/8th", "14u,8th")}, tmp)
            self.assertEqual((Path(tmp) / "games_14u.jsonl").read_text(),
                             '{"rank":11,"team":"camo","games":[]}\n')
            self.assertEqual((Path(tmp) / "rankings" / "14u.md").read_text(),
                             "# ranking\n")
        self.assertEqual(len(calls), 2)
        for command in calls:
            self.assertEqual(command[command.index("--level") + 1], "14u,8th")
            self.assertEqual(command[command.index("--last") + 1], "15")
            self.assertIn("--boys-only", command)
        self.assertIn("--dump-games", calls[0])
        self.assertNotIn("--dump-games", calls[1])


if __name__ == "__main__":
    unittest.main()
