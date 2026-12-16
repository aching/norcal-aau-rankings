# AGENTS.md — aau-basketball

## 1. Project overview

NorCal AAU basketball opponent-research project (spec owner: Avery). Goal per `PRD.md` (Draft v0.2): a web app where you type a Bay Area/NorCal team name and get tournament history, game results, season record, and program affiliation. The repo contains the ingestion pipeline and a generated static rankings site, backed by `data/aau.db` (SQLite). Next work is the full V1 web app.

## 2. Commands

No manifest, Makefile, or linters. CI is GitHub Pages deployment only. Tests use stdlib `unittest`; otherwise stdlib-only Python 3 — **no install step**. Run everything from the repo root (scripts use relative `data/` paths).

```bash
# Status/reporting only (no arguments is also status)
python3 scripts/refresh.py status                                    # last run vs last data per source
python3 scripts/refresh.py progress                                  # live progress (window + current item)
# Full refresh: EE and BT in parallel, then one watermark pass and database rebuild
python3 scripts/refresh.py run [--no-ee] [--no-bt] [--no-db] [--since=YYYY-MM-DD]
```
# Single-tournament scrapes (write data/<id>.json / data/bt_<id>.json / data/fb_<id>.json)
python3 scripts/scrape_tournament.py <tournament_id> <slug> [out_dir]   # exposureevents
# Target failed divisions and preserve every other saved division on retry
python3 scripts/scrape_tournament.py <tournament_id> <slug> data --division-ids=<comma_ids>
python3 scripts/scrape_bracketteam.py <event_id> [out_dir]              # bracketteam
python3 scripts/scrape_fastbreak.py <event_id> <slug> [out_dir] [--base-url URL]  # fastbreak

# Rebuild the database from all JSON (default: data/aau.db)
python3 scripts/build_db.py [db_path]

# Read-only database/backlog report (build_db also writes one after every success)
python3 scripts/db_update_report.py

# Regression tests (no network or corpus writes)
python3 -m unittest discover -s tests -v

# Refresh all five BOYS rankings and synchronize JSON/Markdown caches
# Website ranking runs explicitly use --boys-only: girls-only squads/divisions
# stay in the corpus but never enter boys ratings or generated boys profiles.
python3 scripts/build_reports.py --refresh --capture-release
# Refresh derived result/coverage/identity audits and evidence without editing raw provider JSON
python3 scripts/data_quality.py
python3 scripts/build_ranking_evidence.py
python3 scripts/build_quality_site.py
python3 scripts/build_site.py
# Also refresh dependent organizer/club pages after identity or ranking changes
python3 scripts/build_organizers.py
python3 scripts/build_clubs.py

# Rebuild the one-off 2026 circuit archive and website from cached data
python3 scripts/scrape_uaa.py --offline
python3 scripts/export_circuits_2026.py
python3 scripts/build_site.py  # refresh linked profile circuit supplements
python3 scripts/build_circuits_site.py
# Per-age Jr. EYBL West rankings (11U/12U/13U/14U as available; all final-game participants)
python3 scripts/build_eybl_jr.py

