#!/usr/bin/env python3
"""Classify the components of a raw team label without changing identity.

The parser is deliberately conservative. Known club/team/coach vocabularies
 and explicit annotations win; an unrecognized suffix is retained as
``unclassified`` instead of being guessed to be a coach or team name.

Circuit membership comes only from the team label. A circuit division or event
is not evidence that every participant belongs to that circuit.
"""
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class ClubRule:
    name: str
    aliases: tuple
    teams: dict
    coaches: dict


# Component values are display names; their tuples contain accepted source
# spellings. Keep these scoped to actual program knowledge, not surname guesses.
CLUB_RULES = (
    ClubRule("TM", ("TM Basketball", "TM"),
             {"Falcons": ("Falcons",), "Griffins": ("Griffins",)},
             {"Dashawn": ("Dashawn",), "Tony": ("Tony",)}),
    ClubRule("BMG", ("BMG",),
             {"Soldiers": ("Soldiers", "Soldier"),
              "Prospects": ("Prospects",)}, {}),
    ClubRule("Oakland Soldiers", ("Oakland Soldiers",), {},
             {"Ashton": ("Ashton",), "Myles": ("Myles",)}),
    ClubRule("SV Soldiers", ("Silicon Valley Soldiers", "SV Soldiers"), {}, {}),
    ClubRule("NorCal Elite", ("NorCal Elite", "Nor Cal Elite"), {},
             {"Allocco": ("Allocco",)}),
    ClubRule("Lakeshow", ("Lakeshow",), {},
             {"Fuca": ("Fuca",), "Duckett": ("Duckett",),
              "Flitter": ("Flitter",), "Pickney": ("Pickney",),
              "Johnson": ("Johnson",)}),
    ClubRule("Team Unequal", ("Team Unequal", "Team UNEQLD"), {},
             {"Marques": ("Marques",), "Reggie": ("Reggie",),
              "Trey": ("Trey",)}),
    ClubRule("All In Elite", ("All In Elite",), {}, {}),
    ClubRule("Bay City", ("Bay City",),
             {"Warriors": ("Warriors", "City Warriors")}, {}),
    ClubRule("Peninsula Gold", ("Peninsula Gold",), {}, {}),
    ClubRule("NBBA", ("NBBA",), {},
             {"K. Winter": ("K. Winter",)}),
)


# Longest, most specific status first. These labels describe team membership,
# whereas rank_teams' circuit-event rules describe the competition itself.
CIRCUIT_PATTERNS = (
    ("Jr 3SSB", re.compile(
        r"\b(?:jr\.?|junior)\s*3\s*(?:ssb|sgb|gsb|stripes)\b", re.I)),
    ("3SSB Gold", re.compile(
        r"\b3\s*(?:ssb|sgb|gsb)\s+gold\b|\b3\s*stripes\s+gold\b", re.I)),
    ("3SSB", re.compile(r"\b3\s*(?:ssb|sgb|gsb|stripes)\b", re.I)),
    ("Adidas Gold", re.compile(r"\badidas\s+gold\b", re.I)),
    ("Jr EYBL", re.compile(r"\b(?:jr\.?|junior)\s*eybl\b", re.I)),
    ("EYCL", re.compile(r"\beycl\b", re.I)),
    ("EYBL", re.compile(r"\beybl\b", re.I)),
    ("UAA Rise", re.compile(r"\buaa\s+rise\b", re.I)),
    ("UAA", re.compile(r"\buaa\b", re.I)),
    ("UA Rise", re.compile(r"\bua\s+rise\b", re.I)),
    ("UA Future", re.compile(r"\bua\s+future\b", re.I)),
    ("UA", re.compile(r"\bua\b", re.I)),
)


SUBTEAM_ALIASES = {
    "Black": ("Black",), "Red": ("Red",), "White": ("White",),
    "Blue": ("Blue",), "Gold": ("Gold",), "Silver": ("Silver",),
    "Bronze": ("Bronze",), "Green": ("Green",), "Grey": ("Grey", "Gray"),
    "Orange": ("Orange",), "Pink": ("Pink",), "Purple": ("Purple",),
    "Navy": ("Navy",), "Yellow": ("Yellow",), "Platinum": ("Platinum",),
    "Camo": ("Camo",), "Elite": ("Elite",), "Select": ("Select",),
    "Premier": ("Premier",), "Prime": ("Prime",),
    "National": ("National",), "Prospects": ("Prospects",),
    "North": ("North",), "South": ("South",),
    "East": ("East",), "West": ("West",),
    "A": ("A",), "B": ("B",), "I": ("I",), "II": ("II",),
}

# With no club vocabulary or delimiter, only a trailing color/Camo is safe to
# split. For example, "03 Elite" is a club label, not club "03" + subteam Elite.
_GENERIC_SUFFIXES = {"Black", "Red", "White", "Blue", "Gold", "Silver",
                     "Bronze", "Green", "Grey", "Orange", "Pink", "Purple",
                     "Navy", "Yellow", "Platinum", "Camo"}

