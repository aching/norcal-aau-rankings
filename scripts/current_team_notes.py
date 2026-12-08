"""Current scoped team notes; replaces dated hand-maintained records."""
from datetime import date

from rank_teams import games_for_team

SQUADS = {"11u": None, "12u": "tm:griffins-12u", "13u": None,
          "14u": "tm:falcons-14u", "15u": None}


def current_note(cohort, cur, as_of=None):
    """Describe only validated current corpus evidence for the exact squad."""
    team = SQUADS.get(cohort)
    if not team:
        return ("No curated TM squad is singled out on this board. "
                "Program-only names are never borrowed across squads.")
    as_of = as_of or date.today().isoformat()
    games = games_for_team(cur, team, None, "boys", as_of=as_of)
    label = ("TM Griffins" if team == "tm:griffins-12u" else "TM Falcons")
    if not games:
        return (f"{label} ({team}): no usable recorded results as of {as_of}. "
                "Identity remains cohort-scoped; other TM squads are not blended in.")
    wins = sum(1 for game in games if game[1])
    scored = [(game[8], game[9]) for game in games
              if game[8] is not None and game[9] is not None]
    margin = ((sum(p for p, _ in scored) - sum(a for _, a in scored)) / len(scored)
              if scored else 0.0)
    sign = "+" if margin >= 0 else ""
    return (f"{label} ({team}): {wins}-{len(games) - wins} usable recorded results "
            f"({sign}{margin:.1f} average margin), latest {games[0][0][:10]} as of {as_of}. "
            "Cohort-specific aliases stay separate from other TM squads; no program-wide merge is applied. "
            "These are corpus results, not a claim of complete all-time team history.")
