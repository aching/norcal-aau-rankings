import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from rank_teams import norcal_sample_allowed
from team_identity import resolve

NAVY = "oakland soldiers navy:8th"


def game(event_id, source=None):
    metadata = {"source": source} if source else None
    return ("2026-12-05", True, 1.0, "national", str(event_id), "8th",
            "Home", "Away", "53", "32", "Pool", metadata)


class NorCalRegistrationTests(unittest.TestCase):
    def test_registered_navy_identity_is_exact_cohort(self):
        self.assertEqual(
            resolve("Oakland soldiers Navy", "Jr. EYBL 8th Grade Boys (2031)"),
            (NAVY, "normalized"))

    def test_navy_override_requires_verified_jr_eybl_evidence(self):
        winter = game("279569")
        self.assertTrue(norcal_sample_allowed(
            NAVY, [winter], {"279569"}, participant_games=[winter]))
        self.assertFalse(norcal_sample_allowed(
            NAVY, [winter], {"279569"}, participant_games=[]))
        bt_collision = game("279569", "bt")
        self.assertFalse(norcal_sample_allowed(
            NAVY, [bt_collision], {"279569"}, participant_games=[bt_collision]))
        self.assertTrue(norcal_sample_allowed(
            NAVY, [winter], {"279569"},
            participant_games=[winter, game("261349")]))

    def test_other_squads_and_sources_never_inherit_override(self):
        for team_id in ("oakland soldiers navy pat:14u",
                        "oakland soldiers navy:14u",
                        "oakland soldiers camo:14u"):
            with self.subTest(team_id=team_id):
                self.assertFalse(norcal_sample_allowed(
                    team_id, [game("279569")], {"279569"},
                    participant_games=[game("279569")]))

    def test_existing_gate_and_opt_out_are_unchanged(self):
        local = game("280845")
        self.assertTrue(norcal_sample_allowed(
            "other club:14u", [local], {"279569"}))
        self.assertFalse(norcal_sample_allowed(
            "other club:14u", [game("279569")], {"279569"}))
        self.assertTrue(norcal_sample_allowed(
            "other club:14u", [], {"279569"}, no_norcal_gate=True))


if __name__ == "__main__":
    unittest.main()
