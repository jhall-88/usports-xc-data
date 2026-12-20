"""Shared helpers for the pdfB parser (2017-2019 PDF result files).

Row dicts used between family parsers and finalisation:
  place (int|None), name (raw string), first, last, team, time_s (float|None),
  status (FIN|DNF|DNS|DQ), bib (str), yr (str)
Race dicts: title, sex (M|F|None), dist_km (float|None), division (str), rows, notes (list[str])
"""
from __future__ import annotations

import re
import sys
import unicodedata
from pathlib import Path

from xc_data.parse.paths import ROOT
from xc_data.teams import map_team, normalise_team, ALIAS_TO_CODE

# ------------------------------------------------------------------ times
TIME_RE = r"(?:\d{1,2}:)?\d{1,2}:\d{2}(?:\.\d{1,3})?"
TIME_FULL = re.compile(r"^X?(?:\d{1,2}:)?\d{1,2}:\d{2}(?:\.\d{1,3})?$")
STATUS_WORDS = {"DQ": "DQ", "DNF": "DNF", "DNS": "DNS", "NT": "DNF", "DSQ": "DQ", "SCR": "DNS", "NS": "DNS",
                "NP": "DNF", "ABS": "DNS", "DQF": "DQ", "AB": "DNF"}


def parse_time(s: str):
    """'24:24.95' / '1:05:30' / '00:31:52.84' -> seconds, else None."""
    s = s.strip().lstrip("X")
    m = re.fullmatch(r"(?:(\d{1,2}):)?(\d{1,2}):(\d{2})(?:\.(\d{1,3}))?", s)
    if not m:
        return None
    h = int(m.group(1) or 0)
    mi = int(m.group(2))
    se = int(m.group(3))
    fr = float("0." + m.group(4)) if m.group(4) else 0.0
    if se >= 60:
        return None
    return h * 3600 + mi * 60 + se + fr


def is_time(tok: str) -> bool:
    return bool(TIME_FULL.match(tok))


# ------------------------------------------------------------------ tokens
def tokens(line: str):
    return [(m.start(), m.group()) for m in re.finditer(r"\S+", line)]


# ------------------------------------------------------------------ names
PARTICLES = {"de", "van", "von", "der", "den", "la", "le", "du", "di", "da", "del", "dos", "des", "st", "mc", "mac", "vander", "ten", "ter"}


def _smart(s: str) -> str:
    s = s.strip()
    if s and s.upper() == s and any(c.isalpha() for c in s) and len(s) > 1:
        # all caps -> title case, keep Mc/Mac and hyphen/apostrophe parts
        def fix(w):
            w = w.capitalize()
            w = re.sub(r"(?<=['\-’])([a-z])", lambda m: m.group(1).upper(), w)
            w = re.sub(r"^(Mc)([a-z])", lambda m: m.group(1) + m.group(2).upper(), w)
            return w
        return " ".join(fix(w) for w in s.split(" "))
    return s


def split_name(raw: str):
    """Return (first, last) from 'Last, First' or 'First Last'."""
    raw = re.sub(r"\s+", " ", raw.strip())
    if "," in raw:
        last, first = raw.split(",", 1)
        return _smart(first), _smart(last)
    parts = raw.split(" ")
    if len(parts) == 1:
        return "", _smart(parts[0])
    # leading ALL-CAPS surname tokens followed by mixed-case given names (FISU style)
    k = 0
    while k < len(parts) - 1 and parts[k].isupper() and len(parts[k]) > 1:
        k += 1
    if 0 < k < len(parts) and not parts[-1].isupper():
        return _smart(" ".join(parts[k:])), _smart(" ".join(parts[:k]))
    j = len(parts) - 1
    while j - 1 >= 1 and parts[j - 1].lower().strip(".") in PARTICLES:
        j -= 1
    return _smart(" ".join(parts[:j])), _smart(" ".join(parts[j:]))


