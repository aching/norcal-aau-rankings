import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import team_identity
from review_identity import record_decision, selected_candidate
from team_identity import (load_reviewed_aliases, resolve,
                           validate_reviewed_alias)
from data_quality import prioritized_backlog


class IdentityReviewTests(unittest.TestCase):
    def setUp(self):
        self.old_aliases = team_identity.REVIEWED_ALIASES
        self.addCleanup(setattr, team_identity, "REVIEWED_ALIASES", self.old_aliases)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "review.json"
        self.decision = {
            "candidate_id": "identity:1", "status": "approved",
            "action": "merge_alias", "raw_name": "Alpha Black",
            "division_hint": "11U Boys", "target_team_id": "alpha:11u",
            "reviewed_by": "Avery", "reviewed_at": "2026-12-07T12:00:00-08:00",
            "note": "Official event registration identifies this exact squad",
            "evidence": ["https://example.com/team"],
        }

    def test_approved_exact_alias_requires_evidence_and_is_scoped(self):
        record_decision(self.path, self.decision)
        aliases = load_reviewed_aliases(self.path)
        team_identity.REVIEWED_ALIASES = aliases  # next build reloads this config
        self.assertEqual(("alpha:11u", "curated"), resolve("Alpha Black", " 11U   Boys "))
        self.assertNotEqual(("alpha:11u", "curated"), resolve("Alpha Black 12U", "12U Boys"))
        self.assertNotEqual(("alpha:11u", "curated"), resolve("Alpha Select", "11U Boys"))
        self.assertEqual("alpha:11u", aliases[("alpha black", "11u boys")])

    def test_grade_and_age_equivalence_is_allowed_only_in_same_cohort(self):
        validate_reviewed_alias("Alpha 6th", "", "alpha:12u")
        self.assertRaises(ValueError, validate_reviewed_alias,
                          "Alpha 6th", "", "alpha:13u")
        self.assertRaises(ValueError, validate_reviewed_alias,
                          "Alpha", "11U Boys", "alpha:12u")

    def test_gender_cannot_cross(self):
        self.assertRaises(ValueError, validate_reviewed_alias,
                          "Alpha Girls", "11U Girls", "alpha:11u")
        self.assertRaises(ValueError, validate_reviewed_alias,
                          "Alpha", "11U Boys", "alpha:11u girls")
        self.decision["target_team_id"] = "alpha:11u girls"
        self.assertRaises(ValueError, record_decision, self.path, self.decision)

    def test_missing_evidence_or_reviewer_fails_closed(self):
        for field in ("evidence", "reviewed_by", "note", "reviewed_at"):
            with self.subTest(field=field):
                value = dict(self.decision)
                value.pop(field)
                self.assertRaises(ValueError, record_decision, self.path, value)

    def test_ambiguous_registration_requires_exact_raw_label(self):
        report = {"identity_candidates": [
            {"candidate_id": "c", "raw_name": "Alpha Black"},
            {"candidate_id": "c", "raw_name": "Alpha Select"},
        ]}
        with self.assertRaises(ValueError):
            selected_candidate(report, "c")
        self.assertEqual("Alpha Select",
                         selected_candidate(report, "c", "Alpha Select")["raw_name"])


class DiscoveryQueueTests(unittest.TestCase):
    def test_cached_discovery_enriches_queue_commands(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "events_ca_archive.json"
            path.write_text(json.dumps([
                {"Id": 261356, "Slug": "rising-stars-2026", "Name": "Rising Stars"},
            ]))
            state = {"events": {"a": {
                "source": "ee", "eid": "261356", "start": "2026-05-30",
                "city": "Oakland, CA", "status": "pending", "name": "Rising Stars",
            }}}
            row = prioritized_backlog(state, "2026-12-07", discovery_paths=[path])[0]
            self.assertEqual("python3 scripts/scrape_tournament.py 261356 rising-stars-2026 data",
                             row["command"])
            self.assertEqual(str(path), row["discovery_evidence"])


if __name__ == "__main__":
    unittest.main()
