import contextlib
import io
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import batch_scrape_bracketteam as batch
import scrape_bracketteam as client


TODAY = date(2026, 12, 7)


def pending(date="2026-12-06", *, unscheduled=False):
    return {"id": 101, "date": date, "has_result": False,
            "unscheduled": unscheduled}


class BTRefreshDecisionTests(unittest.TestCase):
    def cache(self, directory, *, games=None, checked="2026-12-06",
              end_date="2026-12-06"):
        path = Path(directory) / "bt_42.json"
        payload = {"scraped_at": checked, "end_date": end_date,
                   "games": games or []}
        path.write_text(json.dumps(payload))
        return path, {"end_date": end_date}

    def test_missing_and_overdue_events_refresh(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, event = self.cache(tmp, games=[pending()])
            self.assertTrue(batch.bt_refresh_reason(event, path, TODAY)[0])
            path.unlink()
            self.assertEqual(batch.bt_refresh_reason(event, path, TODAY),
                             (True, "new event"))

    def test_final_results_future_games_and_fresh_checks_skip(self):
        with tempfile.TemporaryDirectory() as tmp:
            final = pending()
            final["has_result"] = True
            path, event = self.cache(tmp, games=[final], checked="2026-11-01")
            self.assertFalse(batch.bt_refresh_reason(event, path, TODAY)[0])
            path, event = self.cache(tmp, games=[pending("2026-12-13")],
                                     checked="2026-12-01")
            self.assertFalse(batch.bt_refresh_reason(event, path, TODAY)[0])
            path, event = self.cache(tmp, games=[pending()], checked="2026-12-07")
            self.assertFalse(batch.bt_refresh_reason(event, path, TODAY)[0])

    def test_unfinished_results_recheck_weekly(self):
        with tempfile.TemporaryDirectory() as tmp:
            # A result that already passed before the latest scrape must not
            # repeatedly trigger its initial refresh; only the 7-day gate can.
            path, event = self.cache(tmp, games=[pending("2026-11-20")],
                                     checked="2026-11-29")
            self.assertTrue(batch.bt_refresh_reason(event, path, TODAY)[0])
            path, event = self.cache(tmp, games=[pending("2026-11-20")],
                                     checked="2026-12-06")
            self.assertFalse(batch.bt_refresh_reason(event, path, TODAY)[0])
            self.assertTrue(batch.bt_refresh_reason(event, path, date(2026, 12, 13))[0])

    def test_explicitly_unscheduled_games_do_not_force_refreshes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, event = self.cache(
                tmp, games=[pending(unscheduled=True)], checked="2026-01-01")
            self.assertFalse(batch.bt_refresh_reason(event, path, TODAY)[0])

    def test_empty_events_wait_for_end_then_recheck_every_14_days(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, event = self.cache(tmp, checked="2026-12-05")
            self.assertTrue(batch.bt_refresh_reason(event, path, TODAY)[0])
            path, event = self.cache(tmp, checked="2026-12-07")
            self.assertFalse(batch.bt_refresh_reason(event, path, TODAY)[0])
            self.assertFalse(batch.bt_refresh_reason(event, path, date(2026, 12, 20))[0])
            self.assertTrue(batch.bt_refresh_reason(event, path, date(2026, 12, 21))[0])

    def test_terminal_gone_recheck_is_respected(self):
        ledger = {"bt:42": {"status": "gone", "next_retry": "2027-03-07"}}
        with tempfile.TemporaryDirectory() as tmp:
            path, event = self.cache(tmp, games=[pending()], checked="2026-11-20")
            self.assertFalse(batch.bt_refresh_reason(
                event, path, TODAY, events_ledger=ledger)[0])
            path.unlink()
            self.assertFalse(batch.bt_refresh_reason(
                event, path, TODAY, events_ledger=ledger)[0])

    def test_unreadable_cache_requests_repair(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bt_42.json"
            path.write_text("{not valid")
            self.assertEqual(
                batch.bt_refresh_reason({"end_date": "2026-12-06"}, path, TODAY),
                (True, "unreadable cache"))

    def test_later_pending_game_is_not_hidden_by_older_pending_game(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, event = self.cache(
                tmp, games=[pending("2026-11-20"), pending("2026-12-06")],
                checked="2026-12-06")
            self.assertTrue(batch.bt_refresh_reason(event, path, TODAY)[0])

    def test_eligible_cached_event_is_recovered_after_leaving_discovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, _ = self.cache(tmp, games=[pending()], checked="2026-12-06")
            payload = json.loads(path.read_text())
            payload.update({"event_name": "Oakland Invitational",
                            "venues": [{"city": "Oakland"}]})
            path.write_text(json.dumps(payload))
            selected, recovered = batch.bt_refresh_candidates(tmp, [], TODAY)
            self.assertEqual(recovered, 1)
            self.assertEqual([event["id"] for event in selected], [42])

    def test_recovery_dedupes_string_discovery_id_and_integer_file_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, event = self.cache(tmp, games=[pending()], checked="2026-12-06")
            payload = json.loads(path.read_text())
            payload["venues"] = [{"city": "Oakland"}]
            path.write_text(json.dumps(payload))
            selected, recovered = batch.bt_refresh_candidates(
                tmp, [dict(event, id="42", city="Oakland")], TODAY)
            self.assertEqual(recovered, 0)
            self.assertEqual([event["id"] for event in selected], ["42"])

    def test_recovery_does_not_widen_geographic_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, _ = self.cache(tmp, games=[pending()], checked="2026-12-06")
            payload = json.loads(path.read_text())
            payload["venues"] = [{"city": "Las Vegas", "state": "Nevada"}]
            path.write_text(json.dumps(payload))
            self.assertEqual(batch.bt_refresh_candidates(tmp, [], TODAY), ([], 0))


class BTRefetchIntegrityTests(unittest.TestCase):
    def test_partial_division_failure_aborts_complete_event_payload(self):
        def fake_get(path, params):
            if path == "/get-public-tournament":
                return {"tournament": {"event_name": "Example"}}
            if params["division_id"] == 2:
                raise TimeoutError("simulated division timeout")
            return {"matches": [], "division_teams": []}

        with (mock.patch.object(client, "api_get", side_effect=fake_get),
              mock.patch.object(client, "api_post", return_value={
                  "divisions": [{"id": 1, "division_name": "One"},
                                {"id": 2, "division_name": "Two"}]}),
              mock.patch.object(client.time, "sleep"),
              self.assertRaisesRegex(RuntimeError, "1 division request.*failed")):
            client.scrape_event(42)

    def test_api_error_cannot_be_treated_as_an_empty_event(self):
        with mock.patch.object(client, "api_get", return_value={
                "success": False, "message": "source unavailable"}):
            with self.assertRaisesRegex(RuntimeError, "source unavailable"):
                client.scrape_event(42)

    def test_not_found_preserves_json_and_records_terminal_gone(self):
        original = {"event_id": 42, "end_date": "2026-12-06",
                    "scraped_at": "2026-12-06", "games": [pending()],
                    "event_name": "Oakland Invitational",
                    "venues": [{"city": "Oakland"}]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bt_42.json"
            path.write_text(json.dumps(original))
            with (mock.patch.object(batch, "discover_events", return_value=[]),
                  mock.patch.object(batch, "load_scrape_state", return_value={}),
                  mock.patch.object(batch, "scrape_event",
                                    side_effect=client.EventNotFound("Event not found")),
                  mock.patch.object(batch, "record_event",
                                    return_value={"status": "gone"}) as terminal,
                  mock.patch.object(batch, "record") as recorded,
                  contextlib.redirect_stdout(io.StringIO())):
                summary = batch.main(str(tmp), interactive=False)
            self.assertEqual(json.loads(path.read_text()), original)
            self.assertEqual(summary["failed"], 0)
            self.assertEqual(summary["gone"], 1)
            self.assertEqual(terminal.call_args.args[:3], ("bt", 42, "gone"))
            self.assertEqual(recorded.call_args.args[2]["failed"], 0)

    def test_batch_failure_preserves_previous_json_and_records_failure(self):
        original = {"event_id": 42, "end_date": "2026-12-06",
                    "scraped_at": "2026-11-30", "games": [pending()]}
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            path = out / "bt_42.json"
            path.write_text(json.dumps(original))
            with (mock.patch.object(batch, "discover_events", return_value=[
                      {"id": 42, "event_name": "Example", "city": "Oakland", "end_date": "2026-12-06"}]),
                  mock.patch.object(batch, "scrape_event",
                                    side_effect=RuntimeError("partial division failure")),
                  mock.patch.object(batch, "record") as recorded,
                  contextlib.redirect_stdout(io.StringIO())):
                batch.main(str(out), interactive=False)
            self.assertEqual(json.loads(path.read_text()), original)
            self.assertEqual(recorded.call_args.args[2]["failed"], 1)
            self.assertEqual(recorded.call_args.args[2]["refreshed"], 0)


if __name__ == "__main__":
    unittest.main()