# One-off scouting report -> data/scout_257525.md
python3 scripts/scout.py
```

`refresh.py status` is the freshness dashboard: per source it shows **last run** (when each job ran) vs **last data** (newest tournament/game on disk). `batch_scrape.py` (EE backfill over a fixed events file) and `rescrape_empty.py` are legacy one-shots — prefer `refresh.py run` (legacy flag-only invocations still work). A global `data/_refresh.lock` rejects overlapping refreshes. EE and BT branches overlap, but their per-host request rules are unchanged; both branches must succeed before the DB rebuild starts. Stage timings are printed for benchmarking.

Freshness ledger: `data/scrape_state.json` is the source of truth (mirrored into the DB's `scrape_runs` + `scrape_content` tables by `build_db.py`). Every batch/discovery script records its run via `scripts/scrape_state.py:record()`. All ledger mutations use one `data/scrape_state.lock` transaction lock plus durable atomic replacement; source JSON is also written atomically. The DB's processed-event sweep uses one batched ledger transaction, not hundreds of file rewrites. Do not bypass these guards when adding pipeline concurrency. Parallel progress output is append-only to avoid competing carriage-return terminal displays.

Verify scraper changes by re-running a single-tournament scrape and inspecting the JSON.

Scraping etiquette (PRD §6): 1 concurrent request, ≥2s EE / ≥1.5s BT delay, honest UA `AAU-Basketball-Aggregator/0.1 (avery@aptoslabs.com)`, exponential backoff on 429/5xx (30s x 2^attempt, max 3 retries per division, then slow to 2x delay -- see `scrape_tournament.py`), throttle cooldown (30m recorded in `scrape_state.json` `throttle` section; entry points wait it out via `throttled_since()`), stop on IP block/takedown. Never store games with `HideScores: true` (filtered at load). BT auth: public app key in `scrape_bracketteam.py:API_KEY` (embedded in their JS bundle), sent as `X-Authorization`; robots.txt is fully open. FastBreak uses public server-rendered HTML (no API key): one request at a time and >=1.5s delay, with tenant host override via `scrape_fastbreak.py --base-url`. Upcoming schedule rows are kept separate from rankings/results. Circuit events (Jr. EYBL, 3SSB/3Stripes, UA) carry the prestige multiplier when scraped — most are SoCal-based but NorCal teams travel; camps/tryouts have no bracket games, skip those.

## 3. Architecture & code layout

Pipeline: **discovery → scrape → JSON corpus → SQLite → generated static site**. No server app layer.

- `PRD.md` — the spec: scope (NorCal, 7U–17U/grade/HS, boys+girls), data model, scraping ground rules, Appendices B–D with reverse-engineered exposureevents API findings. Read before touching scrapers.
- `scripts/refresh.py` — orchestrator: EE discovery/scrape and BT discovery/scrape run in two thread branches, join at a barrier, compute each content watermark once, then `build_db.py`. A held refresh lock prevents duplicate runs.
- `scripts/storage.py` — stdlib file locks (thread + `fcntl`) and sibling-tempfile JSON writes with `os.replace`; used by the refresh lock, ledger, discovery snapshots, and EE/BT tournament files.
- `scripts/list_events.py` — pages the CA events listing (`/youth-basketball-events/california`), extracts `X-Exposure-Token` from page HTML, POSTs paged JSON → `events_ca*.json`.
- `scripts/scrape_tournament.py` — EE core: GETs `{BASE}/{tid}/{slug}/schedule`, regex-extracts embedded `divisions: [...]` JS, POSTs per-division to `/eventgames` XHR, stamps games with `_division_id/_division_name/_day_group` → `<tid>.json`.
- `scripts/scrape_bracketteam.py` + `batch_scrape_bracketteam.py` — BT side: paged `advanced-events-search` (sport_id=2) filtered by `is_norcal()`, then per-division `get-division-schedule` → `bt_<eid>.json`. Refresh **must not** skip an event merely because JSON exists or the ledger says processed. `bt_refresh_candidates()` restores eligible cached events that leave the BT index; `bt_refresh_reason()` uses the latest unfinished game date for one initial result refresh, weekly unfinished-game rechecks, and 14-day empty-event rechecks. It normalizes IDs as strings at file/discovery boundaries and integers for the API. Completed fixtures and future games stay cached; failed/partial/API-error responses abort the write and preserve the previous JSON, and genuine BT failures block the database rebuild. Explicit BT `Event not found` is `gone` with a 90-day recheck (nonfatal); the database import records `processed_at` without erasing its `gone` status or next retry. BT discovery omits many completed events, so cached recovery is required; longer history still lives mainly in EE.
- `scripts/build_db.py` — loads `data/[0-9]*.json` → `ee_*` tables, `data/bt_*.json` → `bt_*` tables, ledger → `scrape_runs`/`scrape_content`, and resolves every (raw name, division) pair → `team_names`/`teams` via `team_identity.py`. BT winners derived from scores (`H`/`A`/NULL); forfeits/sets stored as-is.
- `scripts/db_update_report.py` — run automatically after each successful DB replacement (and standalone read-only): writes `data/db_reports/latest.md`, `latest.json`, and append-only `history.jsonl`. Reports source events/games/teams and the latest game/result per source (with source-specific date normalization and JSON artifact timestamps), explicit versus unclassified game statuses, NorCal outstanding and yearly historical backlog, and file/ledger discrepancies. Report failures warn but never invalidate a committed DB replacement.
- Rank confidence (user-requested Nov 2026): `scripts/rank_confidence.py` rates the **active ranked sample**, not all-time history or rank correctness. Low = <6 active games or <50% modeled-opponent coverage; High = >=12 active games, >=80% coverage, and a game within 30 days; otherwise Medium. `rank_teams.py --dump-games` exports the evidence only (no score changes), and `build_site.py` renders the grade + reasons in Why #. Do not present it as a calibrated placement probability.
- Canonical team presentation (user-requested Dec 2026): `team_display.summarize()` presents **Club → Team → Subteam** for every team, filling a missing display role from its stable canonical ID and collapsing repeated role values after raw-alias reconciliation. Example: BMG Prospects = club BMG + team Prospects + no subteam, even if `Silicon Soldiers - Prospects` supplied a subteam-style alias. Genuine distinct subteams remain; source aliases/variations stay visible. This is presentation only and never edits `team_id`, cohort membership, games, or raw classifications.
- Team-profile aliases (user-requested Nov 2026): `scripts/profile_aliases.py` groups distinct raw source names by canonical `team_id` (preserving cohort/gender), dedupes/sorts, and escapes them. `build_site.py` loads that map once and renders a collapsed **Known aliases (N)** block only for multi-name profiles; do not group aliases by club/program or across cohorts.
- Team home locations (user-requested Dec 2026): `scripts/team_locations.py` + curated `config/team_locations.json` supply home city/state by exact canonical team ID, with evidence URLs, verification date, and explicit NorCal eligibility only after research. Unverified homes render **Unknown** on all five boys boards, unranked lists, and team profiles via `build_site.py`; never substitute an event city. Verified `norcal: false` entries are ranking-membership exclusions, not score penalties. NoCo Elite 2030 is Windsor, CO (official Hudl club profile + MADE Hoops exact-team corroboration), not NorCal Elite/NCE or Bay Area. Event 256656 (West Winter Circuit, Seal Beach) is out-of-region but not a vetted shoe-circuit tier/floor; Events 271003 (West Coast Preview, Seal Beach) and 271015 (West Coast Shootout, Thousand Oaks) are also nonlocal. A verified region can coexist with `city: null` and renders `(city unknown)` rather than guessing. Stack Days 14U Marshall is Orange County/Southern California from its official site and founder Sean Marshall Sr.'s bio; exclude only that canonical team ID unless other registrations are researched.
- Club contact links (user-requested Dec 2026): curated `config/club_contacts.json` + `scripts/club_contacts.py` attach verified official websites and Instagram handles by exact generated club slug, not inferred names. `build_clubs.py` adds both fields for every ranked-club index row and profile, with link-specific evidence and verification dates on profiles. Unverified fields render **Unknown** independently; an official program website may source its own outgoing Instagram link. The initial researched Lakeshow/Team Esface links must not be extended to other clubs without verification.
- Team identity (`scripts/team_identity.py`): `normalize()` (deterministic: strip `#N` ranks, unify separators, extract age/grade/gender) + `OVERRIDES` (prefix+grade) + `EXACT_TEAM_OVERRIDES` (literal whole-label aliases, normalized case/punctuation/whitespace, with age/grade guard) (curated: TM Falcons/Griffins aliases, Cali Gold ranks, Tarheels colors) + `SUCCESSORS` (grade-up links: `tm:falcons`→`tm:falcons-14u`, `tm:griffins`→`tm:griffins-12u`) + level-split (bare names resolve per-division age: 14U Gold Fury ≠ 10U Fury). Query pattern: join `ee_games`/`bt_games` → `team_names` on `(raw_name, division_hint)`, filter by `team_id`. `bare`-confidence rows are ambiguous program labels — never merge across divisions.
- `data/` — the corpus: one JSON per tournament/event, `events_ca*.json` snapshots, `scrape_state.json`, logs, `aau.db`. Empty `divisions: []`/`games: []` means unpublished schedule — valid empty state, not an error.
- `scripts/scout.py` — single-use report for the May 30–31 2026 invitational. **Not generic tooling**: tournament id, rosters, opponent regexes, division filters all hardcoded. Its `data/[0-9]*.json` glob intentionally skips `events_*.json`.
- `scripts/rank_teams.py` — generic form ranking: per-game credit scaled by opponent strength (win: tier x decay x margin x (0.25+0.75xopp); loss: tier x decay x margin x 0.25xopp), iterated 15 rounds; tier weights nat 1.0 / up .85 / gold .75 / open .5 / silver .5 / bronze .25, decay full <90d to 0 at 1yr; margin is a log curve capped at 25 (squeaker ~0.85x, median ~1.0x, 20pts ~1.15x; close losses keep consolation, `--no-margin` disables); opponents with <9 games contribute no opp strength (ghosts); ranked-win gate: only prelim top-10 confer transitive credit (`--ranked-win-top 0` disables); direct-win H2H position overrides are **local only** (score gap <=0.01 and at most 2 places, `--h2h-band 0` disables), ordinary swaps remain bounded except for the separate post-floor correction (user-approved Dec 2026): when a participation floor actually places a team above an opponent it had a lower pre-floor score than, verified immediately after floors and before any H2H, the strict fresh same-level H2H series winner is placed ahead regardless of the ordinary band/distance, using the full common fresh window rather than independently truncated --last form slices, without changing scores, ordinary order where not required, or unrelated slots; split series don't flip, `--h2h-band 0` disables both correction passes, and floor overrides stay visible in Why/score evidence; NorCal membership gate: circuit-only (SoCal) + house-league teams don't rank (`--no-norcal-gate` disables); published scores shrink by n/(n+8) sample-size prior (`--shrink-k 0` disables). Prints sos + vs-ranked/unranked H2H columns. `--no-sos` recovers pure form. Optional tournament-city radius (`--region/--miles`). Backs the `rank-teams` skill (`.claude/skills/rank-teams/SKILL.md`). Region filters by *tournament city*, never team hometown (corpus has no hometowns). Default form window: 365 days (`--window-days 180` restores the former window). Verified shoe-circuit events use national tier by default; `--no-circuit-tier` keeps division-label tiers. Jr. EYBL Open adds a 1.25x national-result premium and a full-window participation floor halfway between the best literal-silver/gold scores; invite divisions add 1.75x and a floor halfway from the Open floor toward best gold (Dec 2026 user preference), without ever lowering the silver fallback. Sessions 257749/257751 are Open at the event level, while winter event 279569 distinguishes invite/Open by division label. Eligibility is checked before the `--last` form slice, without moving games between age cohorts. Exact-cohort Jr. EYBL participants with non-circuit regular-season evidence bypass the 60-day activity cutoff by default (`--no-jr-eybl-season-entry` disables), while keeping the four-game requirement and evaluating the ordinary last-15 NorCal gate unchanged. `--jr-eybl-weight 1 --jr-eybl-invite-weight 1` plus `silver` for both Jr. EYBL floor options restores national-only results with the silver fallback; `--jr-eybl-invite-weight 1.25 --jr-eybl-invite-floor gold-midpoint` restores the former uniform Jr. EYBL treatment. The dedicated `build_eybl_jr.py` boards use base national results and no participation floor.

