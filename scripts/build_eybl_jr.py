#!/usr/bin/env python3
"""Build per-age 2026 Jr. EYBL West rankings from circuit games only."""
import csv
import datetime as dt
import json
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from build_site import CSS, all_pages_map
from html_utils import esc, external_link, safe_url
from team_display import summarize, team_displays
from jr_eybl_config import EVENT_IDS as JUNIOR_EYBL_EVENT_IDS

REPO = HERE.parent
DATA = REPO / "data"
DB = DATA / "aau.db"
OUT = REPO / "site" / "eybl-jr"
EVENT_IDS = JUNIOR_EYBL_EVENT_IDS
COHORTS = {
    "11u": ("11U / 5th Grade", "11u,5th", "5th"),
    "12u": ("12U / 6th Grade", "12u,6th", "6th"),
    "13u": ("13U / 7th Grade", "13u,7th", "7th"),
    "14u": ("14U / 8th Grade", "14u,8th", "8th"),
}

EXTRA_CSS = """
main{max-width:1500px;margin:auto}.intro,.method{color:var(--mut);line-height:1.6}
.coverage{display:flex;gap:12px;flex-wrap:wrap;margin:16px 0}.coverage span{padding:8px 12px;border:1px solid var(--line);border-radius:8px;background:#fff}
.board-tools{display:flex;align-items:center;gap:12px;margin:16px 0}.board-tools input{flex:1 1 240px;padding:10px 12px;border:1px solid var(--line);border-radius:8px;font-size:15px}
.board-tools span{color:var(--mut);font-size:14px}.table-wrap{overflow:auto}table.rankings{min-width:1050px}
table.rankings th{cursor:default;position:static}table.rankings td:nth-child(1),table.rankings td:nth-child(3),table.rankings td:nth-child(5),table.rankings td:nth-child(6){white-space:nowrap}
.source-list li{margin:5px 0}.method{margin:18px 0}.method summary{cursor:pointer;color:var(--fg);font-weight:600}
@media(max-width:700px){.board-tools{align-items:flex-start;flex-direction:column}.board-tools input{width:100%;flex:auto}.coverage{gap:8px}}
"""

SEARCH_JS = r"""(() => {
const input = document.getElementById('team-search');
const rows = [...document.querySelectorAll('#ranking-body tr')];
const count = document.getElementById('visible-count');
function render() {
  const q = input.value.trim().toLowerCase(); let shown = 0;
  rows.forEach(row => {
    const visible = !q || row.dataset.search.includes(q);
    row.hidden = !visible; if (visible) shown++;
  });
  count.textContent = `${shown} of ${rows.length} teams`;
}
input.addEventListener('input', render); render();
})();
"""


def ranking_command(cohort, db=DB):
    """Return a circuit-only, all-participant ranking invocation."""
    _title, level, _grade = COHORTS[cohort]
    return [
        sys.executable, str(HERE / "rank_teams.py"),
        "--db", str(db), "--level", level, "--last", "0",
        "--window-days", "0", "--active-days", "0", "--min-games", "1",
        "--event-ids", ",".join(EVENT_IDS), "--no-norcal-gate",
        "--include-bare", "--boys-only", "--no-decay", "--no-circuit-floor",
        # Participation premiums target the cross-event NorCal boards only.
        "--jr-eybl-weight", "1", "--jr-eybl-invite-weight", "1",
    ]


def parse_rankings(markdown, cohort):
    """Parse rank_teams Markdown into stable, JSON-serializable rows."""
    rows = []
    for line in markdown.splitlines():
        if re.match(r"^\| \d+ \|", line):
            # Only the fixed leading columns are delimited here. Any pipe in
            # the free-form Why text stays in that final column.
            rows.append([cell.strip() for cell in line.strip()[1:-1].split("|", 9)])
    parsed = []
    for cells in rows:
        if len(cells) != 10:
            raise ValueError(f"unexpected {cohort} ranking row: {cells!r}")
        team_id = cells[1].replace("🏆", "").strip()
        parsed.append({
            "rank": int(cells[0]), "cohort": cohort, "team_id": team_id,
            "score": float(cells[2]), "record": cells[3], "tier": cells[4],
            "sos": float(cells[5]), "vs_ranked": cells[6],
            "margin": cells[7], "latest": cells[8], "why": cells[9],
            "title_holder": "🏆" in cells[1],
        })
    if not parsed:
        raise RuntimeError(f"empty Jr. EYBL ranking for {cohort}")
    expected = list(range(1, len(parsed) + 1))
    if [row["rank"] for row in parsed] != expected:
        raise ValueError(f"non-sequential Jr. EYBL ranking for {cohort}")
    return parsed