# ------------------------------------------------------------------ titles
YOUTH_RE = re.compile(
    r"\b(girls?|boys?|pee ?wee|bantam|midget|youth|juvenile|juv[ée]nile|cadet|atom|novice|mini|"
    r"high ?school|hs|jv|junior varsity|years? old|master'?s?|vétéran|veteran|u1\d|u2\d|"
    r"civil[es]?|primaire|secondaire|"
    r"benjamin\w*|cadett?e?s?|minimes?|primaire|kids?|enfants?|filles|gar[cç]ons|wheelchair|1[0-9]\s*(?:&|and)\s*1[0-9])\b",
    re.I)


COLLEGIAL_RE = re.compile(r"coll[ée]gia?l[e]?s?|coll[ée]giaux|\bccaa\b|\bacac\b|\bocaa\b|c[ée]gep", re.I)
COLLEGE_TEAM_RE = re.compile(r"c[ée]gep|c[ée]ge\b|coll[eè]ge|college|\bcol\b|polytech", re.I)


def sex_from(text: str):
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    if re.search(r"\b(women|womens|woman|femmes?|feminin|femmin|f)\b|\bf_", t):
        return "F"
    if re.search(r"\b(men|mens|man|hommes?|masculin|m)\b|\bh_|\bm_", t):
        return "M"
    return None


def dist_from(text: str):
    t = text.replace(",", ".")
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:miles?|mi\b|mile)", t, re.I)
    if m:
        return round(float(m.group(1)) * 1.609344, 3)
    m = re.search(r"(\d+(?:\.\d+)?)\s*k(?:m|ilom\w*)?(?![A-Za-z])", t, re.I)
    if m:
        return float(m.group(1))
    m = re.search(r"\b(\d{3,5})\s*(?:m(?:eter|etre)?s?\b)", t, re.I)
    if m:
        v = float(m.group(1))
        if v >= 1000:
            return v / 1000
    return None


# ------------------------------------------------------------------ team mapping with logged fallback
_PREFIX_CACHE: dict = {}
LOCAL_FALLBACK: dict = {}      # raw team -> (code, how)


def _variants(key: str):
    v = [key]
    for pat in (r"^UNIVERSITY OF (.+)$", r"^U OF (.+)$", r"^U (.+)$", r"^UNIVERSITE DE (.+)$", r"^UNIVERSITE (.+)$",
                r"^UNIV DE (.+)$", r"^UNIV (.+)$", r"^UNIVERSITE DU (.+)$", r"^THE (.+)$", r"^UNI (.+)$"):
        m = re.match(pat, key)
        if m:
            v.append(m.group(1))
    for suf in (" UNIVERSITY", " UNIV", " UNIVERSITE", " UNI", " U", " VARSITY", " VARSITY REDS", " ATHLETICS"):
        if key.endswith(suf):
            v.append(key[: -len(suf)])
    return v


def resolve_team(raw: str, meet_slug: str):
    """map_team first; if it says non-U SPORTS, try name variants ('X University', 'University of X',
    'U X') and then a prefix match for truncated strings (the Hy-Tek column is cut at ~16 chars).
    Returns (code, is_usports, how) with how in map_team|variant|prefix|none."""
    code, us = map_team(raw, meet_slug)
    if us:
        return code, us, "map_team"
    key = normalise_team(raw)
    if not key:
        return code, us, "none"
    for v in _variants(key)[1:]:
        if v in ALIAS_TO_CODE:
            return ALIAS_TO_CODE[v], 1, "variant"
    if len(key) >= 5 and key not in ("UNATTACHED", "UNIVERSITY", "UNIVERSITY O", "UNIV", "UNIVERSITE"):
        if key in _PREFIX_CACHE:
            hit = _PREFIX_CACHE[key]
        else:
            cands = [key] + _variants(key)[1:]
            codes = {c for a, c in ALIAS_TO_CODE.items() for k in cands if len(k) >= 5 and a.startswith(k) and len(a) > len(k)}
            hit = next(iter(codes)) if len(codes) == 1 else None
            _PREFIX_CACHE[key] = hit
        if hit is not None:
            return hit, 1, "prefix"
    return code, us, "none"


# ------------------------------------------------------------------ misc
def expected_pace_ok(dist_km, winner_s):
    """Winner pace between 2:35/km and 6:00/km."""
    if not dist_km or not winner_s:
        return None
    pace = winner_s / dist_km
    return 155 <= pace <= 360


def slug(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")
