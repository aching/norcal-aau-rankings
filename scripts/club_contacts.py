"""Verified official club websites and Instagram handles, keyed by club slug.

Contacts are curated in config/club_contacts.json; they are not inferred from
team names or organizer pages. Missing fields deliberately render as Unknown.
Each supplied link also records an evidence URL and an ISO verification date.
"""
import json
import re
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

from html_utils import safe_url

DATA_FILE = Path(__file__).resolve().parents[1] / "config" / "club_contacts.json"
HANDLE = re.compile(r"(?!@)[A-Za-z0-9._]{1,30}\Z")
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")
UNKNOWN_CONTACT = {
    "website": None,
    "instagram_handle": None,
    "website_source_url": None,
    "instagram_source_url": None,
    "verified_on": None,
}


def validate_contacts(payload):
    """Reject guessed, malformed, or unsupported club contact metadata."""
    if not isinstance(payload, dict):
        raise ValueError("club contacts must be a slug-keyed object")
    result = {}
    for slug, entry in payload.items():
        prefix = f"club contact {slug!r}"
        if not isinstance(slug, str) or not SLUG.fullmatch(slug):
            raise ValueError(f"{prefix}: invalid generated club slug")
        if not isinstance(entry, dict):
            raise ValueError(f"{prefix}: entry must be an object")
        website = entry.get("website")
        if website is not None and (not isinstance(website, str)
                                    or not safe_url(website)):
            raise ValueError(f"{prefix}: website must be an HTTP(S) URL")
        handle = entry.get("instagram_handle")
        if handle is not None and (not isinstance(handle, str)
                                   or not HANDLE.fullmatch(handle)):
            raise ValueError(f"{prefix}: Instagram handle must exclude @ and URL parts")
        if not website and not handle:
            raise ValueError(f"{prefix}: entry needs at least one verified contact")
        date.fromisoformat(entry.get("verified_on", ""))
        for field, source_key in (("website", "website_source_url"),
                                  ("instagram_handle", "instagram_source_url")):
            if entry.get(field):
                source = entry.get(source_key)
                if not source or not safe_url(source):
                    raise ValueError(f"{prefix}: {field} needs an HTTP(S) evidence URL")
        result[slug] = {**UNKNOWN_CONTACT, **entry}
    return result


def load_contacts(path=DATA_FILE):
    with open(path, encoding="utf-8") as source:
        return validate_contacts(json.load(source))


CONTACTS = load_contacts()


def contact_for(slug):
    return CONTACTS.get(slug, UNKNOWN_CONTACT)


def website_label(url):
    """Readable domain for a validated URL, with external_link as a safety gate."""
    return (urlparse(url).hostname or url).removeprefix("www.")


def instagram_url(handle):
    return f"https://www.instagram.com/{handle}/"
