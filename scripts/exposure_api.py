#!/usr/bin/env python3
"""Signed, read-only client for the official Exposure Events v1 API.

Authentication documentation:
https://basketball.exposureevents.com/api/getting-started

Only the documented event/division/game reads are permitted here. No web-token
extraction, HTML scraping, private account endpoints, or mutations.
"""
import argparse
import base64
import datetime as dt
import getpass
import hashlib
import hmac
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import namedtuple
from pathlib import Path

BASE = "https://basketball.exposureevents.com"
UA = "AAU-Basketball-Aggregator/0.1 (avery@aptoslabs.com)"
SERVICE = "aau-basketball/exposure-events-api"
READ_PATHS = frozenset(("/api/v1/events", "/api/v1/divisions", "/api/v1/games"))
Credentials = namedtuple("Credentials", ("api_key", "secret_key"))


class APIError(RuntimeError):
    """An API failure that deliberately does not contain credentials."""
    def __init__(self, message, code=None, path=None):
        super().__init__(message)
        self.code = code
        self.path = path


def validate_path(path):
    parts = urllib.parse.urlsplit(path)
    if parts.scheme or parts.netloc or parts.fragment:
        raise ValueError("API requests require a relative path without a fragment")
    if parts.path not in READ_PATHS:
        raise ValueError("read-only Exposure endpoint is not in the supported list")
    return parts


def signature(credentials, method, timestamp, path):
    """Uppercase & delimited API key, method, timestamp and relative path."""
    if method.upper() != "GET":
        raise ValueError("the Exposure ingestion client is read-only")
    validate_path(path)
    message = "&".join((credentials.api_key, method.upper(), timestamp,
                        urllib.parse.urlsplit(path).path)).upper()
    digest = hmac.new(credentials.secret_key.encode("utf-8"),
                      message.encode("utf-8"), hashlib.sha256).digest()
    return base64.b64encode(digest).decode("ascii")


def timestamp(value):
    """UTC with the seven fractional digits used by the .NET examples."""
    value = value.astimezone(dt.timezone.utc)
    return value.strftime("%Y-%m-%dT%H:%M:%S.") + f"{value.microsecond:06d}0Z"


def authentication(credentials, path, now, method="GET"):
    stamp = timestamp(now)
    return {"Authentication": credentials.api_key + "." + signature(
        credentials, method, stamp, path), "Timestamp": stamp}


class CredentialError(RuntimeError):
    pass


def environment_credentials():
    key, secret = os.environ.get("EXPOSURE_API_KEY"), os.environ.get("EXPOSURE_API_SECRET")
    if not key and not secret:
        return None
    if not key or not secret:
        raise CredentialError("set both EXPOSURE_API_KEY and EXPOSURE_API_SECRET")
    return Credentials(key, secret)


def _security(command, account, value=None, service=SERVICE):
    if platform.system() != "Darwin" or not shutil.which("security"):
        raise CredentialError("Exposure Keychain storage requires macOS security(1)")
    try:
        return subprocess.run(["security", command, "-s", service, "-a", account]
                              + (["-w", value] if value is not None else ["-w"]),
                              capture_output=True, text=True, check=False)
    except OSError as error:
        raise CredentialError("could not access macOS Keychain") from error


def load_keychain_credentials(service=SERVICE):
    values = []
    for account in ("api-key", "api-secret"):
        result = _security("find-generic-password", account, service=service)
        if result.returncode:
            raise CredentialError("configure the Exposure API key and secret in macOS Keychain")
        # Only remove the output line ending; credentials themselves are not trimmed.
        values.append(result.stdout.rstrip("\r\n"))
    if not all(values):
        raise CredentialError("the stored Exposure credentials are empty")
    return Credentials(*values)


def credentials_from_config():
    return environment_credentials() or load_keychain_credentials()


def store_keychain_credentials(credentials, service=SERVICE):
    if not credentials.api_key.strip() or not credentials.secret_key:
        raise CredentialError("API key and secret must not be empty")
    for account, value in zip(("api-secret", "api-key"),
                              (credentials.secret_key, credentials.api_key)):
        result = _security("add-generic-password", account, value, service)
        if result.returncode:
            raise CredentialError(
                f"could not store Exposure {account} in Keychain; check Keychain access")


