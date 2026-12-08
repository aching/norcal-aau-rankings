#!/usr/bin/env python3
"""
Batch scrape: discover NorCal basketball events on bracketteam.com, scrape
new events, and refresh cached events when result dates have elapsed.
Completed fixtures stay cached; unfinished results and empty events retry
on bounded schedules instead of being skipped forever.

Usage:
  python3 batch_scrape_bracketteam.py [out_dir]

Writes data/bt_<event_id>.json per event + progress to data/_batch_bt_progress.log

Note: bracketteam's search index only surfaces recent/upcoming events (as of
Oct 2026 the oldest basketball events are ~Aug 2026), so this is the
going-forward pipeline, not a backfill. History lives in exposureevents data.
"""
import json, sys, time, urllib.parse, urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scrape_bracketteam import (
    EventNotFound, api_get, unwrap, scrape_event, is_norcal,
)
from scrape_state import Progress, load as load_scrape_state, record, record_event
from storage import atomic_write_json

SPORT_BASKETBALL = 2
RESULT_RECHECK_DAYS = 7
EMPTY_RECHECK_DAYS = 14


def discover_events():
    events, page = [], 1
    while True:
        resp = unwrap(api_get("/advanced-events-search", {
            "page": page, "items_per_page": 100, "sport_id": SPORT_BASKETBALL,
            "show_all_tournaments": "true",
        }))
        results = resp.get("result", []) if isinstance(resp, dict) else []
        if not results:
            break
        events.extend(results)
        pages = resp.get("pages", [1])
        if page >= max(pages):
            break
        page += 1
        time.sleep(1.5)
    return events


def _iso_day(value):
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def bt_refresh_reason(event, out_path, today=None, events_ledger=None):
    """Return (refresh?, reason) from freshness evidence and terminal status.

    A newly elapsed result date earns an initial refresh. Still-unfinished
    games recheck weekly; empty events follow the ledger's 14-day recheck.
    Games explicitly marked unscheduled are not treated as missing results.
    """
    path = Path(out_path)
    today = _iso_day(today) if today else date.today()
    if events_ledger is None:
        events_ledger = load_scrape_state().get("events", {})
    event_id = event.get("id") or path.stem.removeprefix("bt_")
    ledger_entry = events_ledger.get(f"bt:{event_id}", {})
    if ledger_entry.get("status") == "gone":
        recheck = _iso_day(ledger_entry.get("next_retry"))
        if recheck is None or recheck > today:
            return False, f"gone; next recheck {ledger_entry.get('next_retry')}"
    if not path.exists():
        return True, "new event"
    try:
        with open(path, encoding="utf-8") as cached:
            payload = json.load(cached)
        if not isinstance(payload, dict):
            raise ValueError("event cache is not an object")
    except (OSError, ValueError, TypeError):
        return True, "unreadable cache"

    checked = _iso_day(payload.get("scraped_at"))
    if checked is None:
        checked = datetime.fromtimestamp(path.stat().st_mtime).date()
    end_day = _iso_day(event.get("end_date") or payload.get("end_date"))
    games = payload.get("games") or []

    if not games:
        if end_day is None:
            return False, "empty event; unknown end date"
        first_check = end_day + timedelta(days=1)
        if today >= first_check and checked < first_check:
            return True, "event ended after cached scrape"
        if today >= checked + timedelta(days=EMPTY_RECHECK_DAYS) and end_day < today:
            return True, "14-day empty-event recheck"
        return False, "empty event; recently checked"

    pending = [game for game in games
               if not game.get("unscheduled") and not game.get("has_result")]
    if not pending:
        return False, "no expected results outstanding"
    result_days = [_iso_day(game.get("date")) for game in pending]
    result_days = [day for day in result_days if day]
    latest_result_day = max(result_days, default=end_day)
    if latest_result_day is None:
        return False, "unknown result date"
    first_check = latest_result_day + timedelta(days=1)
    if today >= first_check and checked < first_check:
        return True, f"result date {latest_result_day} passed since cached scrape"
    if today >= checked + timedelta(days=RESULT_RECHECK_DAYS):
        return True, "7-day unfinished-results recheck"
    return False, "future games or results recently checked"


