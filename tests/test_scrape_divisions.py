import io
import json
import sys
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import scrape_tournament as scraper


class DivisionMergeTests(unittest.TestCase):
    def test_merge_preserves_untouched_and_failed_divisions(self):
        existing = [
            {"Id": 1, "_division_id": 1},
            {"Id": 2, "_division_id": "2"},
            {"Id": 3, "_division_id": 3},
        ]
        updated = [{"Id": 10, "_division_id": 1}]
        merged = scraper.merge_completed_divisions(existing, updated, {1})
        self.assertEqual([game["Id"] for game in merged], [2, 3, 10])
        preserved = scraper.merge_completed_divisions(existing, [], set())
        self.assertEqual(preserved, existing)

    def test_targeted_scrape_preserves_a_failed_division(self):
        html = ('<title>Test event</title><script>divisions: '
                '[{"Id": 1, "Name": "One"}, {"Id": 2, "Name": "Two"}],'
                '</script>')

        def response(_opener, _url, body, _referer):
            if body["divisionid"] == 2:
                raise urllib.error.HTTPError(
                    _url, 429, "Too Many Requests", {}, None)
            game = {"Id": 100, "DateFormatted": "12/5/2026"}
            return json.dumps([{"Name": "Day", "Games": [game]}])

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "99.json"
            path.write_text(json.dumps({
                "tournament_id": "99",
                "games": [
                    {"Id": 10, "_division_id": 1},
                    {"Id": 20, "_division_id": 2},
                ],
            }))
            with mock.patch.object(scraper, "make_opener", return_value=object()), \
                 mock.patch.object(scraper, "get", return_value=html), \
                 mock.patch.object(scraper, "post_xhr", side_effect=response) as post, \
                 mock.patch.object(scraper.time, "sleep"), \
                 mock.patch("scrape_state.record_throttle") as throttle, \
                 mock.patch.object(scraper, "_note"), redirect_stdout(io.StringIO()):
                payload = scraper.scrape_tournament(99, "slug", tmp, {1, 2})
            throttle.assert_has_calls([
                mock.call("ee", "tournament:99", note="429/5xx on division 2")
            ] * 3)
            self.assertEqual(3, throttle.call_count)
            self.assertEqual(post.call_count, 5)
            self.assertEqual([g["Id"] for g in payload["games"]], [20, 100])
            saved = json.loads(path.read_text())
            self.assertEqual(saved["games"], payload["games"])


if __name__ == "__main__":
    unittest.main()