def _number(value, field):
    if type(value) is not int or value < 0:
        raise APIError(f"Exposure response has an invalid {field}")
    return value


def response_page(payload, envelope, path):
    if not isinstance(payload, dict) or payload.get("Error") is not None:
        raise APIError("Exposure returned an error response", path=path)
    data = payload.get(envelope)
    if not isinstance(data, dict) or not isinstance(data.get("Results"), list):
        raise APIError(f"Exposure response lacks the {envelope}.Results list", path=path)
    return data


class ExposureClient:
    def __init__(self, credential_provider=credentials_from_config,
                 opener=None, sleep=time.sleep, clock=None, monotonic=time.monotonic,
                 delay_seconds=2.0, timeout=45):
        self._credential_provider = credential_provider
        self._credentials = None
        self._opener = opener or urllib.request.urlopen
        self._sleep = sleep
        self._clock = clock or (lambda: dt.datetime.now(dt.timezone.utc))
        self._monotonic = monotonic
        self.delay_seconds = delay_seconds
        self.timeout = timeout
        self._last_request = None

    def credentials(self):
        if self._credentials is None:
            self._credentials = self._credential_provider()
        return self._credentials

    def get(self, path, params=None, retries=3, on_http_error=None):
        """Get an authenticated JSON object without logging response bodies or headers."""
        parts = validate_path(path)
        query = list(urllib.parse.parse_qsl(parts.query, keep_blank_values=True))
        query.extend(urllib.parse.parse_qsl(urllib.parse.urlencode(params or {})))
        url = BASE + parts.path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        for attempt in range(retries + 1):
            wait = (self._last_request + self.delay_seconds - self._monotonic()
                    if self._last_request is not None else 0)
            if wait > 0:
                self._sleep(wait)
            self._last_request = self._monotonic()
            headers = {"User-Agent": UA, "Accept": "application/json",
                       **authentication(self.credentials(), parts.path, self._clock())}
            request = urllib.request.Request(url, headers=headers, method="GET")
            try:
                with self._opener(request, timeout=self.timeout) as response:
                    payload = json.load(response)
                if not isinstance(payload, dict):
                    raise APIError("Exposure response is not a JSON object", path=parts.path)
                return payload
            except urllib.error.HTTPError as error:
                if on_http_error:
                    on_http_error(error)
                error.close()
                if error.code not in (429, 500, 502, 503, 504) or attempt >= retries:
                    raise APIError(
                        f"Exposure API request failed with HTTP {error.code}", error.code,
                        parts.path) from error
                self._sleep(30 * (2 ** attempt))
            except (urllib.error.URLError, TimeoutError, ValueError) as error:
                if attempt >= retries:
                    raise APIError("Exposure API network/response failure",
                                   path=parts.path) from error
                self._sleep(30 * (2 ** attempt))
        raise AssertionError("retry loop must return or raise")

    def pages(self, path, envelope, params=None, page_size=100, on_http_error=None):
        """Read until corroborated completion, not the first empty/malformed page."""
        if type(page_size) is not int or not 1 <= page_size <= 100:
            raise ValueError("API page_size must be between 1 and 100")
        records = []
        params = dict(params or {})
        page_number = 1
        while page_number <= 1000:
            query = {**params, "page": page_number, "pagesize": page_size}
            payload = self.get(path, query, on_http_error=on_http_error)
            data = response_page(payload, envelope, path)
            results = data["Results"]
            records.extend(results)
            total_records = _number(data["TotalRecords"], "TotalRecords") if data.get("TotalRecords") is not None else None
            total_pages = _number(data["Total"], "Total") if data.get("Total") is not None else None
            if total_records is not None and len(records) > total_records:
                raise APIError("Exposure pagination exceeds its declared records", path=path)
            if total_records is not None and len(records) == total_records:
                return records, data
            if total_pages is not None and page_number >= total_pages:
                if total_records is not None and len(records) != total_records:
                    raise APIError("Exposure pagination totals disagree", path=path)
                return records, data
            if not results and total_records is None and total_pages is None:
                return records, data
            if len(results) < page_size:
                if ((total_records is not None and len(records) != total_records)
                        or (total_pages is not None and page_number < total_pages)):
                    raise APIError("Exposure returned a short page before completion", path=path)
                return records, data
            page_number += 1
        raise APIError("Exposure pagination exceeds 1,000 pages", path=path)


