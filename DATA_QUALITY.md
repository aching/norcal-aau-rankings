# Corpus quality and ranking evidence

This project preserves provider data and derives reviewable quality/metadata
layers. **Do not edit scraped `data/*.json` to fix an anomaly.** Re-scrape when
appropriate, or record a human-reviewed identity/evidence decision in the
relevant `config/` registry.

## Normal refresh

From the repository root:

```bash
python3 scripts/build_db.py
python3 scripts/build_reports.py --refresh --capture-release
python3 scripts/data_quality.py
python3 scripts/build_ranking_evidence.py
python3 scripts/build_quality_site.py
python3 scripts/build_site.py
python3 scripts/build_organizers.py
python3 scripts/build_clubs.py
python3 -m unittest discover -s tests -v
```

`--capture-release` requires `--refresh`. It rejects old caches without score
components and refuses to combine cohorts with different as-of dates.

Generated public pages include corpus quality, identity review,
championship/prestige evidence, release regressions, and per-team composite
score explanations. Local builds do not deploy. GitHub Pages deploys only
after `site/**` changes reach `main` through the normal merge workflow.

## Result-quality checks

`data_quality.py` inspects all EE/BT/FB result tables and preserves their raw
rows. Its derived `game_quality` rows explain which results lack reliable
outcome evidence. In particular, EE both-false winner flags are not interpreted
as a loss for each team. Contradictory score/winner evidence and both-true
winner flags are quarantined. A tied score with a winner flag is review-only.

`build_db.py` rebuilds these audit tables inside its atomic database
replacement. `rank_teams.py` applies the same exclusion set to activity,
opponent evidence, championship detection, boards, and exported game logs;
there is no separate site-only exclusion mechanism.

The complete report is `data/quality_reports/latest.json`; a concise Markdown
version is `latest.md`. Review-only findings are distinct from ranking
exclusions. Other/unclassified scheduled or source statuses are not silently
converted into finals.

## Cross-provider matching

Automatic canonical links require all of the following:

- both source labels resolve to the same non-bare canonical teams;
- the normalized game dates agree;
- the oriented numeric scores agree, including reversed home/away records;
- the resolved winning team agrees; and
- there is exactly one eligible record per provider.

Source JSON and all native records remain available. Only non-representative,
exactly matched duplicates are excluded from rankings. Repeated candidates
within a provider, ambiguous team identities, and differing scores are not
automatically merged. No match links found is a result to investigate, not
proof that duplicates do not exist.

## Empty events and historical queue

`event_coverage` distinguishes observed states including upcoming at last
scrape, no published divisions, and a past event without game rows. These are
not claims that an event definitely happened with no games.

`data/quality_reports/scrape_queue.json` prioritizes due NorCal discoveries by
age and previous attempts. Cached discovery metadata provides exact slugs and
executable commands when available. A missing slug is disclosed; never invent
one. Execute listed scrapes deliberately, obeying existing throttling/robots
rules, then rebuild the database and audits.

## Team identity review

The workbench exposes bare program labels, unclassified name fragments, and
conflicting provider registration identities. It makes no algorithmic merge
recommendations based merely on similar names.

```bash
python3 scripts/review_identity.py list --kind unclassified_fragment
python3 scripts/review_identity.py show identity:ID
python3 scripts/review_identity.py approve identity:ID \
  --target-team-id 'exact-team:14u' --reviewer Avery \
  --evidence 'https://official.example/team-page' \
  --note 'Specific evidence linking this exact source label to this squad'
python3 scripts/review_identity.py reject identity:ID \
  --reviewer Avery --note 'Evidence for distinct squads'
```

For a registration conflict containing several raw labels, add
`--raw-name 'Exact source label'`. Approval requires an existing canonical
target, reviewer, note, and HTTP(S) evidence URL. Validation prevents
cross-cohort or cross-gender merges and preserves the whole source raw
name/division scope. Rejected or invalid approvals never replace the prior
valid review history. Rebuild the DB, reports and linked pages afterwards.

No ambiguous candidates were approved automatically as part of the initial
implementation. The root `config/identity_review.json` is the human decision
record, not an alternative raw-data cache.

## Championship and prestige evidence

`build_ranking_evidence.py` records each detected title, its final-game/source
link, and its review status. Inferred title detection is not independent
official confirmation. `config/ranking_evidence.json` preserves existing
bonuses unless a scoped override says otherwise:

```json
{
  "version": 1,
  "event_overrides": {
    "ee:123456": {
      "status": "rejected", "prestige": false,
      "note": "Open-registration event, not the independently reviewed circuit tier",
      "evidence_url": "https://official.example/event"
    }
  },
  "title_overrides": {
    "ee:123456|11U Boys": {
      "status": "rejected", "include": false,
      "note": "This is a consolation bracket, not a championship",
      "evidence_url": "https://official.example/schedule"
    }
  }
}
```

The example IDs and URLs are placeholders. An actual override requires status,
note and HTTP(S) evidence. Titles are currently EE event+division scoped; EE and
BT numeric event IDs never share prestige evidence by coincidence. Rejection
suppresses the affected bonus unless a boolean explicitly says otherwise.

## Composite scoring explanations

The published rankings retain the same composite form/résumé model. The model
was not switched to separate résumé/form boards. New exports expose:

- tier, recency, margin, and championship/prestige factors per selected game;
- exact opponent strength and points in the final scoring iteration;
- seed, iterated score, sample-size shrinking, win-percentage adjustment;
- tier ceiling, participation-floor and bounded H2H ordering adjustments.

Run `rank_teams.py --dump-games` and the profile builder as usual, or
`--dump-scores` for ranked JSON lines with the exact trace. Components reveal
model behavior, not a probability of correct placement. Current team notes
use valid corpus history at the requested date, not a dated hand-written
record. Absent trace data remains absent rather than being rewritten as zero.

## Historical evaluation

```bash
python3 scripts/backtest_rankings.py \
  --cohorts 11u,12u,13u,14u,15u \
  --cutoffs 2026-10-01,2026-11-01 --horizon 30 --today 2026-12-07
```

At each cutoff, all later games are excluded from training. The current
composite is compared with plain win percentage and Elo over later games where
both participants were rated at cutoff. Reports include pairwise denominators,
ties, and coverage. Win-percentage ties do not count as correct.

This is **not** calibrated probability evaluation or proof that one model is
better. Current identity/tier decisions may revise historical cohorts, and
small cohort windows vary materially. Expanding independent evaluation windows
is preferable to tuning a coefficient to one placement. `--rank-arg` supports
explicit ablation runs without changing the default model.

## Releases and regression reports

Snapshots live under `data/ranking_snapshots/` with a manifest, corpus,
model/identity-code and review-configuration fingerprints plus exact
reproduction flags. `data/ranking_releases/latest.json` compares the prior
release. Large rank movement without a newly selected game is a review flag,
not an assertion of a bug or a proven causal explanation. Selected last-15
sample diffs are not whole-corpus ingestion diffs.

Re-capture after subsequent verified refreshes to establish history. A first
snapshot is only a baseline and has no preceding model comparison.
