#!/usr/bin/env python3
"""Static, escaped HTML for cohort-scoped historical team comparisons."""
import posixpath

from html_utils import esc, external_link
from team_analytics import (CorpusIndex, best_wins, comparison, rank_history,
                            rematches, season_archives)


def _number(value, places=1, sign=""):
    if value is None:
        return "—"
    return f"{value:{sign}.{places}f}"


def _score(value):
    if value is None:
        return "—"
    return f"{value:.3f}"


def team_link(team_id, cohort, page_of, displays):
    label = (displays or {}).get(team_id, {}).get("label", team_id)
    target = (page_of or {}).get(team_id)
    if not target:
        return esc(label)
    href = posixpath.relpath(target, start=f"teams/{cohort}")
    return f'<a href="{esc(href)}">{esc(label)}</a>'


def _record_html(record):
    return (f'{esc(record["record"])} <span class="why-note">'
            f'({record["games"]} games)</span>')


def _movement(history):
    change = history.get("movement")
    if not change:
        return "No prior reconstructed board is available."
    previous = change["previous_as_of"]
    if change["rank_delta"] is not None:
        count = change["rank_delta"]
        direction = ("unchanged" if count == 0 else
                     f"improved {count} places" if count > 0 else
                     f"declined {abs(count)} places")
    else:
        direction = "Entered the ranked list (earlier team not listed)" if change["previous_rank"] is None else "Left current ranked list"
    return f"Since {esc(previous)}: {esc(direction)}; absence is not treated as rank zero."


def stats_table(values):
    headers = ("Season", "Record", "Average margin", "Numeric-score games")
    rows = []
    for row in values["seasons"]:
        rows.append("<tr>" + "".join((
            f'<td>{esc(row["season"])}</td>',
            f'<td>{esc(row["record"])}</td>',
            f'<td>{esc(_number(row["margin"], sign="+"))}</td>',
            f'<td>{row["numeric_games"]} / {row["games"]}</td>')) + "</tr>")
    if not rows:
        return "<p>No scored games with a valid season date.</p>"
    return ('<div class="table-scroll"><table><thead><tr>' +
            "".join(f'<th>{header}</th>' for header in headers) +
            '</tr></thead><tbody>' + "".join(rows) +
            "</tbody></table></div>")


def history_table(history):
    points = history.get("points") or []
    if not points:
        return f'<p>{esc(history.get("note") or "History unavailable.")}</p>'
    rows = [f"<tr><td>{row['as_of']}</td><td>#{row['rank']}</td>"
            f"<td>{esc(_score(row['score']))}</td>"
            f"<td>{esc(_score(row['sos']))}</td></tr>"
            if row["rank"] is not None else
            f"<tr><td>{row['as_of']}</td><td>Not in ranked list</td>"
            f"<td>—</td><td>—</td></tr>"
            for row in points]
    return ('<h3>Rank movement &amp; schedule strength</h3>'
            f'<p>{_movement(history)}</p>'
            '<div class="table-scroll"><table><thead><tr><th>As of</th><th>Rank</th>'
            '<th>Composite score</th><th>Mean opponent score (SOS)</th></tr></thead>'
            '<tbody>' + "".join(rows) + '</tbody></table></div>'
            f'<p class="why-note">{esc(history["note"])}</p>')


def best_wins_html(wins, cohort, page_of, displays):
    rows = []
    for item in wins["games"]:
        game = item.get("game") or {}
        date = item.get("date") or game.get("date") or ""
        score = game.get("score") or ""
        rank = item.get("opponent_rank")
        tag = f" · beat #{rank}" if rank else ""
        score_text = (f"{score}{tag}" if score else (f"Beat #{rank}" if rank else "Win"))
        evidence = external_link(game.get("event_url"), score_text or "Source game")
        value = ("composite points " + _score(item.get("points"))
                 if wins["basis"] == "final_iteration_composite_points" else
                 f"#{rank} opponent rank")
        opponent = team_link(item.get("opponent_id") or "", cohort, page_of, displays)
        if not item.get("opponent_id"):
            opponent = esc(item.get("opponent") or "Unknown opponent")
        rows.append(f"<tr><td>{esc(date)}</td><td>{opponent}</td>"
                    f"<td>{evidence}</td><td>{esc(value)}</td></tr>")
    if not rows:
        return ""
    return ('<h3>Best wins</h3><p class="why-note">Ranked by '
            + ("final-iteration per-game composite points; not win probabilities."
               if wins["basis"] == "final_iteration_composite_points" else
               "the opponent's board rank in this cohort.") +
            '</p><div class="table-scroll"><table><thead><tr><th>Date</th><th>Opponent</th>'
            '<th>Result</th><th>Basis</th></tr></thead><tbody>' + "".join(rows) +
            "</tbody></table></div>")


