import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from team_identity import resolve


class BareBmgNationalIdentityTests(unittest.TestCase):
    def test_winter_bmg_is_fourteen_u_national(self):
        for division in (
                "Jr. EYBL Open 8th Grade Boys (2031)",
                "14U/8th Grade",
                "14u Boys"):
            with self.subTest(division=division):
                self.assertEqual(resolve("BMG", division),
                                 ("bmg national:14u", "override"))

    def test_exact_alias_does_not_absorb_other_squads_or_cohorts(self):
        for name, division in (
                ("BMG Prospects", "14U/8th Grade"),
                ("BMG Premier", "14U/8th Grade"),
                ("BMG 14u Prospects", "14U/8th Grade"),
                ("BMG", "Jr. EYBL 7th Grade Boys (2032)"),
                ("BMG", "6th Grade Girls"),
                ("BMG", "10U Boys")):
            with self.subTest(name=name, division=division):
                self.assertNotEqual(resolve(name, division)[0], "bmg national:14u")

    def test_girls_division_does_not_use_boys_alias(self):
        team_id, _confidence = resolve("BMG", "Jr. EYBL 8th Grade Girls (2031)")
        self.assertTrue(team_id.endswith(" girls"))
        self.assertNotEqual(team_id, "bmg national:14u")


if __name__ == "__main__":
    unittest.main()
