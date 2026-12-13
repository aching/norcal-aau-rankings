#!/usr/bin/env python3
"""Build presentation-only team labels from source-name classifications.

Identity remains in team_names/team_id. This module only aggregates the
classified components of the aliases already assigned to that identity. A
qualifier is canonical when its non-empty values agree; genuinely conflicting
values stay visible to the profile renderer as variations, not arbitrary picks.
"""
from collections import Counter, defaultdict
import re

from team_classification import CLUB_RULES, classify

FIELDS = ("club", "team_name", "subteam", "circuit", "coach")
AGE_LEVEL = re.compile(r"(?:1[0-8]|[5-9])u$")
GRADE_LEVEL = re.compile(r"(?:[1-9]|1[0-2])(?:st|nd|rd|th)$")
CURATED_CLUBS = {
    re.sub(r"[^a-z0-9]+", "", rule.name.casefold()): rule.name
    for rule in CLUB_RULES
}


def _fold(value):
    return re.sub(r"[^a-z0-9]+", "", value.casefold())


def _choice(variants):
    """Deterministic spelling choice, with curated club spelling preferred."""
    folded = next(iter(variants))
    if folded in CURATED_CLUBS:
        return CURATED_CLUBS[folded]
    return sorted(variants[folded].items(),
                  key=lambda item: (-item[1], item[0].casefold(), item[0]))[0][0]


def _variants(records, field):
    variants = defaultdict(Counter)
    for record in records:
        value = record.get(field)
        if value:
            value = str(value).strip()
            variants[_fold(value)][value] += 1
    return variants


def _variant_names(variants):
    return sorted((_choice({key: variants[key]}) for key in variants),
                  key=lambda value: (value.casefold(), value))


def _resolve(records, field):
    variants = _variants(records, field)
    if not variants:
        return None, []
    if len(variants) == 1:
        return _choice(variants), []
    if field == "circuit" and set(variants) == {"3ssb", "jr3ssb"}:
        # A junior team's bare and Jr labels are specificity variants, not a
        # claim that two different squads should share one canonical circuit.
        return "Jr 3SSB", []
    if field == "circuit" and set(variants) == {"ua", "uafuture"}:
        # UA is the Under Armour league tag (user-confirmed Dec 2026); "UA
        # Future" is that league's registration label, not a second circuit.
        return "UA", []
    return None, _variant_names(variants)


def _source_levels(records, field):
    return sorted({record[field] for record in records if record[field]},
                  key=lambda value: (value.casefold(), value))


def _levels(team_id, records, variations):
    level = team_id.rsplit(":", 1)[-1].strip()
    age = level if AGE_LEVEL.fullmatch(level) else None
    grade = level if GRADE_LEVEL.fullmatch(level) else None
    ages = _source_levels(records, "source_age")
    grades = _source_levels(records, "source_grade")
    # The canonical level is stronger than an alias's division. Only the
    # complementary field is filled, and only from explicit unique raw-name
    # evidence (classify(raw, "") never inherits a division designation).
    if not age and len(ages) == 1:
        age = ages[0]
    elif not age and len(ages) > 1:
        variations["age"] = ages
    if not grade and len(grades) == 1:
        grade = grades[0]
    elif not grade and len(grades) > 1:
        variations["grade"] = grades
    return age, grade


def fallback_primary(team_id):
    """Readable last resort when no non-conflicting classified club exists."""
    program = team_id.rsplit(":", 1)[0]
    return re.sub(r"\s+", " ", program.replace(":", " ")
                  .replace("-", " ")).strip() or team_id


def summarize(team_id, rows):
    """Aggregate raw-name classification rows for one canonical team_id.

    Rows use the team_name_parts columns plus raw_name. Age/grade values from
    divisions are deliberately ignored and recomputed from the raw name alone.
    Duplicate raw-name/component signatures count once; differing structural
    variants are all retained so their conflicts remain visible.
    """
    by_raw = {}
    seen_variants = defaultdict(set)
    records = []
    for row in rows:
        raw = row["raw_name"]
        if raw not in by_raw:
            source = classify(raw, "")
            by_raw[raw] = {"raw_name": raw,
                           "source_age": source["age"],
                           "source_grade": source["grade"]}
        signature = tuple(row.get(field) for field in FIELDS)
        if signature in seen_variants[raw]:
            continue
        seen_variants[raw].add(signature)
        record = {field: row.get(field) for field in FIELDS}
        record.update(by_raw[raw])
        records.append(record)
    resolved, variations = {}, {}
    for field in FIELDS:
        resolved[field], options = _resolve(records, field)
        if options:
            variations[field] = options

    # The canonical ID can supply a missing display role when raw aliases
    # disagree on an incidental source label (e.g. BMG / Silicon Soldiers).
    # Do not invent identity metadata for a team with no aliases at all.
    if records:
        canonical = classify(fallback_primary(team_id), "")
        for field in ("club", "team_name", "subteam"):
            if resolved[field] is None:
                resolved[field] = canonical[field]

        # A source alias may put the same word in the team and subteam roles.
        # Canonical presentation assigns that word once; preserve genuinely
        # distinct components and any remaining source-role variations.
        for first, second in (("club", "team_name"),
                              ("team_name", "subteam"),
                              ("club", "subteam")):
            left, right = resolved[first], resolved[second]
            if not left or not right or _fold(left) != _fold(right):
                continue
            resolved[second] = None
            repeated = _fold(left)
            variations[second] = [value for value in variations.get(second, [])
                                  if _fold(value) != repeated]
            if not variations[second]:
                del variations[second]

    age, grade = _levels(team_id, records, variations)

    primary_parts = []
    seen_components = set()
    for field in ("club", "team_name", "subteam"):
        value = resolved[field]
        if value and _fold(value) not in seen_components:
            primary_parts.append(value)
            seen_components.add(_fold(value))
    primary = " ".join(primary_parts)
    if not primary:
        primary = fallback_primary(team_id)
    meta = []
    if resolved["circuit"]:
        meta.append(resolved["circuit"])
    if resolved["coach"]:
        meta.append(f"Coach {resolved['coach']}")
    label = primary + (" · " + " · ".join(meta) if meta else "")
    aliases = sorted(by_raw, key=lambda value: (value.casefold(), value))
    search = "\n".join([team_id, label, primary, *aliases])

    identity = dict(resolved)
    # fallback_primary is presentation-only; never turn it into explicit
    # Club metadata when classification found no non-conflicting club.
    identity.update(age=age, grade=grade)
    return {"team_id": team_id, "primary": primary, "meta": meta,
            "label": label, "identity": identity, "variations": variations,
            "aliases": aliases, "search": search}


def team_displays(con):
    """Return canonical display dictionaries keyed by canonical team_id."""
    cur = con.execute("""
        SELECT n.team_id, p.raw_name, p.club, p.team_name, p.subteam,
               p.circuit, p.coach, p.age, p.grade, p.unclassified
        FROM team_names n
        JOIN team_name_parts p USING (raw_name, division_hint)
        ORDER BY n.team_id, p.raw_name, p.division_hint""")
    grouped = defaultdict(list)
    columns = ("team_id", "raw_name", *FIELDS, "age", "grade", "unclassified")
    for values in cur:
        row = dict(zip(columns, values))
        grouped[row["team_id"]].append(row)
    return {team_id: summarize(team_id, rows)
            for team_id, rows in grouped.items()}
