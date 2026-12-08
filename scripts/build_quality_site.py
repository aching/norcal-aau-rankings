#!/usr/bin/env python3
"""Build static, read-only corpus-quality and identity-review pages."""
import argparse
import json
import shlex
from collections import defaultdict
from pathlib import Path

from html_utils import esc, external_link

ROOT = Path(__file__).resolve().parent.parent
CSS = """
body{font:14px -apple-system,system-ui,sans-serif;margin:0;background:#fafafa;color:#1c232b}
.wrap{max-width:1220px;margin:auto;padding:24px 15px 60px}a{color:#0756b3}h1{font-size:27px}
h2{font-size:20px;margin-top:28px}.note{color:#586575;line-height:1.5;background:#fff;
border:1px solid #dee4ea;border-radius:9px;padding:12px 16px}.cards{display:flex;gap:12px;flex-wrap:wrap}
.card{background:#fff;border:1px solid #dee4ea;border-radius:9px;padding:14px;min-width:130px}
.card strong{font-size:25px;display:block}table{border-collapse:collapse;width:100%;background:#fff;font-size:12.5px}
td,th{border-bottom:1px solid #e1e5ea;text-align:left;vertical-align:top;padding:8px}
tr:hover{background:#f5f9ff}code,pre{word-break:break-word;white-space:pre-wrap}details{margin:14px 0}
summary{cursor:pointer;font-weight:600}.decision{background:#eef7ee;padding:7px}nav a{margin-right:13px}
.warning{border-left:4px solid #c17d10}.omit{color:#6a7380}
"""


def layout(title, body, active="data-quality"):
    links = [("index.html", "Rankings"), ("data-quality.html", "Data quality"),
             ("identity-review.html", "Identity review"), ("ranking-evidence.html", "Evidence"),
             ("ranking-releases.html", "Releases")]
    nav = " ".join(f'<a href="{url}"{current}>{esc(label)}</a>'
                   for url, label in links
                   for current in (' aria-current="page"' if url.startswith(active) else "",))
    return ("<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            f"<title>{esc(title)}</title><style>{CSS}</style></head><body><main class=\"wrap\">"
            f"<nav>{nav}</nav><h1>{esc(title)}</h1>{body}</main></body></html>")


def table(headers, rows):
    return ("<table><thead><tr>" + "".join(f"<th>{esc(h)}</th>" for h in headers) +
            "</tr></thead><tbody>" + "".join(
                "<tr>" + "".join(
                    "<td>" + (external_link(cell, "source evidence")
                              if isinstance(cell, str) and cell.startswith(("http://", "https://"))
                              else esc(cell if cell is not None else "—")) + "</td>"
                    for cell in row) + "</tr>"
                for row in rows) + "</tbody></table>")


def _read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def overview_page(report, evidence_available=False):
    summary = report["summary"]
    cards = [("Result exclusions", summary["excluded_games"]),
             ("Exact duplicate exclusions", summary["deduplicated_game_records"]),
             ("Events without game rows", sum(summary["empty_events"].values())),
             ("Identity candidates", sum(summary["identity_candidates"].values()))]
    body = ('<p class="note">Audited derived records only. Raw provider JSON and raw game rows are unchanged. '
            'Outcome exclusions have no reliable winner evidence. Exact duplicate links require both resolved teams, '
            'the same date, oriented scores and winner, with one eligible game per provider. '
            'Ambiguous matches and identities are not automatically merged.</p><div class="cards">'
            + "".join(f'<div class="card"><strong>{number:,}</strong>{esc(label)}</div>'
                      for label, number in cards) + "</div>")
    body += ("<h2>Result evidence</h2>" + table(["Category", "Records"], summary["quality_findings"].items()))
    if summary["quality_findings"]:
        body += "<h3>Reviewable result findings (first 250)</h3>" + table(
            ["Source", "Event", "Game", "Category", "Excluded", "Reason"],
            ((row["source"], row["event_id"], row["game_id"], row["category"],
              "yes" if row["rank_exclude"] else "review only", row["reason"])
             for row in report["quality_findings"][:250]))
    body += ("<h2>Source-event coverage</h2>"
             '<p class="note">These are observed states, not proof that an event was completed with zero games. '
             'An old "upcoming at scrape" label indicates what the source showed at its last observation and may need a fresh check.</p>')
    body += table(["Observed category", "Events"], summary["empty_events"].items())
    rows = [row for row in report["coverage"] if not row["games"]]
    if rows:
        body += "<h3>Events without rows (first 200)</h3>" + table(
            ["Source", "Event", "Title", "Start", "Divisions", "Category", "Next action"],
            [(row["source"], row["event_id"], row["title"], row["start_date"],
              row["divisions"], row["category"], row["next_action"]) for row in rows[:200]])
    body += "<h2>Prioritized historical scrape queue</h2>"
    body += table(["#", "Event", "Name", "Start", "Attempts", "Command"],
                  [(row["priority"], row["event_id"], row["name"], row["start"], row["attempts"],
                    row["command"] or "Refresh discovery to obtain a source slug")
                   for row in report["scrape_queue"][:25]])
    body += ("<h2>Companion reports</h2><p>" +
             ('<a href="ranking-evidence.html">Championship and prestige evidence</a>'
              if evidence_available else "Ranking evidence report not built yet") +
             " &middot; <a href=\"ranking_evaluation.md\">Walk-forward evaluation report</a> (when built) &middot; "
             '<a href="ranking-releases.html">Release regression report</a> (when built).</p>')
    return layout("Corpus & ranking data quality", body)


