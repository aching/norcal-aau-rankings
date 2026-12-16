"""HTML explanations using the ranker's exact exported scoring trace."""
from urllib.parse import quote, urlencode

from html_utils import esc, external_link


def _number(value, digits=3):
    return f"{value:.{digits}f}" if isinstance(value, (float, int)) else "—"


def source_event_link(game):
    """Use only source metadata actually present in a scoring trace."""
    detail = game.get("source_detail") or {}
    source = game.get("source")
    event = str(game.get("event_id") or "")
    gid = str(game.get("game_id") or "")
    label = esc(f"{source}:{event} / game {gid}")
    if source == "ee" and detail.get("slug") and event:
        base = (f"https://basketball.exposureevents.com/{quote(event, safe='')}"
                f"/{quote(str(detail['slug']), safe='')}")
        if detail.get("dt"):
            url = base + "/teams/" + quote(str(detail["slug"]), safe="") + "?" + urlencode({"divisionteamid": str(detail["dt"])})
        else:
            url = base + "/schedule"
        return external_link(url, label)
    if source == "bt" and event:
        url = f"https://bracketteam.com/event/{quote(event, safe='')}"
        if detail.get("divid"):
            url += "/schedules/schedule?" + urlencode({"division_id": detail["divid"]})
        return external_link(url, label)
    return label


def render_score_explanation(components):
    if not components:
        return ""  # Backward compatible with an explicitly old scratch cache.
    ceiling = components.get("ceiling")
    floor = components.get("circuit_floor") or {"applied": False}
    lines = [
        ("Model", components.get("model", "form_and_resume_composite")),
        ("As of", components.get("as_of")),
        ("Win-only seed", _number(components.get("seed"))),
        ("Iterated before ceiling", _number(components.get("iterated_pre_ceiling"))),
        ("Sample-size factor", _number(components.get("shrink_factor"))),
        ("After shrinking", _number(components.get("iteration_after_shrinking"))),
        ("Mean opponent score (SOS)", _number(components.get("sos"))),
        ("Modal-band win multiplier", _number(components.get("win_pct_multiplier"))),
        ("Tier ceiling", (f"applied at {_number(ceiling['limit'])}"
                          if ceiling else "not applied")),
        ("Participation floor", (f"{_number(floor.get('from'))} → {_number(floor.get('to'))}"
                                if floor.get("applied") else "not applied")),
        ("Final score before H2H ordering", _number(components.get("score_after_all_adjustments"))),
    ]
    rows = "".join(f"<tr><th>{esc(label)}</th><td>{esc(value)}</td></tr>"
                   for label, value in lines)
    game_rows = []
    for game in components.get("per_game") or []:
        game_rows.append(
            f"<tr><td>{esc(game.get('date'))}</td><td>{esc(game.get('opponent'))}</td>"
            f"<td>{'W' if game.get('won') else 'L'}</td>"
            f"<td>{_number(game.get('tier_weight'), 2)}</td>"
            f"<td>{_number(game.get('decay'), 2)}</td>"
            f"<td>{_number(game.get('margin_multiplier'), 2)}</td>"
            f"<td>{_number(game.get('title_prestige_multiplier'), 2)}</td>"
            f"<td>{_number(game.get('opponent_strength_in_pass'))}</td>"
            f"<td>{_number(game.get('points'))}</td>"
            f"<td>{source_event_link(game)}</td></tr>")
    games = ("<p>No iterative trace is available for this run. " + esc(components.get("per_game_basis") or "")
             if not game_rows else
             '<div class="score-trace"><table class="detail"><thead><tr>'
             "<th>Date</th><th>Opponent</th><th>Result</th><th>Tier</th><th>Decay</th>"
             "<th>Margin</th><th>Title/prestige</th><th>Opp. strength</th><th>Points</th><th>Source</th>"
             "</tr></thead><tbody>" + "".join(game_rows) + "</tbody></table></div>")
    ceiling_note = (f"; tier ceiling applied to a higher division" if ceiling else "")
    location = (floor.get("track") if floor.get("applied") else "")
    placement_notes = []
    for override in components.get("placement_overrides") or []:
        if override.get("kind") != "fresh_series_over_floor":
            continue
        placement_notes.append(
            '<p class="why-note"><strong>Placement correction:</strong> '
            f'{esc(override["winner"])} leads the fresh head-to-head series vs '
            f'{esc(override["loser"])} '
            f'{override["winner_wins"]}-{override["loser_wins"]}, so a participation '
            'floor cannot reverse their pre-floor order. Only placements changed; '
            'the numerical scores below remain unchanged.</p>')
    return ('<details class="note score-explanation"><summary><strong>How this composite score was built</strong></summary>'
            '<p>This preserves the composite form/resume model: form, margin, opponent strength, '
            'championship/prestige evidence, sample size and any participation floor. '
            + esc(ceiling_note + (" " + location if location else "")) +
            ' H2H can reorder nearby teams without changing the score below. '
            'A strict fresh series can also correct a floor-caused direct-result '
            'inversion, likewise without changing the score. '
            'Per-game points are from the final opponent-strength pass, before multiplying sample, '
            'win-percentage and floor adjustments. They are not calibrated probabilities.</p>'
            f'{"".join(placement_notes)}'
            f'<table class="detail score-summary">{rows}</table>{games}</details>')