Jr. EYBL source coverage: the curated West sources are shared through `scripts/jr_eybl_config.py` (sessions 257749/257751, finals 261349, winter league 279569). `export_circuits_2026.py:load_winter_league()` adapts winter EE JSON into the circuit archive; preserve scheduled/future rows separately from finals and never mix girls into boys boards. Newer winter coverage adds the 11U/5th board to `build_eybl_jr.py`. `rank_teams.py:NORCAL_TEAM_OVERRIDES` allows membership on qualifying Jr. EYBL results only for the exact approved squad `oakland soldiers navy:8th` (event 279569 / divisionteamid 5622844); it is not an identity merge, automatic NorCal membership for other squads, extra score multiplier, or guaranteed rank placement.

Key invariants: `divisionteamid` is the durable per-team-per-tournament key (PRD App. C) — use it, not the team slug (tier inconsistently encoded). Never derive division/tier from slugs; parse the division string. Team names are noisy (`Program – Coach – AgeU`); regex matching needs an age-division filter or cohorts collide (see `DIV_*` in `scout.py`).

**ID-type convention (hardened Nov 2026 after a silent-drop bug):** EE `tournament_id` may be int or str on disk depending on scraper vintage (`scrape_tournament.py` now writes int; older files vary). BT `event_id` is int; FB ids are `fb`-prefixed strings (separate namespace, no collision with EE/BT numerics). Rule: **normalize at the boundary, never compare raw JSON ids.** `rank_teams.games_for_team` guarantees `g[4]` is str (ID INVARIANT); `build_db` coerces (`str()` EE/FB, `int()` BT); site builders (`build_organizers`, `compute_org_strength`) coerce to int at load. New loaders/comparisons must do the same -- an un-normalized int-vs-str dict lookup fails silently and drops data with no error.

