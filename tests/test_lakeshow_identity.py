import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from team_identity import resolve


CONFIRMED_ALIAS = "Lakeshow 14U (Fuca) 8th/14U"
CANONICAL = "lakeshow fuca:14u"


class LakeshowIdentityTests(unittest.TestCase):
    def test_confirmed_fastbreak_alias_uses_history_carrying_identity(self):
        team_id, confidence = resolve(CONFIRMED_ALIAS, "14u Gold")
        self.assertEqual(team_id, CANONICAL)
        self.assertEqual(confidence, "override")

    def test_existing_fastbreak_spelling_still_uses_same_identity(self):
        team_id, _ = resolve("Lakeshow 14U Fuca 8th/14U", "14u Gold")
        self.assertEqual(team_id, CANONICAL)

    def test_circuit_california_suffix_uses_established_identity(self):
        for division in ("14U/8th Grade SELECT", "8th Grade Boys"):
            with self.subTest(division=division):
                team_id, confidence = resolve("Lakeshow Fuca (CA)", division)
                self.assertEqual(team_id, CANONICAL)
                self.assertEqual(confidence, "override")

    def test_california_alias_is_age_and_gender_scoped(self):
        self.assertNotEqual(resolve("Lakeshow Fuca (CA)", "13U/7th Grade")[0],
                            CANONICAL)
        team_id, confidence = resolve(
            "Lakeshow Fuca (CA)", "14U/8th Grade Girls")
        self.assertNotEqual(team_id, CANONICAL)
        self.assertNotEqual(confidence, "override")
        self.assertTrue(team_id.endswith(" girls"))

    def test_other_lakeshow_cohorts_stay_separate(self):
        self.assertEqual(resolve("Lakeshow 13U Fuca", "13u Gold")[0],
                         "lakeshow fuca:13u")
        self.assertEqual(resolve("Lakeshow 11U Fuca", "11u Gold")[0],
                         "lakeshow fuca:11u")

    def test_girls_division_does_not_use_boys_override(self):
        team_id, confidence = resolve(CONFIRMED_ALIAS, "14u Girls Gold")
        self.assertNotEqual(team_id, CANONICAL)
        self.assertNotEqual(confidence, "override")


if __name__ == "__main__":
    unittest.main()
