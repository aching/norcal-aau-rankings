#!/usr/bin/env python3
"""Cohort-scoped historical comparisons from resolved teams and source game IDs.

This module does not merge identities by name and does not predict outcomes.
Input is the explicit rank_teams --dump-games evidence for ONE age/gender board.
"""
import json
import math
import re
from collections import defaultdict
from datetime import date
from pathlib import Path

from data_quality import game_key

ROOT = Path(__file__).resolve().parent.parent
HISTORY = ROOT / "data" / "team_history"


def _score(value):
    """Parse a provider score, not a forfeit marker or a made-up zero."""
    match = re.fullmatch(r"\s*(\d+)\s*[-–]\s*(\d+)\s*", str(value or ""))
    return (int(match.group(1)), int(match.group(2))) if match else None


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None


def canonical_games(games):
    """Keep source-qualified records; reject conflicting duplicate identities.

    Legacy exports without game_key are preserved but deliberately cannot join
    across providers. This is a compatibility boundary, not fuzzy matching.
    """
    seen = {}
    for index, row in enumerate(games or []):
        won = row.get("w")
        if type(won) is not bool:
            continue
        key = row.get("game_key")
        usable = (isinstance(key, (list, tuple)) and len(key) == 3
                  and all(str(value or "") for value in key))
        if not usable:
            day = str(row.get("d") or "")
            event = str(row.get("event_url") or row.get("event") or "")
            key = ("legacy", event, f"{day}:{index}")
        else:
            key = tuple(str(value) for value in key)
        scores = _score(row.get("score"))
        record = {
            "team_key": key, "date": str(row.get("d") or "")[:10],
            "won": won, "score": row.get("score") or "",
            "pf": scores[0] if scores else None,
            "pa": scores[1] if scores else None,
            "opponent_id": str(row["opp_id"]) if row.get("opp_id") else None,
            "opponent": str(row.get("opp") or row.get("opp_id") or "Unknown opponent"),
            "division": str(row.get("div") or ""),
            "event": str(row.get("event") or ""),
            "event_url": str(row.get("event_url") or ""),
        }
        previous = seen.get(key)
        if previous is not None:
            if (previous["won"], previous["pf"], previous["pa"],
                    previous["opponent_id"]) != (record["won"], record["pf"],
                                                 record["pa"], record["opponent_id"]):
                raise ValueError(f"conflicting duplicate source game: {key!r}")
            continue
        seen[key] = record
    return sorted(seen.values(), key=lambda row: (row["date"], repr(row["team_key"])),
                  reverse=True)


def _record(games):
    scored = [g for g in games if g["pf"] is not None and g["pa"] is not None]
    wins = sum(g["won"] for g in games)
    return {
        "games": len(games), "wins": wins, "losses": len(games) - wins,
        "record": f"{wins}-{len(games) - wins}",
        "numeric_games": len(scored),
        "margin": (sum(g["pf"] - g["pa"] for g in scored) / len(scored)
                   if scored else None),
        "latest": max((g["date"] for g in games if g["date"]), default=""),
    }


def season_archives(games):
    """AAU-style July-June seasons; never include same-named other squads."""
    grouped = defaultdict(list)
    undated = []
    for game in canonical_games(games):
        try:
            day = date.fromisoformat(game["date"])
        except ValueError:
            undated.append(game)
            continue
        start = day.year if day.month >= 7 else day.year - 1
        grouped[start].append(game)
    seasons = []
    for start in sorted(grouped, reverse=True):
        values = grouped[start]
        row = _record(values)
        row.update(season=f"{start}-{(start + 1) % 100:02d}",
                   games_by_source={},
                   points_for=sum(g["pf"] for g in values if g["pf"] is not None),
                   points_against=sum(g["pa"] for g in values if g["pa"] is not None))
        seasons.append(row)
    return {"seasons": seasons, "undated_games": len(undated)}


class CorpusIndex:
    """Explicit opponent-ID index within one board's exported game evidence."""
    def __init__(self, logs_by_team):
        self.games = {str(team): canonical_games(logs)
                      for team, logs in logs_by_team.items()}
        self.by_opponent = defaultdict(dict)
        self.unresolved_games = 0
        for team, games in self.games.items():
            for game in games:
                opponent = game["opponent_id"]
                if not opponent:
                    self.unresolved_games += 1
                    continue
                if opponent == team:
                    continue
                self.by_opponent[opponent][team] = game

    def series(self, team, opponent):
        games = self.games.get(team, [])
        return [g for g in games if g["opponent_id"] == opponent]

    def common_opponents(self, team, opponent, limit=6):
        if team not in self.games or opponent not in self.games:
            return []
        shared = set(self.games_by_opponent(team))
        shared &= set(self.games_by_opponent(opponent))
        shared -= {team, opponent}
        rows = []
        for shared_id in shared:
            left = self.by_opponent[shared_id][team]
            right = self.by_opponent[shared_id][opponent]
            rows.append({"opponent_id": shared_id,
                         "opponent": left["opponent"],
                         "team": _record(self.series(team, shared_id)),
                         "other": _record(self.series(opponent, shared_id))})
        rows.sort(key=lambda row: (-row["team"]["games"],
                                   row["opponent"], row["opponent_id"]))
        return rows[:limit]

    def games_by_opponent(self, team):
        return {opponent: games.get(team)
                for opponent, games in self.by_opponent.items()
                if team in games}


