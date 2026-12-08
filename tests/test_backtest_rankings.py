import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from backtest_rankings import evaluate, _future_from_test, render_report


def export_row(team, rank, games, wins):
    return {
        "team": team, "rank": rank, "score": 1.0 / rank,
        "components": {
            "window_record": {"games": 2 if team in ("alpha", "beta") else 1,
                              "wins": wins},
            "per_game": [dict(source="ee", event_id="training",
                              game_id=str(index + 1), opponent_id=opponent,
                              won=won, date="2026-10-01")
                         for index, (opponent, won) in enumerate(games)],
        },
    }


class BacktestTests(unittest.TestCase):
    def setUp(self):
        # Alpha and Beta have the same W% and share one training game (two
        # perspectives); Gamma beat Delta. Unknown opponents are filtered.
        self.exported = [
            export_row("alpha", 1, [("beta", True)], 1),
            export_row("beta", 2, [("alpha", False)], 1),
            export_row("gamma", 3, [("delta", True)], 1),
            export_row("delta", 4, [("gamma", False)], 0),
        ]
        self.results = [
            {"key": ["bt", "1", "1"], "date": "2026-11-02",
             "teams": ["alpha", "beta"], "winner_id": "alpha"},
            {"key": ["ee", "2", "2"], "date": "2026-11-03",
             "teams": ["delta", "gamma"], "winner_id": "gamma"},
            {"key": ["ee", "2", "3"], "date": "2026-11-03",
             "teams": ["delta", "unrated"], "winner_id": "delta"},
        ]

    def test_later_pairwise_accuracy_and_tie_coverage(self):
        evaluation = evaluate(self.exported, self.results)
        self.assertEqual(2, evaluation["models"]["composite"]["potential_comparisons"])
        self.assertEqual({"evaluated": 2, "correct": 2, "incorrect": 0, "tied": 0,
                          "potential_comparisons": 2, "accuracy": 1.0, "coverage": 1.0},
                         evaluation["models"]["composite"])
        win_pct = evaluation["models"]["win_percentage"]
        self.assertEqual((1, 1, 1), (win_pct["evaluated"], win_pct["correct"], win_pct["tied"]))
        self.assertEqual(0.5, win_pct["coverage"])
        self.assertEqual((2, 2), (evaluation["models"]["elo"]["evaluated"],
                                  evaluation["models"]["elo"]["correct"]))

    def test_exports_and_outcomes_are_not_mutated(self):
        before = copy.deepcopy(self.exported)
        evaluate(self.exported, self.results)
        self.assertEqual(before, self.exported)

    def test_horizon_is_strictly_after_training_cutoff(self):
        rows = _future_from_test(self.results, {"alpha", "beta", "gamma", "delta"},
                                 "2026-11-01", "2026-11-03")
        self.assertEqual(2, len(rows))
        self.assertEqual([], _future_from_test(
            self.results, {"alpha", "beta"}, "2026-11-01", "2026-11-01"))

    def test_empty_cohort_is_explicit_not_division_by_zero(self):
        result = evaluate([], [])
        self.assertIsNone(result["models"]["composite"]["accuracy"])
        self.assertEqual(0, result["models"]["elo"]["evaluated"])
        self.assertIn("not calibrated win-probability evaluation", render_report({
            "generated_at": "2026-12-07", "cells": [], "overall": {
                "composite": {"accuracy": None, "correct": 0, "evaluated": 0, "tied": 0}}}))


if __name__ == "__main__":
    unittest.main()
