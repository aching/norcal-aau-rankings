import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from team_identity import normalize, resolve


class CaliforniaCircuitSuffixTests(unittest.TestCase):
    def test_trailing_location_suffix_unifies_identity_across_cohorts(self):
        for name, division, expected in (
                ("FRO 13u (CA)", "14U Gold", "fro:13u"),
                ("Lakeshow Ali (CA)", "12U/6th Grade", "lakeshow ali:12u"),
                ("Bay City 2032 (CA)", "12U/6th Grade", "bay city 2032:12u"),
                ("Coastal Premier (CA) - S", "15U 3Stripes Gold",
                 "coastal premier s:15u"),
                ("Ca Seals Black (CA) - S", "16U 3Stripes Gold",
                 "ca seals black s:16u"),
                ("Bay Boyz (CA) Gold", "14U D1", "bay boyz gold:14u"),
                ("Young Nalas (CA)", "12U/6th Grade Girls Select",
                 "young nalas:12u girls")):
            with self.subTest(name=name, division=division):
                self.assertEqual(resolve(name, division), (expected, "normalized"))

    def test_squad_words_and_internal_qualifiers_survive(self):
        self.assertEqual(
            resolve("Team Just Respect (BLACK) (CA)", "14U/8th Grade"),
            ("team just respect black:14u", "normalized"))
        self.assertEqual(normalize("CA Dream (CA) Blue")["program"],
                         "ca dream blue")
        self.assertEqual(normalize("CA AllStars")["program"], "ca allstars")
        self.assertEqual(normalize("(CA)")["program"], "ca")
        self.assertEqual(normalize("Team California")["program"],
                         "team california")

    def test_exact_curated_aliases_still_take_precedence(self):
        self.assertEqual(
            resolve("Lakeshow Fuca (CA)", "14U/8th Grade SELECT"),
            ("lakeshow fuca:14u", "override"))
        self.assertEqual(
            resolve("Payton's Place 2031 (CA)", "14U/8th Grade STRIPES BOOST"),
            ("payton's place:14u", "override"))


if __name__ == "__main__":
    unittest.main()