def rematches(games, limit=6):
    grouped = defaultdict(list)
    for game in canonical_games(games):
        if game["opponent_id"]:
            grouped[game["opponent_id"]].append(game)
    rows = []
    for opponent, games in grouped.items():
        if len(games) < 2:
            continue
        rows.append({"opponent_id": opponent, "opponent": games[0]["opponent"],
                     "record": _record(games), "recent": games[:5]})
    rows.sort(key=lambda row: (-row["record"]["games"],
                               row["opponent"], row["opponent_id"]))
    return rows[:limit]


def best_wins(games, components=None, ranks=None, limit=5):
    """Use traceable final-pass points, or explicitly labeled ranked wins."""
    games = canonical_games(games)
    lookup = {g["team_key"]: g for g in games}
    traces = []
    for item in ((components or {}).get("per_game") or []):
        if not item.get("won"):
            continue
        source = item.get("source")
        event = item.get("event_id")
        gid = item.get("game_id")
        if source is None or event is None or gid is None:
            continue
        key = game_key(source, event, gid)
        item = dict(item)
        item["game"] = lookup.get(key)
        opponent = item.get("opponent_id")
        game = item["game"]
        if game:
            item["opponent"] = game["opponent"]
            item["opponent_id"] = game["opponent_id"]
        item["points"] = _number(item.get("points"))
        item["margin"] = game["pf"] - game["pa"] if game and game["pf"] is not None else None
        traces.append(item)
    if traces:
        traces.sort(key=lambda row: (-row["points"] if row["points"] is not None else math.inf,
                                     row.get("date") or "", row.get("opponent") or ""))
        return {"basis": "final_iteration_composite_points", "games": traces[:limit]}
    ranks = ranks or {}
    rows = []
    for game in games:
        if game["won"] and ranks.get(game["opponent_id"]):
            rows.append({"game": game, "opponent": game["opponent"],
                         "opponent_id": game["opponent_id"],
                         "opponent_rank": ranks[game["opponent_id"]],
                         "date": game["date"],
                         "margin": (game["pf"] - game["pa"]
                                    if game["pf"] is not None else None)})
    rows.sort(key=lambda row: (row["opponent_rank"], -(row["margin"] or 0)))
    return {"basis": "best_ranked_opponents_beaten", "games": rows[:limit]}


def comparison(index, team, opponent, common_limit=5):
    """Facts only: no logit transform or invented win probability."""
    return {
        "opponent_id": opponent,
        "head_to_head": _record(index.series(team, opponent)),
        "other_head_to_head": _record(index.series(opponent, team)),
        "common_opponents": index.common_opponents(
            team, opponent, limit=common_limit),
    }


def rank_history(cohort, team, current_row, gender="boys", history_root=HISTORY):
    """Read reconstructed model states, keeping absence distinct from rank zero."""
    team = str(team)
    components = current_row.get("score_components") or {}
    today = str(components.get("as_of") or "")
    try:
        date.fromisoformat(today)
    except ValueError:
        return {"points": [], "movement": None,
                "note": "No valid current as-of date; no rank movement inferred."}
    current_rank = int(current_row["rank"]) if current_row.get("rank") else None
    current_score = _number(components.get("published_score", current_row.get("score")))
    root = Path(history_root)
    path = root / gender / f"{cohort}.json" if gender == "girls" else root / f"{cohort}.json"
    points = []
    if path.is_file():
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("gender", "boys") != gender or payload.get("cohort") != cohort:
            raise ValueError(f"scope mismatch in ranking history: {path}")
        for as_of, board in sorted((payload.get("boards") or {}).items()):
            date.fromisoformat(as_of)
            if as_of >= today:
                continue
            values = (board.get("teams") or {}).get(team)
            point = {"as_of": as_of, "rank": None, "score": None, "sos": None,
                     "model_command": board.get("model_command", [])}
            if values:
                rank = values.get("rank")
                point["rank"] = int(rank) if rank and int(rank) > 0 else None
                point["score"] = _number(values.get("score"))
                point["sos"] = _number(values.get("sos"))
            points.append(point)
    current = {"as_of": today, "rank": current_rank, "score": current_score,
               "sos": _number(components.get("sos")), "model_command": []}
    prior = points[-1] if points else None
    movement = {"previous_as_of": prior["as_of"], "previous_rank": prior["rank"],
                "rank_delta": prior["rank"] - current_rank
                if prior and prior["rank"] and current_rank else None} if prior else None
    return {"points": points + [current], "movement": movement,
            "note": "Reconstructed using the current corpus and current identity/tier configuration; not rankings as published on those past dates."}
