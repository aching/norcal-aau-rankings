# Walk-forward ranking evaluation

Generated: 2026-12-08

Each cutoff excludes later games from its training board. Comparisons use strictly later games between two rated teams. This is not calibrated win-probability evaluation. Tie counts and comparison denominators are explicit.

**Limitations:** current identity aliases, location and event-tier configuration are used at historical cutoffs. Recent identity corrections may therefore revise historical teams. Small samples are descriptive, not proof that one model is better.

| Cohort | Cutoff | Horizon end | Model | Correct / evaluated | Accuracy | Ties | Coverage |
|---|---|---|---|---:|---:|---:|---:|
| 11u | 2026-10-01 | 2026-10-31 | composite | 21 / 37 | 56.8% | 0 | 100.0% |
| 11u | 2026-10-01 | 2026-10-31 | win_percentage | 19 / 36 | 52.8% | 1 | 97.3% |
| 11u | 2026-10-01 | 2026-10-31 | elo | 21 / 37 | 56.8% | 0 | 100.0% |
| 12u | 2026-10-01 | 2026-10-31 | composite | 30 / 63 | 47.6% | 0 | 100.0% |
| 12u | 2026-10-01 | 2026-10-31 | win_percentage | 33 / 62 | 53.2% | 1 | 98.4% |
| 12u | 2026-10-01 | 2026-10-31 | elo | 30 / 63 | 47.6% | 0 | 100.0% |
| 13u | 2026-10-01 | 2026-10-31 | composite | 31 / 57 | 54.4% | 0 | 100.0% |
| 13u | 2026-10-01 | 2026-10-31 | win_percentage | 29 / 50 | 58.0% | 7 | 87.7% |
| 13u | 2026-10-01 | 2026-10-31 | elo | 29 / 57 | 50.9% | 0 | 100.0% |
| 14u | 2026-10-01 | 2026-10-31 | composite | 49 / 79 | 62.0% | 0 | 100.0% |
| 14u | 2026-10-01 | 2026-10-31 | win_percentage | 43 / 70 | 61.4% | 9 | 88.6% |
| 14u | 2026-10-01 | 2026-10-31 | elo | 50 / 79 | 63.3% | 0 | 100.0% |
| 15u | 2026-10-01 | 2026-10-31 | composite | 15 / 24 | 62.5% | 0 | 100.0% |
| 15u | 2026-10-01 | 2026-10-31 | win_percentage | 13 / 22 | 59.1% | 2 | 91.7% |
| 15u | 2026-10-01 | 2026-10-31 | elo | 14 / 24 | 58.3% | 0 | 100.0% |
| 11u | 2026-11-01 | 2026-12-01 | composite | 7 / 15 | 46.7% | 0 | 100.0% |
| 11u | 2026-11-01 | 2026-12-01 | win_percentage | 4 / 14 | 28.6% | 1 | 93.3% |
| 11u | 2026-11-01 | 2026-12-01 | elo | 4 / 15 | 26.7% | 0 | 100.0% |
| 12u | 2026-11-01 | 2026-12-01 | composite | 10 / 15 | 66.7% | 0 | 100.0% |
| 12u | 2026-11-01 | 2026-12-01 | win_percentage | 9 / 13 | 69.2% | 2 | 86.7% |
| 12u | 2026-11-01 | 2026-12-01 | elo | 12 / 15 | 80.0% | 0 | 100.0% |
| 13u | 2026-11-01 | 2026-12-01 | composite | 16 / 21 | 76.2% | 0 | 100.0% |
| 13u | 2026-11-01 | 2026-12-01 | win_percentage | 14 / 21 | 66.7% | 0 | 100.0% |
| 13u | 2026-11-01 | 2026-12-01 | elo | 15 / 21 | 71.4% | 0 | 100.0% |
| 14u | 2026-11-01 | 2026-12-01 | composite | 40 / 62 | 64.5% | 0 | 100.0% |
| 14u | 2026-11-01 | 2026-12-01 | win_percentage | 38 / 60 | 63.3% | 2 | 96.8% |
| 14u | 2026-11-01 | 2026-12-01 | elo | 36 / 62 | 58.1% | 0 | 100.0% |
| 15u | 2026-11-01 | 2026-12-01 | composite | 0 / 0 | — | 0 | — |
| 15u | 2026-11-01 | 2026-12-01 | win_percentage | 0 / 0 | — | 0 | — |
| 15u | 2026-11-01 | 2026-12-01 | elo | 0 / 0 | — | 0 | — |

## Combined pairwise outcomes

| Model | Correct / evaluated | Accuracy | Ties |
|---|---:|---:|---:|
| composite | 219 / 373 | 58.7% | 0 |
| win_percentage | 202 / 348 | 58.0% | 25 |
| elo | 211 / 373 | 56.6% | 0 |