## 4. Tech stack & key dependencies

Python 3 stdlib only (`urllib` + `http.cookiejar`; the `/eventgames` XHR spike made the PRD's suggested Playwright unnecessary). Sources: `basketball.exposureevents.com` (HTML + JSON XHR) and `bracketteam.com` (public JSON API, Angular SPA with empty HTML shell). Store: flat JSON (immutable cache per PRD) + SQLite (`data/aau.db`, rebuilt from scratch by `build_db.py`). No framework yet.

## 5. Conventions & gotchas

- Division names vary **per tournament** — normalize all three: `11u - Boys (Pink)` vs `Boys - 13U/7th Grade - 2031` (trailing number = grad year, strip it) vs `13U/7th Grade Gold` (PRD App. B). Case-insensitive; `(Color)`, trailing `Color`, `/Color` suffixes are equivalent tiers.
- `list_events.py` / `scrape_tournament.py` regex-scrape `tokenValue` / `divisions: [...]` out of HTML — both break silently on site re-renders; check raw responses first when they return nothing.
- `scout.py` derives W/L from `*IsWinner` + `Status == "Final"`; forfeit scores like `F-W` are strings (try/except) — keep that pattern.
- `research/` is an empty placeholder. Scraped JSON is the corpus — don't hand-edit; re-scrape.
- EE re-scrapes are cheap but pointless for schedule-less tournaments: the Oct 29 `rescrape-empty` run filled 0/199 (3 HTTP 410s). Check `scrape_state.json` before re-running bulk jobs.