def load_circuit_games(path=DATA / "circuits_2026_all.csv"):
    with Path(path).open() as handle:
        games = [row for row in csv.DictReader(handle)
                 if row["series"] == "Junior EYBL"
                 and row["event_id"] in EVENT_IDS]
    if not games:
        raise RuntimeError("no cached Jr. EYBL West games found")
    return games


def cohort_games(games, grade):
    pattern = re.compile(rf"\b{re.escape(grade)}\b", re.I)
    return [game for game in games
            if pattern.search(game["division"]) and game.get("gender") != "girls"]


def profile_links():
    links = {}
    for team_id, (cohort, filename) in all_pages_map().items():
        # Program-only identities are ambiguous across cohorts. Leave them
        # unlinked rather than guessing which age-group profile they mean.
        if team_id.startswith("prog:"):
            continue
        links.setdefault(cohort, {})[team_id] = f"../teams/{cohort}/{filename}"
    return links


def nav(active=""):
    items = [("../index.html", "NorCal Rankings", "norcal"),
             ("./", "Jr. EYBL West", "index")]
    items.extend((f"{cohort}.html", title.split(" Grade")[0], cohort)
                 for cohort, (title, _level, _grade) in COHORTS.items())
    items.append(("../circuits/", "Circuit Results", "circuits"))
    return '<nav class="tabs">' + "".join(
        f'<a href="{href}"{(" class=\"on\"" if key == active else "")}>{label}</a>'
        for href, label, key in items) + "</nav>"


def source_events(games):
    grouped = {}
    for game in games:
        key = (game["event_id"], game["event"], game["url"])
        entry = grouped.setdefault(key, {"games": 0, "finals": 0, "dates": []})
        entry["games"] += 1
        entry["finals"] += game["status"].lower() == "final"
        if game["date"]:
            entry["dates"].append(game["date"])
    result = []
    for (event_id, event, url), values in sorted(grouped.items()):
        title = event.split(" - Schedule - ")[0]
        result.append({"event_id": event_id, "event": title,
                       "url": safe_url(url), **values})
    return result


def methodology(games):
    finals = sum(game["status"].lower() == "final" for game in games)
    scheduled = len(games) - finals
    events = "".join(
        f'<li>{external_link(event["url"], event["event"])}: '
        f'{event["finals"]:,} final games</li>'
        for event in source_events(games))
    return f"""<details class="method" open><summary>Coverage &amp; methodology</summary>
<p>These are <strong>2026 Jr. EYBL West rankings, not nationwide rankings</strong>.
Every boys team with at least one final in the selected events is included in its age group;
there is no NorCal membership, recent-activity, or four-game minimum. Only these Jr. EYBL
results count—local tournaments and other circuits do not. Source archive: {len(games):,} rows,
{finals:,} finals across fifth through eighth grade. Another {scheduled:,} unscored
scheduled rows are retained without contributing to rankings.</p>
<p>The boards cover 11U/5th, 12U/6th, 13U/7th, and 14U/8th boys. Girls results remain
in the database and circuit archive, rather than being mixed into these boys boards.
The score uses the same opponent-adjusted form model as the NorCal boards. All selected games
are used with no recency decay. Thin samples remain visible and are discounted by n/(n+8);
championship and event-prestige credit are retained. Rank confidence is not a calibrated
placement probability. Team names resolve to existing NorCal profiles only where the identity
and age group match.</p><ul class="source-list">{events}</ul></details>"""