def bt_refresh_candidates(out_dir, discovered, today=None, events_ledger=None):
    """Merge live discovery with cached, still-in-scope events needing results.

    Completed BT events can disappear from advanced-events-search before their
    results arrive. Their cached metadata remains the bounded recovery path.
    Compare BT IDs as strings at the discovery/filesystem boundary, but keep
    integer IDs for the API, matching build_db's convention.
    """
    out_dir = Path(out_dir)
    if events_ledger is None:
        events_ledger = load_scrape_state().get("events", {})
    selected, by_id = [], {}
    for event in discovered:
        key = str(event["id"])
        if key in by_id:
            continue
        by_id[key] = event
        if is_norcal(event):
            selected.append(event)

    recovered = []
    for path in out_dir.glob("bt_*.json"):
        raw_id = path.stem.removeprefix("bt_")
        if not raw_id.isdigit() or str(int(raw_id)) in by_id:
            continue
        try:
            with open(path, encoding="utf-8") as cached:
                payload = json.load(cached)
            if not isinstance(payload, dict):
                raise ValueError("event cache is not an object")
        except (OSError, ValueError, TypeError):
            # A discovered unreadable file will be repaired in the main loop;
            # without discovery metadata, don't assume geographic scope.
            continue
        event_id = int(raw_id)
        event = dict(payload, id=event_id, event_id=event_id)
        if not is_norcal(event):
            continue
        if bt_refresh_reason(event, path, today, events_ledger)[0]:
            recovered.append(event)
    recovered.sort(key=lambda event: _iso_day(event.get("end_date")) or date.min,
                   reverse=True)
    return selected + recovered, len(recovered)


def main(out_dir="data", interactive=True):
    out_dir = Path(out_dir); out_dir.mkdir(parents=True, exist_ok=True)
    progress = out_dir / "_batch_bt_progress.log"

    def log(msg):
        line = f"[{time.strftime('%H:%M:%S')}] {msg}\n"
        with open(progress, "a") as f: f.write(line)
        print(line, end="", flush=True)

    events = discover_events()
    events_ledger = load_scrape_state().get("events", {})
    norcal, recovered = bt_refresh_candidates(
        out_dir, events, events_ledger=events_ledger)
    log(f"START — {len(events)} basketball events found, {len(norcal)} NorCal work items"
        + (f" ({recovered} recovered from cache)" if recovered else ""))
    started = time.strftime("%Y-%m-%dT%H:%M:%S")
    prog = Progress(len(norcal), label="BT backfill", interactive=interactive)
    done = skipped = failed = refreshed = gone = 0
    for i, e in enumerate(norcal, 1):
        eid = int(e["id"])
        out_path = out_dir / f"bt_{eid}.json"
        refresh, reason = bt_refresh_reason(e, out_path, events_ledger=events_ledger)
        existed = out_path.exists()
        if existed and not refresh:
            log(f"[{i}/{len(norcal)}] SKIP {eid} ({reason})")
            skipped += 1
            prog.tick(msg=f"SKIP {eid}")
            continue
        try:
            log(f"[{i}/{len(norcal)}] SCRAPE {eid} {e.get('event_name','?')[:45]:45} ({e.get('start_date','?')})"
                + (f" [refresh: {reason}]" if existed else ""))
            prog.render(f"SCRAPE {eid} {e.get('event_name','?')[:45]}")
            time.sleep(1.5)
            payload = scrape_event(eid)
            atomic_write_json(out_path, payload)
            log(f"[{i}/{len(norcal)}]   -> {len(payload['games'])} games, {len(payload['divisions'])} divisions")
            done += 1
            if existed:
                refreshed += 1
            prog.tick(msg=f"SCRAPE {eid}")
        except EventNotFound as ex:
            cached_games = []
            if existed:
                try:
                    with open(out_path, encoding="utf-8") as cached:
                        cached_games = json.load(cached).get("games") or []
                except (OSError, ValueError, TypeError, AttributeError):
                    pass
            events_ledger[f"bt:{eid}"] = record_event(
                "bt", eid, "gone", games=len(cached_games),
                name=e.get("event_name"), start=e.get("start_date"),
                detail="BT API Event not found; cached JSON retained")
            log(f"[{i}/{len(norcal)}] GONE {eid} ({ex}); 90-day recheck; previous JSON kept")
            gone += 1
            prog.tick(msg=f"GONE {eid}")
        except Exception as ex:
            log(f"[{i}/{len(norcal)}] FAIL  {eid} {ex}"
                + ("; previous JSON kept" if existed else ""))
            failed += 1
            prog.tick(failed=1, msg=f"FAIL {eid}")
    stats = {"found": len(events), "norcal": len(norcal),
             "scraped": done, "skipped": skipped, "failed": failed,
             "gone": gone, "refreshed": refreshed, "cached_recovered": recovered}
    prog.finish(f"scraped {done}, skipped {skipped}, failed {failed}, gone {gone}")
    log(f"DONE — scraped {done}, skipped {skipped}, failed {failed}, gone {gone}")
    record("bracketteam", "backfill", stats,
           status="ok" if not failed else "failed", started_at=started)
    return stats


if __name__ == "__main__":
    result = main(sys.argv[1] if len(sys.argv) > 1 else "data")
    if result["failed"]:
        sys.exit(1)
