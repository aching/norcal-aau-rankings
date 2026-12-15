import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from build_site import render_identity_section
from team_display import summarize
from team_locations import (
    LOCATIONS, VERIFIED_NON_NORCAL_TEAMS, format_location, home_label,
    location_for, validate_locations,
)


class TeamLocationRegistryTests(unittest.TestCase):
    def test_noco_home_and_eligibility_use_the_same_verified_entry(self):
        team_id = "noco elite 2030:8th"
        location = location_for(team_id)
        self.assertEqual((location["city"], location["state"]),
                         ("Windsor", "CO"))
        self.assertEqual(home_label(team_id), "Windsor, CO")
        self.assertIn(team_id, VERIFIED_NON_NORCAL_TEAMS)
        self.assertEqual(location["norcal"], False)
        self.assertTrue(location["source_url"].startswith("https://"))
        self.assertTrue(location["corroboration_url"].startswith("https://"))
        self.assertEqual(location["verified_on"], "2026-12-07")

    def test_verified_program_sources_add_specific_norcal_team_homes(self):
        self.assertEqual(home_label("norcal elite allocco:14u"),
                         "Walnut Creek, CA")
        self.assertEqual(home_label("justhoop:14u"), "San Leandro, CA")
        self.assertNotIn("norcal elite allocco:14u", VERIFIED_NON_NORCAL_TEAMS)
        self.assertNotIn("justhoop:14u", VERIFIED_NON_NORCAL_TEAMS)

    def test_verified_region_does_not_invent_a_home_city(self):
        location = location_for("stack days marshall:14u")
        self.assertIsNone(location["city"])
        self.assertEqual(location["region"], "Orange County")
        self.assertEqual(location["state"], "CA")
        self.assertEqual(home_label("stack days marshall:14u"),
                         "Orange County, CA (city unknown)")
        self.assertIn("stack days marshall:14u", VERIFIED_NON_NORCAL_TEAMS)

    def test_nextup_alaska_is_verified_non_norcal(self):
        team_id = "nextup alaska:14u"
        location = location_for(team_id)
        self.assertIsNone(location["city"])
        self.assertEqual(location["region"], "Alaska")
        self.assertEqual(location["state"], "AK")
        self.assertEqual(home_label(team_id), "Alaska, AK (city unknown)")
        self.assertEqual(location["norcal"], False)
        self.assertIn(team_id, VERIFIED_NON_NORCAL_TEAMS)
        self.assertIn("divisionteamid=5709092", location["source_url"])

    def test_unverified_identity_is_explicitly_unknown(self):
        location = location_for("some team without research:14u")
        self.assertIsNone(location["city"])
        self.assertIsNone(location["state"])
        self.assertIsNone(location["norcal"])
        self.assertEqual(format_location(location), "Unknown")
        self.assertEqual(home_label("some team without research:14u"), "Unknown")

    def test_registry_validation_requires_evidence_not_a_venue(self):
        self.assertEqual(validate_locations(copy.deepcopy(LOCATIONS)), LOCATIONS)
        base = copy.deepcopy(location_for("noco elite 2030:8th"))
        base.pop("source_url")
        with self.assertRaisesRegex(ValueError, "primary source"):
            validate_locations({"noco elite 2030:8th": base})
        for key, value in (("source_url", "javascript:alert(1)"),
                           ("norcal", None), ("state", "california")):
            with self.subTest(key=key):
                entry = copy.deepcopy(location_for("noco elite 2030:8th"))
                entry[key] = value
                with self.assertRaises(ValueError):
                    validate_locations({"noco elite 2030:8th": entry})


class TeamLocationRenderingTests(unittest.TestCase):
    def test_profile_links_verified_home_evidence(self):
        html = render_identity_section(
            summarize("noco elite 2030:8th", []),
            location_for("noco elite 2030:8th"))
        self.assertIn("<dt>Home city/state</dt><dd>Windsor, CO</dd>", html)
        self.assertIn('href="https://fan.hudl.com/usa/co/windsor/', html)
        self.assertIn('href="https://www.madehoops.com/players/', html)
        self.assertIn("Tournament venues are not used as home locations.", html)

    def test_profile_does_not_guess_an_unknown_home(self):
        html = render_identity_section(summarize("Example Team", []), {})
        self.assertIn("<dt>Home city/state</dt><dd>Unknown</dd>", html)
        self.assertIn("No authoritative home city/state has been verified.", html)
        self.assertIn("Tournament cities are not used as hometowns.", html)

    def test_location_text_is_escaped_and_unsafe_source_is_not_linked(self):
        html = render_identity_section(
            summarize("Example Team", []),
            {"city": "City <One>", "state": "CA",
             "source_url": "javascript:alert(1)",
             "source_name": "Unsafe <Source>", "verified_on": "2026-12-07"})
        self.assertIn("City &lt;One&gt;, CA", html)
        self.assertIn("Unsafe &lt;Source&gt;", html)
        self.assertNotIn("javascript:alert", html)


if __name__ == "__main__":
    unittest.main()
