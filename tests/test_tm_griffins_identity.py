import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from team_identity import resolve


CANONICAL = "tm:griffins-12u"


class GriffinsIdentityTests(unittest.TestCase):
    def test_bare_griffins_in_a_twelve_u_division_is_the_established_squad(self):
        # Jr. 3SSB West Open Qualifier II (EE 273269, divisionteamid 5709053)
        # registers the squad as bare "TM Griffins" in 12U/6th Grade SELECT.
        for name, division in (("TM Griffins", "12U/6th Grade SELECT"),
                               ("tm-griffins", "6th Grade (12U) Boys Division")):
            with self.subTest(name=name, division=division):
                self.assertEqual(resolve(name, division), (CANONICAL, "override"))

    def test_existing_griffins_twelve_u_aliases_keep_the_identity(self):
        for name, division in (("TM Griffins 12U", "6th Grade (12U) Boys Division"),
                               ("TM Griffins 12u 6th/12U", "12u Silver West")):
            with self.subTest(name=name, division=division):
                self.assertEqual(resolve(name, division)[0], CANONICAL)

    def test_younger_bare_griffins_keep_their_own_cohorts(self):
        self.assertEqual(resolve("TM Griffins", "11u Division 1")[0],
                         "tm griffins:11u")
        self.assertEqual(resolve("TM Griffins 10U", "10U Boys Division")[0],
                         "tm griffins:10u")

    def test_girls_division_does_not_use_boys_override(self):
        team_id, confidence = resolve("TM Griffins", "12u Girls Gold")
        self.assertNotEqual(team_id, CANONICAL)
        self.assertNotEqual(confidence, "override")


if __name__ == "__main__":
    unittest.main()
