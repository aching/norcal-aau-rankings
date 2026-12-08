import copy
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_clubs
from club_contacts import (
    UNKNOWN_CONTACT, contact_for, instagram_url, validate_contacts,
    website_label,
)
from html_utils import esc


class ClubContactRegistryTests(unittest.TestCase):
    def test_verified_contact_registry_and_labels(self):
        club = contact_for("lakeshow")
        self.assertEqual(club["website"], "https://www.lakeshowhoops.com/")
        self.assertEqual(website_label(club["website"]), "lakeshowhoops.com")
        self.assertEqual(club["instagram_handle"], "lakeshowhoops")
        self.assertEqual(instagram_url(club["instagram_handle"]),
                         "https://www.instagram.com/lakeshowhoops/")
        self.assertEqual(club["website_source_url"], club["website"])
        self.assertEqual(club["verified_on"], "2026-12-07")

    def test_unknown_club_and_partial_links_do_not_invent_the_other_field(self):
        self.assertEqual(contact_for("unresearched"), UNKNOWN_CONTACT)
        entry = {
            "website": "https://example.com/",
            "instagram_handle": "example_hoops",
            "website_source_url": "https://example.com/about",
            "instagram_source_url": "https://example.com/social",
            "verified_on": "2026-12-07",
        }
        self.assertEqual(validate_contacts({"example": entry})["example"],
                         {**UNKNOWN_CONTACT, **entry})

    def test_invalid_calls_and_handles_are_rejected(self):
        entry = copy.deepcopy(contact_for("lakeshow"))
        for field, value in (("website", "javascript:alert(1)"),
                             ("instagram_handle", "@name"),
                             ("instagram_handle", "name/extra"),
                             ("instagram_source_url", "javascript:alert(1)"),
                             ("verified_on", "December")):
            with self.subTest(field=field):
                candidate = copy.deepcopy(entry)
                candidate[field] = value
                with self.assertRaises((ValueError, TypeError)):
                    validate_contacts({"lakeshow": candidate})
        with self.assertRaisesRegex(ValueError, "at least one"):
            validate_contacts({"empty": {
                "website": None, "instagram_handle": None,
                "verified_on": "2026-12-07"}})


class ClubContactRenderingTests(unittest.TestCase):
    def test_every_index_row_and_profile_has_contacts_or_unknown(self):
        teams = ["soldiers alpha:14u", "soldiers beta:14u",
                 "other alpha:11u", "other beta:11u"]
        pmap = {team: (team.rsplit(":", 1)[1], f"team-{i}.html")
                for i, team in enumerate(teams)}
        info = {
            team: {"rank": i + 1, "score": .1, "wl": "5-0",
                   "tier": "national", "sos": .1,
                   "cohort": team.rsplit(":", 1)[1]}
            for i, team in enumerate(teams[::2])
        }
        club = build_clubs.club_of(teams[0])
        slug = build_clubs.slugify(club)
        real_lakeshow = contact_for("lakeshow")

        def fake_contact(candidate):
            return real_lakeshow if candidate == slug else UNKNOWN_CONTACT

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scripts = root / "scripts"
            scripts.mkdir()
            (root / "data").mkdir()
            out = root / "site" / "clubs"
            with (mock.patch.object(build_clubs, "HERE", scripts),
                  mock.patch.object(build_clubs, "OUT", out),
                  mock.patch.object(build_clubs, "all_pages_map", return_value=pmap),
                  mock.patch.object(build_clubs, "load_boards", return_value=info),
                  mock.patch.object(build_clubs, "contact_for", side_effect=fake_contact)):
                build_clubs.main()
            index = (root / "site" / "clubs.html").read_text()
            body = index.split("<tbody>", 1)[1].split("</tbody>", 1)[0]
            rows = re.findall(r"<tr>(.*?)</tr>", body, re.S)
            self.assertEqual(len(rows), 2)
            for row in rows:
                self.assertEqual(len(re.findall(r"<td(?: [^>]*)?>", row)), 7)
            self.assertIn('href="https://www.lakeshowhoops.com/"', index)
            self.assertIn('href="https://www.instagram.com/lakeshowhoops/"', index)
            self.assertIn("@lakeshowhoops", index)
            self.assertIn("Unknown", index)
            self.assertIn("<th>Website</th><th>Instagram</th>", index)

            profile = (out / f"{slug}.html").read_text()
            self.assertIn("<strong>Website:</strong>", profile)
            self.assertIn("<strong>Instagram:</strong>", profile)
            self.assertIn("Verified 2026-12-07", profile)
            self.assertIn("website evidence", profile)
            self.assertIn("Instagram evidence", profile)

    def test_profile_fully_unknown_and_known_contact_links_separately(self):
        unknown = build_clubs.profile_contacts("unresearched")
        self.assertEqual(unknown.count("Unknown"), 3)
        self.assertNotIn("Verified", unknown)
        known = build_clubs.contact_pair("team-esface")
        self.assertIn("teamesface.com", known[0])
        self.assertIn("@teamesface", known[1])
        self.assertIn('href="https://www.instagram.com/teamesface/"', known[1])


if __name__ == "__main__":
    unittest.main()
