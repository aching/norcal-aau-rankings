import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from team_identity import resolve


class PaytonsPlaceCircuitIdentityTests(unittest.TestCase):
    def test_circuit_alias_merges_current_fourteen_u_squad(self):
        for division in (
                "14U/8th Grade STRIPES BOOST",
                "14U/8th Grade Select Boost",
                "14u Boys Gold",
                "8th Grade Boys Gold"):
            with self.subTest(division=division):
                self.assertEqual(
                    resolve("Payton's Place 2031 (CA)", division),
                    ("payton's place:14u", "override"))

    def test_exact_alias_does_not_absorb_other_squads_or_cohorts(self):
        for name, division in (
                ("Payton's Place Elite 2031 (CA)", "14U/8th Grade"),
                ("Payton's Place 2032 (CA)", "14U/8th Grade"),
                ("Payton's Place 2031 (CA)", "13U/7th Grade"),
                ("Payton's Place 2031 (CA)", "6th Grade Boys")):
            with self.subTest(name=name, division=division):
                self.assertNotEqual(resolve(name, division)[0],
                                    "payton's place:14u")

    def test_girls_division_does_not_use_boys_alias(self):
        team_id, _confidence = resolve(
            "Payton's Place 2031 (CA)", "14U/8th Grade Girls")
        self.assertTrue(team_id.endswith(" girls"))
        self.assertNotEqual(team_id, "payton's place:14u")


if __name__ == "__main__":
    unittest.main()