def render_board(cohort, rows, games, displays, links):
    title = COHORTS[cohort][0]
    cohort_links = links.get(cohort, {})
    body = []
    for row in rows:
        team_id = row["team_id"]
        display = (displays.get(team_id) or summarize(team_id, []))["label"]
        name = esc(display) + (' <span class="badge t">T</span>'
                              if row["title_holder"] else "")
        if team_id in cohort_links:
            name = f'<a href="{esc(cohort_links[team_id])}">{name}</a>'
        why = "".join(f"<li>{esc(item)}</li>" for item in row["why"].split(" // "))
        search = esc(" ".join((team_id, display,
                               (displays.get(team_id) or {}).get("search", ""))).lower())
        body.append(f"""<tr data-search="{search}"><td class="num">{row['rank']}</td>
<td class="team">{name}</td><td class="num">{row['score']:.3f}</td><td>{esc(row['record'])}</td>
<td>{row['sos']:.3f}</td><td>{esc(row['margin'])}</td><td>{esc(row['latest'])}</td>
<td>{esc(row['vs_ranked'])}</td><td><ul class="why">{why}</ul></td></tr>""")
    cohort_rows = cohort_games(games, COHORTS[cohort][2])
    finals = sum(game["status"].lower() == "final" for game in cohort_rows)
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="description" content="{esc(title)} 2026 Jr. EYBL West boys rankings from circuit games only">
<title>{esc(title)} Jr. EYBL West Rankings</title><style>{CSS}{EXTRA_CSS}</style></head>
<body><div class="wrap">{nav(cohort)}<main><header class="top"><h1>{esc(title)} Jr. EYBL West Rankings</h1>
<p>2026 boys circuit-only form · {len(rows)} teams · generated {dt.date.today().isoformat()}</p></header>
{methodology(games)}<div class="coverage"><span><strong>{len(rows)}</strong> ranked teams</span><span><strong>{finals:,}</strong> age-group finals</span><span>All final-game participants included</span></div>
<div class="board-tools"><input id="team-search" type="search" placeholder="Search team, club, coach, or alias" aria-label="Search Jr. EYBL teams"><span id="visible-count"></span></div>
<div class="table-wrap"><table class="rankings"><thead><tr><th>#</th><th>Team</th><th>Score</th><th>W-L</th><th>SOS</th><th>Margin</th><th>Latest</th><th>Head-to-head</th><th>Why</th></tr></thead>
<tbody id="ranking-body">{''.join(body)}</tbody></table></div>
<p class="intro"><a href="rankings.csv" download>Download all rankings CSV</a> · <a href="rankings.json" download>Download JSON</a> · <a href="../circuits/">Browse circuit game results</a></p>
</main></div><script>{SEARCH_JS}</script></body></html>"""


def export_site(rankings, games, out_dir=OUT, displays=None, links=None):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    displays = displays or {}
    links = links or {}
    all_rows = [row for cohort in COHORTS for row in rankings[cohort]]
    serializable = {"coverage": "2026 Jr. EYBL West", "event_ids": list(EVENT_IDS),
                    "generated": dt.date.today().isoformat(), "rankings": rankings}
    (out_dir / "rankings.json").write_text(
        json.dumps(serializable, ensure_ascii=False, indent=2) + "\n")
    fields = ["cohort", "rank", "team_id", "score", "record", "tier", "sos",
              "margin", "latest", "vs_ranked", "title_holder", "why"]
    with (out_dir / "rankings.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for row in all_rows:
            writer.writerow({field: row[field] for field in fields})

    cohort_levels = " / ".join(title.split(" / ")[0]
                               for title, _level, _grade in COHORTS.values())
    cards = []
    for cohort, (title, _level, _grade) in COHORTS.items():
        rows = rankings[cohort]
        first = rows[0]["team_id"]
        first_label = (displays.get(first) or summarize(first, []))["label"]
        (out_dir / f"{cohort}.html").write_text(
            render_board(cohort, rows, games, displays, links))
        cards.append(f'<a href="{cohort}.html"><h2>{esc(title)}</h2><p class="big">{len(rows)}</p>'
                     f'<p>West teams · #1 {esc(first_label)}</p></a>')
    finals = sum(game["status"].lower() == "final" for game in games)
    html = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="description" content="Per-age 2026 Jr. EYBL West boys rankings including every final-game participant"><title>2026 Jr. EYBL West Rankings</title>
<style>{CSS}{EXTRA_CSS}</style></head><body><div class="wrap">{nav('index')}<main><header class="top">
<h1>2026 Jr. EYBL West Rankings</h1><p>Separate {esc(cohort_levels)} boys boards · every eligible West participant · generated {dt.date.today().isoformat()}</p></header>
{methodology(games)}<div class="coverage"><span><strong>{len(all_rows)}</strong> age-group ranking entries</span><span><strong>{finals:,}</strong> source finals</span><span>No NorCal or activity gate</span></div>
<div class="cards">{''.join(cards)}</div><p class="intro"><a href="rankings.csv" download>Download all rankings CSV</a> · <a href="rankings.json" download>Download JSON</a></p>
</main></div></body></html>"""
    (out_dir / "index.html").write_text(html)
    print(f"Jr. EYBL West: {len(all_rows)} age-group entries -> {out_dir}")


def main():
    games = load_circuit_games()
    rankings = {}
    for cohort in COHORTS:
        result = subprocess.run(ranking_command(cohort), check=True,
                                stdout=subprocess.PIPE, text=True)
        rankings[cohort] = parse_rankings(result.stdout, cohort)
        print(f"{cohort}: {len(rankings[cohort])} Jr. EYBL West teams")
    con = sqlite3.connect(DB)
    try:
        displays = team_displays(con)
    finally:
        con.close()
    export_site(rankings, games, displays=displays, links=profile_links())


if __name__ == "__main__":
    main()