def rematches_html(rows, cohort, page_of, displays):
    if not rows:
        return ""
    items = []
    for row in rows:
        opponent = team_link(row["opponent_id"], cohort, page_of, displays)
        recent = "; ".join(f"{game['date']} {'W' if game['won'] else 'L'} {game['score']}"
                           for game in row["recent"])
        items.append(f"<li>{opponent}: {esc(row['record']['record'])}; "
                     f"{esc(recent)}</li>")
    return '<h3>Rematches</h3><ul>' + "".join(items) + '</ul>'


def comparisons_html(comparisons, team, cohort, page_of, displays, labels):
    sections = []
    for row in comparisons:
        opponent = row["opponent_id"]
        opponents = comparison_links = None
        head = team_link(opponent, cohort, page_of, displays)
        left = f'{esc(labels.get(team, team))}: {esc(row["head_to_head"]["record"])}'
        right = f'{esc(labels.get(opponent, opponent))}: {esc(row["other_head_to_head"]["record"])}'
        common = []
        for item in row["common_opponents"]:
            shared = team_link(item["opponent_id"], cohort, page_of, displays)
            common.append(f"<tr><td>{shared}</td>"
                          f"<td>{esc(item['team']['record'])}</td>"
                          f"<td>{esc(item['other']['record'])}</td></tr>")
        common_html = ('<table><thead><tr><th>Common opponent</th><th>Your record</th>'
                       '<th>Their record</th></tr></thead><tbody>' +
                       "".join(common) + "</tbody></table>" if common else
                       "<p>No resolved common opponents in this board's evidence.</p>")
        sections.append('<details><summary>' + head + '</summary>'
                        f'<p>{left}; {right}</p>{common_html}</details>')
    if not sections:
        return ""
    return ('<h3>Nearby-team matchup comparisons</h3>'
            '<p class="why-note">Historical head-to-head and common-opponent records only; '
            'no invented win probabilities. Nearby ranked teams are selected by rank distance.</p>'
            '<div class="table-scroll">' + "".join(sections) + '</div>')


def profile_analytics(team, row, index, ranks, cohort, page_of, displays,
                      gender="boys", history_root=None):
    """Compute one profile from the current board's explicit evidence."""
    logs = index.games.get(team, [])
    ranked_peers = sorted((tid for tid, rank in ranks.items() if tid != team),
                          key=lambda tid: (abs(ranks[tid] - int(row.get("rank") or 10000)), tid))
    peers = ranked_peers[:3]
    if not row.get("rank"):
        peers = []
        for game in logs:
            opponent = game["opponent_id"]
            if opponent in index.games and opponent != team and opponent not in peers:
                peers.append(opponent)
            if len(peers) == 3:
                break
    history_kwargs = {"history_root": history_root} if history_root is not None else {}
    data = {
        "seasons": season_archives(logs),
        "rematches": rematches(logs),
        "wins": best_wins(logs, row.get("score_components"), ranks),
        "history": rank_history(cohort, team, row, gender=gender, **history_kwargs),
        "comparisons": [comparison(index, team, peer) for peer in peers],
    }
    body = ['<details class="note corpus-analytics"><summary>'
            'Season archive, rank history &amp; matchups</summary>',
            '<h3>Season archives</h3>', stats_table(data["seasons"]),
            '<p class="why-note">July-June seasons for this exact resolved team on this '
            'cohort/gender board. No same-named squad or program history is borrowed.</p>',
            history_table(data["history"]),
            best_wins_html(data["wins"], cohort, page_of, displays),
            rematches_html(data["rematches"], cohort, page_of, displays),
            comparisons_html(data["comparisons"], team, cohort, page_of, displays,
                             {tid: value.get("label", tid) for tid, value in (displays or {}).items()})]
    if index.unresolved_games:
        body.append(f'<p class="why-note">{index.unresolved_games} board game records '
                    'without a resolved opponent ID are excluded from opponent joins.</p>')
    body.append("</details>")
    return "\n".join(body)