def _field_shapes(row, fields):
    row = row if isinstance(row, dict) else {}
    return {field: {"present": field in row,
                    "type": type(row.get(field)).__name__ if field in row else None}
            for field in fields}


def _safe_api_error(error, credentials):
    """Return only bounded, redacted provider error metadata, never raw messages."""
    raw = error.read(8192)
    detail = {"http_status": int(error.code)}
    try:
        payload = json.loads(raw)
    except (ValueError, TypeError):
        detail["body_format"] = "empty" if not raw else "non_json"
        return detail
    detail["body_format"] = "json"
    if isinstance(payload, dict):
        detail["response_fields"] = sorted(
            key for key in payload if isinstance(key, str) and len(key) <= 80
            and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]*", key))[:40]
        exception_type = payload.get("ExceptionType")
        if isinstance(exception_type, str):
            exception_type = re.sub(re.escape(credentials.api_key), "<redacted>",
                                    exception_type, flags=re.IGNORECASE)
            exception_type = exception_type.replace(credentials.secret_key, "<redacted>")
            if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+",
                            exception_type):
                detail["exception_type"] = exception_type
    def bounded(value):
        if not isinstance(value, str):
            return None
        for credential, case_sensitive in ((credentials.secret_key, True),
                                           (credentials.api_key, False)):
            for form in (credential, urllib.parse.quote_plus(credential, safe="")):
                if form:
                    value = re.sub(re.escape(form), "<redacted>", value,
                                   flags=0 if case_sensitive else re.IGNORECASE)
        value = re.sub(r"(?i)\b(?:authentication|authorization)\b\s*[:=]\s*\S+(?:\s+\S+)?",
                       "<redacted-authentication>", value)
        value = re.sub(r"(?<![A-Za-z0-9+/])[A-Za-z0-9+/]{40,}={0,2}(?![A-Za-z0-9+/=])",
                       "<redacted-token>", value)
        value = re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
                       "<redacted-account>", value)
        value = re.sub(r"\s+", " ", value).strip()
        return (value[:240] + "...") if len(value) > 240 else value

    if isinstance(payload, dict) and isinstance(payload.get("Errors"), list):
        entries = payload["Errors"]
        detail["errors_count"] = len(entries)
        cleaned = []
        for entry in entries[:3]:
            if isinstance(entry, dict):
                item = {}
                for key in ("Code", "Message", "RequestField"):
                    value = entry.get(key)
                    if type(value) is int:
                        item[key] = value
                    else:
                        text = bounded(value)
                        if text:
                            item[key] = text
                if item:
                    cleaned.append(item)
            elif isinstance(entry, str) and bounded(entry):
                cleaned.append({"message": bounded(entry)})
        if cleaned:
            detail["errors"] = cleaned
    error_body = payload.get("Error") if isinstance(payload, dict) else None
    if not isinstance(error_body, dict):
        return detail
    for label, value in (("error_code", error_body.get("Code")),
                         ("request_field", (error_body.get("Request") or {}).get("RequestField")
                          if isinstance(error_body.get("Request"), dict) else None)):
        if type(value) is int:
            detail[label] = value
        elif isinstance(value, str):
            value = re.sub(re.escape(credentials.api_key), "<redacted>", value,
                           flags=re.IGNORECASE)
            value = value.replace(credentials.secret_key, "<redacted>")
            if 0 < len(value) <= 100 and re.fullmatch(r"[A-Za-z0-9 _./:-]+", value):
                detail[label] = value
    return detail


