import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from ranking_evidence import event_decision, load_registry, title_decision
from storage import atomic_write_json


class RankingEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "evidence.json"

    def write(self, payload):
        atomic_write_json(self.path, payload)

    def test_empty_registry_preserves_detection(self):
        self.write({"version": 1, "event_overrides": {}, "title_overrides": {}})
        self.assertTrue(event_decision("ee", "12", detected=True, path=self.path)["include"])
        self.assertTrue(event_decision("ee", "12", detected=True, path=self.path)["include"])
        self.assertTrue(event_decision("bt", "12", detected=True, path=self.path)["include"])
        self.assertFalse(event_decision("bt", "12", detected=False, path=self.path)["include"])
        self.assertEqual("inferred", title_decision("ee", "12", "11U", self.path)["status"])

    def test_confirmed_event_can_be_added_or_suppressed(self):
        self.write({"version": 1, "event_overrides": {
            "ee:12": {"status": "verified", "prestige": False, "note": "Open event",
                       "evidence_url": "https://official.example/event"},
            "bt:12": {"status": "verified", "prestige": True, "note": "Official event",
                       "evidence_url": "https://official.example/verified"},
        }, "title_overrides": {}})
        self.assertFalse(event_decision("ee", "12", detected=True, path=self.path)["include"])
        self.assertTrue(event_decision("bt", "12", detected=False, path=self.path)["include"])

    def test_rejection_defaults_to_exclusion_and_title_is_division_scoped(self):
        self.write({"version": 1, "event_overrides": {
            "ee:12": {"status": "rejected", "note": "Not an official circuit",
                       "evidence_url": "https://official.example/open"},
        }, "title_overrides": {
            "ee:12|11U Boys": {"status": "rejected", "note": "Round robin, not a title bracket",
                                "evidence_url": "https://official.example/schedule"}}})
        self.assertFalse(event_decision("ee", "12", detected=True, path=self.path)["include"])
        self.assertFalse(title_decision("ee", "12", "11U Boys", self.path)["include"])
        self.assertTrue(title_decision("ee", "12", "12U Boys", self.path)["include"])

    def test_every_override_requires_valid_status_note_and_https_evidence(self):
        for rule in ({"status": "verified", "note": "x"},
                     {"status": "verified", "note": "x", "evidence_url": "javascript:alert(1)"},
                     {"status": "unknown", "note": "x", "evidence_url": "https://official.example/x"}):
            with self.subTest(rule=rule):
                self.write({"version": 1, "event_overrides": {"ee:12": rule}, "title_overrides": {}})
                self.assertRaises(ValueError, load_registry, self.path)

    def test_source_and_division_boundaries_are_explicit(self):
        self.write({"version": 1, "event_overrides": {},
                    "title_overrides": {"bt:12|11U": {
                        "status": "rejected", "note": "Wrong provider scope",
                        "evidence_url": "https://official.example/x"}}})
        self.assertRaises(ValueError, load_registry, self.path)


if __name__ == "__main__":
    unittest.main()