RANK_PREFIX = re.compile(r"^\s*#\d+[A-Za-z]*\s*")
PREFIXED_AGE_PAIR = re.compile(
    r"(?<![A-Za-z0-9])u\s*(1[0-8]|[5-9])\s*/\s*"
    r"(1[0-8]|[5-9])\s*(?:u|[bg])?\b", re.I)
ADJACENT_AGE_PAIR = re.compile(
    r"(?<![A-Za-z0-9])(1[0-8]|[5-9])\s*u\s*"
    r"(1[0-8]|[5-9])\s*u\b", re.I)
AGE = re.compile(
    r"(?<![A-Za-z0-9])(?:(1[0-8]|[5-9])\s*u|u\s*(1[0-8]|[5-9]))\b",
    re.I)
GRADE_WORD = re.compile(
    r"\b([1-9]|1[0-2])\s*(?:st|nd|rd|th)?\s*grade\b", re.I)
GRADE_ORDINAL = re.compile(r"\b([1-9]|1[0-2])(?:st|nd|rd|th)\b", re.I)
GENDER = re.compile(r"\b(?:boys?|girls?)\b|[♀♂]", re.I)
PARENTHETICAL = re.compile(r"\(\s*([^()]*?)\s*\)")
INITIALLED_COACH = re.compile(
    r"(?:[A-Za-z]\.\s*){1,2}[A-Za-z][A-Za-z'.-]*")
SINGLE_WORD_COACH = re.compile(
    r"[A-Za-z][A-Za-z'.-]*(?:/[A-Za-z][A-Za-z'.-]*)*")
SEPARATOR = re.compile(r"\s+[-–—:;]\s+")

_NON_COACH_PARENS = {
    "az", "ca", "hi", "nv", "or", "ut", "wa", "norcal", "socal",
    "nor cal", "so cal", "boys", "boy", "girls", "girl", "usa",
    "can", "aus", "mex", "dfw", "b.c.", "stockton", "sacramento",
    "oakland", "marin", "championship", "championships", "consolation",
    "consolations", "jv", "ms", "hs", "var", "varsity", "junior varsity",
    "middle school", "high school",
}
_SUBTEAM_FOLDS = {alias.casefold()
                  for aliases in SUBTEAM_ALIASES.values()
                  for alias in aliases}


