import base64
import datetime as dt
import hashlib
import hmac
import io
import json
import os
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import exposure_api as api


class SignatureTests(unittest.TestCase):
    keychain = api.Credentials("MiXeD-Api-Key", "test-secret")

    def test_documented_algorithm_preserves_key_and_path_rules(self):
        stamp = "2012-10-13T22:13:32.3564453Z"
        expected = base64.b64encode(hmac.new(
            b"test-secret",
            b"MIXED-API-KEY&GET&2012-10-13T22:13:32.3564453Z&/API/V1/EVENTS",
            hashlib.sha256).digest()).decode("ascii")
        self.assertEqual(api.signature(self.keychain, "GET", stamp,
                                       "/api/v1/events?PageNumber=1"), expected)

    def test_timestamp_is_utc_with_seven_fractional_digits(self):
        moment = dt.datetime(2026, 12, 8, 22, 1, 2, 345678,
                             tzinfo=dt.timezone(dt.timedelta(hours=-8)))
        self.assertEqual(api.timestamp(moment), "2026-12-09T06:01:02.3456780Z")

    def test_authentication_header_and_timestamp(self):
        now = dt.datetime(2026, 12, 8, tzinfo=dt.timezone.utc)
        headers = api.authentication(self.keychain, "/api/v1/games", now)
        self.assertTrue(headers["Authentication"].startswith("MiXeD-Api-Key."))
        self.assertEqual(headers["Timestamp"], "2026-12-08T00:00:00.0000000Z")
        self.assertNotIn("test-secret", str(headers))

    def test_private_or_mutating_endpoints_are_rejected(self):
        with self.assertRaises(ValueError):
            api.signature(self.keychain, "POST", "2026-12-08", "/api/v1/games")
        for path in ("https://basketball.exposureevents.com/api/v1/events",
                     "/api/v1/players", "/api/v1/../account", "//other.test/events"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                api.validate_path(path)


class CredentialTests(unittest.TestCase):
    def test_environment_requires_complete_pair(self):
        with mock.patch.dict(os.environ, {"EXPOSURE_API_KEY": "one"}, clear=True):
            with self.assertRaises(api.CredentialError):
                api.environment_credentials()
        with mock.patch.dict(os.environ, {
                "EXPOSURE_API_KEY": "api", "EXPOSURE_API_SECRET": "secret"}, clear=True):
            self.assertEqual(api.environment_credentials(), api.Credentials("api", "secret"))

    def test_keychain_values_are_not_logged_or_trimmed(self):
        result = mock.Mock(returncode=0, stdout=" key with exact case \n")
        with mock.patch.object(api, "_security", return_value=result) as security:
            loaded = api.load_keychain_credentials()
        self.assertEqual(loaded.api_key, " key with exact case ")
        self.assertEqual(loaded.secret_key, " key with exact case ")
        self.assertIs(security.call_args_list[0].kwargs["service"], api.SERVICE)

    def test_store_does_not_expose_values_in_errors(self):
        with mock.patch.object(api, "_security", return_value=mock.Mock(returncode=1)):
            with self.assertRaises(api.CredentialError) as raised:
                api.store_keychain_credentials(api.Credentials("private-key", "private-secret"))
        self.assertNotIn("private-", str(raised.exception))


class ClientTests(unittest.TestCase):
    credentials = api.Credentials("fixture-key", "fixture-secret")

    def client(self, opener, **kwargs):
        return api.ExposureClient(
            credential_provider=lambda: self.credentials,
            opener=opener, sleep=kwargs.pop("sleep", lambda _: None),
            clock=kwargs.pop("clock", lambda: dt.datetime(2026, 12, 8, tzinfo=dt.timezone.utc)),
            delay_seconds=0, **kwargs)

    def test_authenticated_get(self):
        calls = []
        def opener(request, timeout):
            calls.append(request)
            return io.StringIO('{"Events": {"Total": 1, "Results": []}}')
        payload = self.client(opener).get("/api/v1/events", {"Id": 279569})
        self.assertEqual(payload["Events"]["Total"], 1)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].get_method(), "GET")
        self.assertIn("Id=279569", calls[0].full_url)
        self.assertTrue(calls[0].get_header("Authentication").startswith("fixture-key."))
        self.assertNotIn("fixture-secret", calls[0].full_url)

    def test_http_error_never_includes_secret_or_response_body(self):
        http_error = urllib.error.HTTPError(
            api.BASE + "/api/v1/events", 403, "Forbidden", {},
            io.BytesIO(b'{"Error":"fixture-secret and private data"}'))
        with self.assertRaises(api.APIError) as raised:
            self.client(lambda request, timeout: (_ for _ in ()).throw(http_error)).get(
                "/api/v1/events", retries=0)
        self.assertEqual(raised.exception.code, 403)
        self.assertNotIn("fixture-secret", str(raised.exception))
        self.assertNotIn("private data", str(raised.exception))

    def test_rate_limit_retries_with_backoff(self):
        sleeps = []
        http_error = urllib.error.HTTPError(
            api.BASE + "/api/v1/events", 429, "Too Many Requests", {}, None)
        attempts = [http_error, io.StringIO('{"Events": {}}')]
        def opener(request, timeout):
            value = attempts.pop(0)
            if isinstance(value, Exception):
                raise value
            return value
        payload = self.client(opener, sleep=sleeps.append).get("/api/v1/events", retries=2)
        self.assertEqual(payload, {"Events": {}})
        self.assertEqual(sleeps, [30])
        self.assertEqual(len(attempts), 0)

    def test_pagination_uses_explicit_completion(self):
        pages = []
        def get(path, params=None, **kwargs):
            page = params["page"]
            pages.append((page, params["pagesize"]))
            return {"Divisions": {"Total": 2, "TotalRecords": 2,
                                  "Results": [{"Id": page}]}}
        # Patch the network method only; no credentials or Keychain access.
        client = self.client(None)
        client.get = get
        records, metadata = client.pages("/api/v1/divisions", "Divisions", {
            "EventId": 42}, page_size=1)
        self.assertEqual(records, [{"Id": 1}, {"Id": 2}])
        self.assertEqual(pages, [(1, 1), (2, 1)])

    def test_malformed_page_is_not_an_empty_corpus(self):
        client = self.client(None)
        client.get = lambda *args, **kwargs: {"Games": {"Total": 0}}
        with self.assertRaises(api.APIError):
            api.response_page(client.get("/api/v1/games"), "Games", "/api/v1/games")

    def test_conflicting_page_totals_fail_closed(self):
        client = self.client(None)
        client.get = lambda *args, **kwargs: {"Games": {
            "Total": 2, "TotalRecords": 3, "Results": [{"Id": 1}]}}
        with self.assertRaises(api.APIError):
            client.pages("/api/v1/games", "Games", {"EventId": 42}, page_size=2)

    def test_provider_error_metadata_is_bounded_and_redacted(self):
        body = json.dumps({"Error": {"Code": "fixture-secret", "Message": "private body",
                                    "Request": {"RequestField": "Authentication"},
                                    "Other": "must not be printed"}}).encode()
        error = urllib.error.HTTPError(api.BASE, 500, "Server Error", {}, io.BytesIO(body))
        detail = api._safe_api_error(error, self.credentials)
        error.close()
        self.assertNotIn("fixture-secret", json.dumps(detail))
        self.assertNotIn("private body", json.dumps(detail))
        self.assertNotIn("must not be printed", json.dumps(detail))
        self.assertEqual(detail["request_field"], "Authentication")

    def test_array_form_error_is_redacted(self):
        body = json.dumps({"Errors": [{"Code": 7, "Message": "Token fixture-key at user@example.com"}]}).encode()
        error = urllib.error.HTTPError(api.BASE, 500, "Server Error", {}, io.BytesIO(body))
        detail = api._safe_api_error(error, self.credentials)
        error.close()
        self.assertNotIn("fixture-key", json.dumps(detail))
        self.assertNotIn("user@example.com", json.dumps(detail))
        self.assertEqual(detail["errors"][0]["Code"], 7)
        self.assertEqual(detail["errors"][0]["Message"], "Token <redacted> at <redacted-account>")

    def test_probe_outputs_schema_not_authenticated_body_values(self):
        calls = []
        class Fake:
            def get(self, path, params=None, **kwargs):
                calls.append((path, params.get("pagesize")))
                assert kwargs.get("retries") == 0
                assert callable(kwargs.get("on_http_error"))
                if path.endswith("/events"):
                    assert params == {"id": 279569, "inactive": "true"}
                    return {"Event": {"Id": 279569, "Name": "Public event",
                                      "PrivateContact": "not-output"}}
                rows = {
                    "Divisions": [{"Id": 9581, "Name": "14U", "Settings": "not-output"}],
                    "Games": [{"Id": 42, "Date": "12/5/2026", "DateFormatted": "Dec 5, 2026",
                               "HomeTeam": {"TeamId": 139, "Name": "A"},
                               "AwayTeam": {"TeamId": 140, "Name": "B"},
                               "HomeTeamScore": 51, "AwayTeamScore": 47}],
                }
                envelope = path.rsplit("/", 1)[-1].title()
                assert params == {"eventid": 279569, "page": 1, "pagesize": 1}
                return {envelope: {"Total": 1, "TotalRecords": 1,
                                   "Results": rows[envelope]}}
        output = io.StringIO()
        with mock.patch("sys.stdout", new=output):
            api.probe(Fake(), 279569, inactive=True)
        values = json.loads(output.getvalue())
        self.assertEqual(calls, [("/api/v1/events", None), ("/api/v1/games", 1),
                                 ("/api/v1/divisions", 1)])
        self.assertEqual(values["game_field_shapes"]["Status"]["present"], False)
        self.assertEqual(values["game_field_shapes"]["HomeTeamScore"]["type"], "int")
        # Field names are schema diagnostics; their associated values are not emitted.
        self.assertIn("PrivateContact", values["event_fields"])
        self.assertNotIn("not-output", output.getvalue())


if __name__ == "__main__":
    unittest.main()
