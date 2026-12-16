import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from rank_teams import floor_h2h_reorder as _floor_reorder, fresh_series_counts

BMG = "bmg national:14u"
ALLOC_CO = "norcal elite allocco:14u"
OTHER = "other:14u"


def rows(entries):
    return [(score, 0.0, 0.0, 15, 0, team) for score, team in entries]


def repair(ranked, wins, before, floor_teams):
    return _floor_reorder(ranked, wins, before, floor_teams,
                         {row[5]: i for i, row in enumerate(ranked)})


def game(date, won, division="14U"):
    return (date, won, 0.75, "gold", "event", division,
            "self", "opponent", 55, 40, "pool", {})


class FloorHeadToHeadTests(unittest.TestCase):
    def assert_scores_unchanged(self, before, after):
        self.assertEqual({row[5]: row[0] for row in before},
                         {row[5]: row[0] for row in after})

    def test_direct_win_overrides_only_floor_caused_inversion(self):
        ranked = rows([(0.104, BMG), (0.100, "seventh:14u"),
                       (0.095, "eighth:14u"), (0.087, ALLOC_CO)])
        before = {BMG: 0.060, ALLOC_CO: 0.087,
                  "seventh:14u": 0.100, "eighth:14u": 0.095}
        result, swaps, evidence = repair(
            ranked, {(ALLOC_CO, BMG): 1}, before, {BMG})
        self.assertEqual([row[5] for row in result],
                         [ALLOC_CO, "seventh:14u", "eighth:14u", BMG])
        self.assertEqual(swaps, [(ALLOC_CO, BMG)])
        self.assertEqual(evidence[(ALLOC_CO, BMG)],
                         {"winner_wins": 1, "loser_wins": 0})
        self.assert_scores_unchanged(ranked, result)
        self.assertEqual(result[1], ranked[1])
        self.assertEqual(result[2], ranked[2])

    def test_no_override_when_floored_team_was_already_ahead(self):
        ranked = rows([(0.104, BMG), (0.087, ALLOC_CO)])
        result, swaps, evidence = repair(
            ranked, {(ALLOC_CO, BMG): 1},
            {BMG: 0.095, ALLOC_CO: 0.087}, {BMG})
        self.assertEqual(result, ranked)
        self.assertEqual(swaps, [])
        self.assertEqual(evidence, {})

    def test_repeat_series_requires_strict_series_winner(self):
        ranked = rows([(0.104, BMG), (0.087, ALLOC_CO)])
        before = {BMG: 0.060, ALLOC_CO: 0.087}
        split, swaps, evidence = repair(
            ranked, {(ALLOC_CO, BMG): 1, (BMG, ALLOC_CO): 1},
            before, {BMG})
        self.assertEqual(split, ranked)
        self.assertEqual(swaps, [])
        self.assertEqual(evidence, {})
        won, swaps, evidence = repair(
            ranked, {(ALLOC_CO, BMG): 2, (BMG, ALLOC_CO): 1},
            before, {BMG})
        self.assertEqual(won[0][5], ALLOC_CO)
        self.assertEqual(swaps, [(ALLOC_CO, BMG)])
        self.assertEqual(evidence[(ALLOC_CO, BMG)],
                         {"winner_wins": 2, "loser_wins": 1})

    def test_multiple_inversions_resolve_without_moving_unrelated_slots(self):
        ranked = rows([(0.20, "floor-a:14u"), (0.19, OTHER),
                       (0.18, "floor-b:14u"), (0.17, "winner-a:14u"),
                       (0.16, "winner-b:14u")])
        before = {"floor-a:14u": 0.03, OTHER: 0.19,
                  "floor-b:14u": 0.10, "winner-a:14u": 0.15,
                  "winner-b:14u": 0.20}
        result, swaps, evidence = repair(
            ranked, {("winner-a:14u", "floor-a:14u"): 1,
                     ("winner-b:14u", "floor-b:14u"): 1},
            before, {"floor-a:14u", "floor-b:14u"})
        positions = {row[5]: i for i, row in enumerate(result)}
        for winner, loser in swaps:
            self.assertLess(positions[winner], positions[loser])
        self.assertEqual(result[1], ranked[1])
        self.assertEqual(len(swaps), 2)
        self.assertEqual(len(evidence), 2)
        self.assert_scores_unchanged(ranked, result)

    def test_full_series_does_not_turn_a_split_into_a_win_by_truncation(self):
        recent_a = game("2026-12-13", True)
        earlier_a = game("2026-12-11", False)
        recent_b = game("2026-12-13", False)
        earlier_b = game("2026-12-11", True)
        same_level = lambda division: "14u" in division.lower()
        truncated = fresh_series_counts(
            {"a": [recent_a], "b": [recent_b]},
            {"a": ["b"], "b": ["a"]}, same_level, "2026-10-15")
        self.assertEqual(truncated, {("a", "b"): 1})
        full = fresh_series_counts(
            {"a": [recent_a, earlier_a], "b": [recent_b, earlier_b]},
            {"a": ["b", "b"], "b": ["a", "a"]}, same_level, "2026-10-15")
        self.assertEqual(full, {("a", "b"): 1, ("b", "a"): 1})

    def test_series_scope_keeps_level_and_freshness_guards(self):
        histories = {"a": [game("2026-12-12", True),
                           game("2026-12-12", True, "15U"),
                           game("2026-09-12", True)],
                     "b": []}
        ids = {"a": ["b", "b", "b"], "b": []}
        wins = fresh_series_counts(
            histories, ids, lambda division: "14u" in division.lower(),
            "2026-10-15")
        self.assertEqual(wins, {("a", "b"): 1})

    def test_connected_repairs_preserve_existing_ordinary_order(self):
        floored, first, second = "floored:14u", "first:14u", "second:14u"
        ranked = rows([(0.100, floored), (0.095, first), (0.090, second)])
        result, swaps, _ = repair(
            ranked, {(first, floored): 1, (second, floored): 1},
            {floored: 0.010, first: 0.090, second: 0.080}, {floored})
        # first < second before and after, while both still beat the floor-
        # lifted team. Sorting everyone by pre-floor score would reverse them.
        self.assertEqual([row[5] for row in result], [first, second, floored])
        self.assertEqual(len(swaps), 2)
        self.assert_scores_unchanged(ranked, result)

    def test_ordinary_swap_is_not_mislabeled_as_floor_causation(self):
        winner, floored = "winner:14u", "floored:14u"
        # After ordinary H2H, F is first. Immediately after floors, however,
        # W was ahead of F, so the floor never inverted this pair.
        ranked = rows([(0.095, floored), (0.100, winner)])
        original = {winner: 0, floored: 1}
        result, swaps, evidence = _floor_reorder(
            ranked, {(winner, floored): 1},
            {winner: 0.100, floored: 0.050}, {floored}, original)
        self.assertEqual(result, ranked)
        self.assertEqual(swaps, [])
        self.assertEqual(evidence, {})

    def test_real_allocco_bmg_correction_and_flag_disable(self):
        import json
        import subprocess

        def board(*extra):
            result = subprocess.run(
                [sys.executable, "scripts/rank_teams.py",
                 "--level", "14u,8th", "--last", "15", "--boys-only",
                 "--as-of", "2026-12-15", "--dump-scores", *extra],
                text=True, capture_output=True, timeout=120, check=False)
            if result.returncode:
                self.fail(result.stderr[-3000:])
            return {row["team"]: row for line in result.stdout.splitlines()
                    if line.startswith("{")
                    for row in [json.loads(line)]
                    if row["team"] in (BMG, ALLOC_CO)}

        corrected = board()
        self.assertEqual(set(corrected), {BMG, ALLOC_CO})
        self.assertGreater(corrected[BMG]["rank"], corrected[ALLOC_CO]["rank"])
        proof = corrected[BMG]["components"]["placement_overrides"]
        self.assertTrue(any(p["winner"] == ALLOC_CO and p["loser"] == BMG
                            for p in proof))

        disabled = board("--h2h-band", "0")
        self.assertLess(disabled[BMG]["rank"], disabled[ALLOC_CO]["rank"])
        self.assertFalse(disabled[BMG]["components"].get("placement_overrides"))
        for team in (BMG, ALLOC_CO):
            self.assertEqual(corrected[team]["score"], disabled[team]["score"])

    def test_already_correct_or_unfloored_pair_is_unchanged(self):
        ranked = rows([(0.087, ALLOC_CO), (0.104, BMG)])
        result, swaps, evidence = repair(
            ranked, {(ALLOC_CO, BMG): 1},
            {BMG: 0.060, ALLOC_CO: 0.087}, set())
        self.assertEqual(result, ranked)
        self.assertEqual(swaps, [])
        self.assertEqual(evidence, {})


if __name__ == "__main__":
    unittest.main()