def _ordinal(number):
    number = int(number)
    suffix = ("th" if 10 <= number % 100 <= 20 else
              {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th"))
    return f"{number}{suffix}"


def _normalise_age_syntax(text):
    """Expand compact age forms before extracting/removing designations."""
    text = PREFIXED_AGE_PAIR.sub(
        lambda match: f"U{match.group(1)} U{match.group(2)}", text)
    return ADJACENT_AGE_PAIR.sub(
        lambda match: f"{match.group(1)}U {match.group(2)}U", text)


def _levels(text):
    text = _normalise_age_syntax(text or "")
    ages = []
    for match in AGE.finditer(text):
        value = f"{match.group(1) or match.group(2)}u"
        if value not in ages:
            ages.append(value)

    # Grade words take precedence so "8th Grade" is not counted again by the
    # ordinal-only expression. Preserve every distinct cohort in source order.
    grade_matches = [(m.start(), m.end(), m.group(1))
                     for m in GRADE_WORD.finditer(text)]
    for match in GRADE_ORDINAL.finditer(text):
        if not any(start < match.end() and match.start() < end
                   for start, end, _ in grade_matches):
            grade_matches.append((match.start(), match.end(), match.group(1)))
    grades = []
    for _, _, number in sorted(grade_matches):
        value = _ordinal(number)
        if value not in grades:
            grades.append(value)
    return "/".join(ages) or None, "/".join(grades) or None


def _spaces(value):
    value = re.sub(r"\(\s*\)", " ", value or "")
    # Remove slashes left behind by labels such as "8th/14U", but preserve
    # club names such as "24/8".
    value = re.sub(r"(?<!\S)/+(?!\S)", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def _fragment(value):
    value = _spaces(value)
    value = re.sub(r"^[-–—:;,.()/ ]+", "", value)
    value = re.sub(r"[-–—:;,.()/ ]+$", "", value)
    return _spaces(value)


def _display_person(value):
    value = _spaces(value)
    return value.title() if value.isupper() else value


def _extract_parenthetical_coach(text):
    coach = None

    def replace(match):
        nonlocal coach
        value = _spaces(match.group(1))
        folded = value.casefold()
        if not value:
            return " "
        if folded in _SUBTEAM_FOLDS:
            return f" {value} "
        if (folded in _NON_COACH_PARENS or
                re.fullmatch(r"(?:[A-Za-z]{2}|20\d{2}|HS\d+)", value, re.I)):
            # Two-letter annotations are regions or school-level shorthand,
            # not enough evidence for a coach. Circuit codes are removed first.
            return " "
        looks_like_coach = (SINGLE_WORD_COACH.fullmatch(value) or
                            INITIALLED_COACH.fullmatch(value))
        if coach is None and looks_like_coach:
            coach = _display_person(value)
            return " "
        # Unknown multiword annotations are not coach evidence.
        return f" {value} "

    return PARENTHETICAL.sub(replace, text), coach


def _take_circuit(text):
    for canonical, pattern in CIRCUIT_PATTERNS:
        match = pattern.search(text)
        if match:
            text = text[:match.start()] + " " + text[match.end():]
            return text, canonical
    return text, None


def _aliases(mapping):
    return sorted(((canonical, alias)
                   for canonical, aliases in mapping.items()
                   for alias in aliases),
                  key=lambda item: len(item[1]), reverse=True)


def _match_start(text, alias):
    return re.match(re.escape(alias) + r"(?=$|[^A-Za-z0-9])", text, re.I)


def _match_club(text):
    rules = sorted(((rule, alias) for rule in CLUB_RULES
                    for alias in rule.aliases),
                   key=lambda item: len(item[1]), reverse=True)
    for rule, alias in rules:
        match = _match_start(text, alias)
        if match:
            return rule, rule.name, text[match.end():]
    return None, None, text


def _take_known_coach(text, rule):
    for canonical, alias in _aliases(rule.coaches):
        match = re.search(r"(?<![A-Za-z0-9])" + re.escape(alias) +
                          r"(?![A-Za-z0-9])", text, re.I)
        if match:
            text = text[:match.start()] + " " + text[match.end():]
            return text, canonical
    return text, None


def _take_team(text, rule):
    for canonical, alias in _aliases(rule.teams):
        match = _match_start(text, alias)
        if match:
            return text[match.end():], canonical
    return text, None


def _take_subteams(text, allowed=None):
    found = []
    changed = True
    while changed and text:
        changed = False
        for canonical, alias in _aliases(SUBTEAM_ALIASES):
            if allowed is not None and canonical not in allowed:
                continue
            match = re.search(r"(?<![A-Za-z0-9])" + re.escape(alias) +
                              r"\s*$", text, re.I)
            if match:
                found.insert(0, canonical)
                text = _fragment(text[:match.start()])
                changed = True
                break
    return text, " ".join(found) if found else None


def _empty_result(raw, age, grade):
    return {"raw_name": raw, "club": None, "team_name": None,
            "subteam": None, "circuit": None, "coach": None,
            "age": age, "grade": grade, "unclassified": None}


def classify(name, division=""):
    """Return club/team/subteam/circuit/coach/age/grade for a source label.

    Age and grade come from the team label when it contains either one;
    otherwise both fall back to the division. This keeps play-up designations
    such as an 8th-grade team in a 15U division from becoming a mixed cohort.
    No age<->grade conversion is performed. Values that cannot be assigned
    conservatively are returned in ``unclassified``; uncertain fields are None.
    """
    raw = (name or "").strip()
    name_age, name_grade = _levels(raw)
    division_age, division_grade = _levels(division or "")
    if name_age or name_grade:
        age, grade = name_age, name_grade
    else:
        age, grade = division_age, division_grade
    result = _empty_result(raw, age, grade)

    core = RANK_PREFIX.sub("", raw)
    core = _normalise_age_syntax(core)
    core = AGE.sub(" ", core)
    core = GRADE_WORD.sub(" ", core)
    core = GRADE_ORDINAL.sub(" ", core)
    core = GENDER.sub(" ", core)
    # Extract circuit codes before parenthetical filtering: (UA) is a circuit,
    # while two-letter annotations such as (CO) are regions, not coaches.
    core, result["circuit"] = _take_circuit(core)
    core, result["coach"] = _extract_parenthetical_coach(core)
    core = _spaces(core)
    if not core:
        return result

    rule, club, remainder = _match_club(core)
    if rule:
        remainder, known_coach = _take_known_coach(remainder, rule)
        result["coach"] = result["coach"] or known_coach
        remainder = _fragment(remainder)
        remainder, result["team_name"] = _take_team(remainder, rule)
        remainder = _fragment(remainder)
        remainder, result["subteam"] = _take_subteams(remainder)
        result["club"] = club
        result["unclassified"] = _fragment(remainder) or None
        return result

    # A delimiter supports a club/remainder split, but not whether that
    # remainder is a coach or team. Keep it unclassified unless it is a known
    # subteam. A trailing color can also split an undelimited fallback label.
    remainder = ""
    match = SEPARATOR.search(core)
    if match:
        club = _fragment(core[:match.start()])
        remainder = _fragment(core[match.end():])
        remainder, result["subteam"] = _take_subteams(remainder)
    else:
        club = _fragment(core)
        club, result["subteam"] = _take_subteams(club, _GENERIC_SUFFIXES)
    result["club"] = club or None
    result["unclassified"] = remainder or None
    return result