def identity_page(report, config_path):
    rows = report["identity_candidates"]
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["kind"]].append(row)
    try:
        recorded = _read(config_path).get("decisions", [])
    except FileNotFoundError:
        recorded = []
    body = ('<p class="note">Candidates are evidence for a person to review, not recommended automatic merges. '
            'Approval applies only to a complete raw name and division, and validates gender and age/grade boundaries. '
            'A target must already exist. Rebuild the database, rankings and site after any explicit approval.</p>'
            '<p class="note"><strong>CLI workflow:</strong><br>'
            '<code>python3 scripts/review_identity.py list</code><br>'
            '<code>python3 scripts/review_identity.py show ID</code><br>'
            '<code>python3 scripts/review_identity.py approve ID [--raw-name LABEL] '
            '--target-team-id "club:14u" --reviewer NAME --evidence "https://…" '
            '--note "Specific evidence for this squad"</code></p>')
    for kind in sorted(grouped):
        values = grouped[kind]
        body += f'<details id="{esc(kind)}"><summary>{esc(kind)} ({len(values):,} candidates)</summary>'
        body += '<p class="note">This report shows up to 250 candidates per kind for readability. The complete derived set is in data/quality_reports/latest.json.</p>'
        for row in values[:250]:
            decision = next((item for item in recorded if item.get("candidate_id") == row["candidate_id"]
                             and item.get("raw_name") == row["raw_name"]), None)
            body += table(["Candidate", "Raw source name", "Division", "Current team"], [[
                row["candidate_id"], row["raw_name"], row["division_hint"], row["team_id"]]])
            evidence = row["evidence"]
            body += ('<details><summary>Evidence and instructions</summary>'
                     f'<pre>{esc(json.dumps(evidence, indent=2, sort_keys=True))}</pre>'
                     f'<code>python3 scripts/review_identity.py show {esc(row["candidate_id"])}'
                     + (f' --raw-name {shlex.quote(row["raw_name"])}' if row["kind"] == "registration_identity_conflict" else "")
                     + '</code></details>')
            if decision:
                sources = " ".join(external_link(url, "evidence") for url in decision.get("evidence", []))
                body += (f'<p class="decision">{esc(decision.get("status"))}: '
                         f'{esc(decision.get("target_team_id") or "no merge")}; '
                         f'{esc(decision.get("reviewed_by"))}, {esc(decision.get("reviewed_at"))}; '
                         f'{esc(decision.get("note"))} {sources}</p>')
        if len(values) > 250:
            body += f'<p class="omit">{len(values)-250} more candidates are in the JSON report.</p>'
        body += "</details>"
    if not grouped:
        body += '<p class="note">No identity candidates in this report.</p>'
    return layout("Team identity review workbench", body, active="identity-review")


def evidence_page(report):
    body = ('<p class="note">Inferred titles and prestige labels are not independent verification. '
            'Source links support a reviewer; explicit overrides live in config/ranking_evidence.json '
            'and are scoped by provider, event and division.</p>')
    rows = report.get("events", [])
    body += "<h2>Prestige event classification</h2>"
    body += table(["Event", "Name", "Status", "Prestige used", "Evidence", "Basis"],
                  [(row.get("event_id"), row.get("name"), row.get("status"),
                    row.get("include"), row.get("evidence_url"), row.get("basis")) for row in rows])
    body += "<h2>Championship candidates (first 250)</h2>"
    body += table(["Event", "Division", "Team", "Role", "Final game", "Status", "Used", "Evidence", "Basis"],
                  [(row.get("event_id"), row.get("division"), row.get("team_id"), row.get("role"),
                    row.get("final_game_id"), row.get("status"), row.get("used_in_ranking"),
                    row.get("evidence_url"), row.get("basis"))
                   for row in report.get("titles", [])[:250]])
    if len(report.get("titles", [])) > 250:
        body += f'<p class="omit">{len(report["titles"])-250} more title records are in the JSON report.</p>'
    return layout("Championship & prestige evidence", body, active="ranking-evidence")


def build_quality_pages(report_path, out_dir, evidence_path=None, config_path=None):
    report = _read(report_path)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    evidence_available = bool(evidence_path and Path(evidence_path).exists())
    written = []
    for name, content in (
        ("data-quality.html", overview_page(report, evidence_available)),
        ("identity-review.html", identity_page(
            report, config_path or ROOT / "config/identity_review.json")),
    ):
        target = out_dir / name
        target.write_text(content, encoding="utf-8")
        written.append(target)
    if evidence_available:
        target = out_dir / "ranking-evidence.html"
        target.write_text(evidence_page(_read(evidence_path)), encoding="utf-8")
        written.append(target)
    return written


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", default=str(ROOT / "data/quality_reports/latest.json"))
    parser.add_argument("--evidence", default=str(ROOT / "data/quality_reports/ranking_evidence.json"))
    parser.add_argument("--config", default=str(ROOT / "config/identity_review.json"))
    parser.add_argument("--out", default=str(ROOT / "site"))
    args = parser.parse_args(argv)
    for path in build_quality_pages(args.report, args.out, args.evidence, args.config):
        print(path)
    evaluation = ROOT / "data/quality_reports/ranking_evaluation.md"
    destination = Path(args.out) / "ranking_evaluation.md"
    if evaluation.exists() and evaluation.resolve() != destination.resolve():
        destination.write_bytes(evaluation.read_bytes())
        print(destination)


if __name__ == "__main__":
    main()