def probe(client, event_id, division_id=None, inactive=False):
    """Inspect one record/page per endpoint without writing the corpus."""
    if type(event_id) is not int or event_id <= 0:
        raise ValueError("event_id must be a positive integer")
    if division_id is not None and (type(division_id) is not int or division_id <= 0):
        raise ValueError("division_id must be a positive integer")

    def one_page(path, envelope, params):
        diagnostics = []
        def capture_error(error):
            diagnostics.append(_safe_api_error(error, client.credentials()))
        query = dict(params)
        if envelope is not None:
            query.update({"page": 1, "pagesize": 1})
        try:
            body = client.get(path, query, retries=0, on_http_error=capture_error)
        except APIError as error:
            message = f"{error} on {path}"
            if diagnostics:
                message += "; " + json.dumps(diagnostics[-1], ensure_ascii=True)
            raise APIError(message, error.code, path) from error
        if envelope is not None:
            return response_page(body, envelope, path)
        if body.get("Error") is not None:
            raise APIError("Exposure single-resource response contains an error", path=path)
        return body

    event_body = one_page("/api/v1/events", None, {
        "id": event_id, "inactive": "true" if inactive else "false"})
    event = event_body.get("Event")
    if (not isinstance(event, dict) or not str(event.get("Id", "")).isdigit()
            or int(event["Id"]) != event_id):
        raise APIError("event detail did not return the requested event")
    game_page = one_page("/api/v1/games", "Games", {"eventid": event_id})
    games = game_page["Results"]
    if games and not isinstance(games[0], dict):
        raise APIError("Exposure game result is not an object")
    game = games[0] if games else {}
    team = game.get("HomeTeam") if isinstance(game, dict) else {}
    if division_id is not None:
        body = one_page("/api/v1/divisions", None, {"id": division_id})
        division = body.get("Division")
        parent = division.get("Event") if isinstance(division, dict) else None
        if (not isinstance(division, dict)
                or not str(division.get("Id", "")).isdigit()
                or int(division["Id"]) != division_id):
            raise APIError("division detail did not return the requested division")
        if (not isinstance(parent, dict) or not str(parent.get("Id", "")).isdigit()
                or int(parent["Id"]) != event_id):
            raise APIError("division detail does not belong to the requested event")
        divisions = [division]
    else:
        division_page = one_page("/api/v1/divisions", "Divisions", {"eventid": event_id})
        divisions, division = division_page["Results"], {}
        if divisions:
            if not isinstance(divisions[0], dict):
                raise APIError("Exposure division result is not an object")
            division = divisions[0]
    print(json.dumps({
        "event_id": event.get("Id"), "event_name": event.get("Name"),
        "event_fields": sorted(event),
        "division_count_on_first_page": len(divisions),
        "division_fields": sorted(division),
        "game_field_shapes": _field_shapes(game, [
            "Id", "Division", "Date", "DateFormatted", "Time", "StartTime",
            "Status", "GameStatus", "Type", "HideScores", "DayGroup",
            "HomeTeam", "AwayTeam", "HomeTeamScore", "AwayTeamScore",
            "HomeDivisionTeamId", "AwayDivisionTeamId",
            "HomeTeamName", "AwayTeamName", "HomeTeamSlug", "AwayTeamSlug",
            "HomeTeamScoreDisplay", "AwayTeamScoreDisplay"]),
        "team_fields": sorted(team) if isinstance(team, dict) else [],
        "game_page_totals": {key: game_page.get(key) for key in ("Page", "PageSize", "Total", "TotalRecords")},
    }, indent=2))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    configure = sub.add_parser("configure-keychain", help="enter credentials in a local prompt")
    configure.add_argument("--service", default=SERVICE)
    check = sub.add_parser("probe", help="inspect one public event without writing corpus files")
    check.add_argument("--event-id", type=int, required=True)
    check.add_argument("--division-id", type=int)
    check.add_argument("--inactive", action="store_true",
                       help="use the documented inactive-event detail parameter")
    args = parser.parse_args(argv)
    try:
        if args.command == "configure-keychain":
            key = getpass.getpass("Exposure API key (input hidden): ")
            secret = getpass.getpass("Exposure Secret Key (input hidden): ")
            store_keychain_credentials(Credentials(key, secret), args.service)
            print("Credentials stored in macOS Keychain. No project file was changed.")
        else:
            probe(ExposureClient(), args.event_id, args.division_id, args.inactive)
    except (APIError, CredentialError, ValueError) as error:
        parser.exit(1, str(error) + "\n")


if __name__ == "__main__":
    main()
