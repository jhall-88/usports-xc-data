"""Shared helpers for the html/txt results parsers.

Nothing here touches the disk except read_text(). Rows are plain dicts with the
contract keys; the html part (parts/html.py) turns them into CSVs.
"""
from __future__ import annotations

import re
import sys
import unicodedata
from pathlib import Path

from xc_data.parse.paths import ROOT
from xc_data.teams import map_team, normalise_team, ALIAS_TO_CODE

COLS = ["race_id", "place", "name_raw", "first", "last", "team_raw", "team_code",
        "time_s", "status", "bib", "year_of_eligibility", "is_usports"]

TIME_RE = re.compile(r"^(?:(\d{1,2}):)?(\d{1,2}):(\d{2})(?:\.(\d{1,3}))?\*?$")
DOT_TIME_RE = re.compile(r"^(\d{1,2})\.(\d{2})(?:\.(\d{1,2}))?$")   # HY-TEK "18.05" = 18:05


def read_text(path) -> str:
    """Read a downloaded file. Tries utf-8 first, falls back to cp1252."""
    b = Path(path).read_bytes()
    for enc in ("utf-8", "cp1252"):
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            continue
    return b.decode("utf-8", errors="replace")


def parse_time(s, dot=False):
    """'1:02:03.4' / '24:16' / '24:16*' -> seconds (float) or None."""
    if s is None:
        return None
    s = str(s).strip().rstrip("*").strip()
    if not s:
        return None
    m3 = re.match(r"^(\d{2}):(\d{2}):(\d{2})$", s)
    if m3 and int(m3.group(1)) >= 10:
        # 'mm:ss:cc' typo (e.g. Don Mills 2017 '28:49:39'): >=10 'hours' is impossible, read as mm:ss.cc
        return float(int(m3.group(1)) * 60 + int(m3.group(2))) + int(m3.group(3)) / 100
    m = TIME_RE.match(s)
    if m:
        h, mi, se, fr = m.groups()
        if h is not None:
            tot = int(h) * 3600 + int(mi) * 60 + int(se)
        else:
            tot = int(mi) * 60 + int(se)
        if fr:
            tot += float("0." + fr)
        return float(tot)
    if dot:
        m = DOT_TIME_RE.match(s)
        if m:
            mi, se, fr = m.groups()
            return float(int(mi) * 60 + int(se)) + (float("0." + fr) if fr else 0.0)
    return None


def is_time(tok, dot=False):
    return parse_time(tok, dot) is not None


# --- team mapping ---------------------------------------------------------
_NORM_ALIASES = sorted(ALIAS_TO_CODE, key=len, reverse=True)
# raw (normalised) string seen in html results -> existing alias in teams.py
TRUNC_EXTRA = {
    "LAURENTIAN UNIVE": "LAURENTIAN", "SASKATCHEWAN HUS": "SASKATCHEWAN", "ST F X": "ST FX",
    "U N B": "UNB", "U OF M": "MANITOBA", "WLU": "LAURIER", "UNIV OF WINDSOR": "WINDSOR",
    "U OF WINDSOR": "WINDSOR", "U OF GUELPH": "GUELPH", "U OF TORONTO": "TORONTO", "U OF WATERLOO": "WATERLOO",
    "U OF OTTAWA": "OTTAWA", "U OF WESTERN ONTARIO": "WESTERN", "WESTERN ONTARIO": "WESTERN",
    "UNIVERSITY OF WESTERN ONTARIO": "WESTERN", "MCMASTER UNIVERSITY": "MCMASTER",
    "QUEEN S UNIVERSITY": "QUEENS", "NIPPISSING UNIVERSITY": "NIPISSING", "ST MARY S U": "STMU",
    "MEMORIAL U": "MEMORIAL", "U DE MONCTON": "MONCTON", "UNIV DE MONCTON": "MONCTON",
    "ACADIA UNIVERSITY": "ACADIA", "DALHOUSIE UNIVERSITY": "DALHOUSIE", "ST FRANCIS XAVIER": "STFX",
    "U DE SHERBROOKE": "SHERBROOKE", "UNIV OF CALGARY": "CALGARY", "ST THOMAS UNIVERSITY": "ST THOMAS",
    "UNIVERSITY OF OTTAWA": "OTTAWA", "OTTAWA": "OTTAWA", "UNIVERSITY OF GUELPH": "GUELPH",
    "UNIVERSITY OF MANITOBA": "MANITOBA", "UNIVERSITY OF TORONTO": "TORONTO", "UNIVERSITY OF WATERLOO": "WATERLOO",
    "WILFRID LAURIER UNIVERSITY": "WILFRID LAURIER", "BROCK UNIVERSITY": "BROCK", "YORK UNIVERSITY": "YORK",
    "RYERSON UNIVERSITY": "RYERSON", "CALGARY": "CALGARY", "THOMPSON RIVERS UNIVERSITY": None, "BRITISH COLUMBIA": "UBC", "UNIVERSITY OF BRITISH COLUMBIA": "UBC",
    "UBC OKANAGAN HEAT": "UBC OKANAGAN",
    "LAURENTIAN VOYAGUERS": "LAURENTIAN", "DALHOUSIE UNIVERISTY": "DALHOUSIE", "DALHOUSIE UNIVERISITY": "DALHOUSIE", "UNIVERSIT DE SHERBROOKE": "SHERBROOKE",
    "NIPPISING LAKERS": "NIPISSING", "UNIVERSITY OF WESTERN ONT": "WESTERN", "U P E I": "UPEI", "U PEI": "UPEI",
    "U P E I PANTHERS": "UPEI", "PATRIOTES UQTR": "UQTR", "UQTR PATRIOTES": "UQTR", "SHERBROOKE VERT ET OR": "SHERBROOKE",
    "ST FRANCIS XAVIER X MEN X WOMEN": "STFX", "MONTR AL CARABINS": "MONTREAL", "LAVAL ROUGE ET OR": "LAVAL",
    "UNIVERSITY DE MONCTON": "MONCTON", "MONCTON AIGLES BLEU": "MONCTON", "MONCTON AIGLES BLEUS": "MONCTON",
    "MCGILL MARTLETS REDMEN": "MCGILL", "MEMORIAL SEA HAWKS": "MEMORIAL", "ST MARY S HUSKIES": "ST MARY S",
    "UQAM CITADINS": "UQAM", "ALGOMA THUNDERBIRDS": "ALGOMA", "ST THOMAS TOMMIES": "ST THOMAS",
    "UNIVERSITE QUEBEC A MONTREAL": "UQAM", "ACADIA AXEMEN AXEWOMEN": "ACADIA", "UNIVERSIT LAVAL": "LAVAL",
    "UNIVERSITE DU QUEBEC A TROIS RIVIERES": "UQTR", "UNIVERSIT DE MONTR AL": "MONTREAL", "UNIVERSITY OF TORONTO TRA": None, "UNIVERSITY OF CALGARY DINOS": "CALGARY",
}
_TE = {normalise_team(k): v for k, v in TRUNC_EXTRA.items() if v}


def team_info(raw, meet_slug=""):
    """(team_code, is_usports) via xc_data.teams.map_team, plus a prefix fallback for
    truncated strings ("Laurentian Unive"). The fallback only fires when map_team
    says non-U SPORTS and the string is a clear prefix of an alias (>=8 chars)."""
    code, us = map_team(raw, meet_slug)
    if us:
        return code, us
    key = normalise_team(raw)
    if key in _TE:
        return ALIAS_TO_CODE[_TE[key]], 1
    stripped = re.sub(r"^(U OF|UNIV OF|UNIVERSITY OF|UNIVERSITE DE|UNIVERSITE|U DE|L)\s+", "", key)
    stripped = re.sub(r"\s+(UNIVERSITY|UNIV|U)$", "", stripped)
    for cand in (stripped, "UNIVERSITY OF " + stripped):
        if cand != key and cand in ALIAS_TO_CODE and stripped:
            return ALIAS_TO_CODE[cand], 1
    if len(key) >= 8:
        for a in _NORM_ALIASES:
            if a.startswith(key) and len(a) >= 8 and a != key:
                return ALIAS_TO_CODE[a], 1
    return "", 0


def is_team_string(s):
    return team_info(s)[1] == 1


# --- names ----------------------------------------------------------------
PARTICLES = {"van", "von", "de", "del", "della", "der", "den", "di", "da", "du", "la", "le", "st", "st.", "mc", "mac", "dos", "des", "bin", "al", "el", "ter", "ten"}


def _tc(s):
    return s.title() if s.isupper() and len(s) > 3 else s


def split_name(raw, order="auto"):
    """Return (first, last, display) for a raw name.

    'Last, First' and 'LAST, First' -> last/first. 'First Last' -> last token(s),
    folding lower-case particles (van den, de) into the surname. order='LF' means
    'Last First' without a comma (Purple Valley)."""
    s = re.sub(r"\s+", " ", (raw or "").strip())
    s = re.sub(r"\s*\((?:[^)]*)\)\s*$", "", s).strip()          # trailing (note)
    if not s:
        return "", ""
    if "," in s:
        last, first = [x.strip() for x in s.split(",", 1)]
        first = re.sub(r",.*$", "", first).strip()
        return _tc(first), _tc(last)
    toks = s.split(" ")
    if len(toks) == 1:
        return "", _tc(toks[0])
    if order == "LF":
        return _tc(" ".join(toks[1:])), _tc(toks[0])
    # all-caps surname leading: "SMITH John" (LAST First)
    if toks[0].isupper() and len(toks[0]) > 1 and not toks[-1].isupper() and order == "auto" and False:
        return _tc(" ".join(toks[1:])), _tc(toks[0])
    i = len(toks) - 1
    while i > 1 and toks[i - 1].lower() in PARTICLES:
        i -= 1
    return _tc(" ".join(toks[:i])), _tc(" ".join(toks[i:]))


def sex_from(text, default=None):
    t = " " + (text or "").lower() + " "
    t = t.replace("'", " ").replace("’", " ")
    if re.search(r"\b(women|womens|woman|female|females|girls?|ladies|femmes?|dames?|filles?|w)\b", t):
        return "F"
    if re.search(r"\b(men|mens|man|male|males|boys?|hommes?|garcons?|m)\b", t):
        return "M"
    return default


def dist_from(text):
    """Distance in km from a title like '8K', '6km', '8000 meters', '5 Kilometers', '4.25km'."""
    t = (text or "").lower()
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:km|k\b|kilomet)", t)
    if m:
        v = float(m.group(1))
        return v if 1 <= v <= 15 else None
    m = re.search(r"(\d{4,5})\s*(?:m\b|meter|metre)", t)
    if m:
        v = int(m.group(1)) / 1000
        return v if 1 <= v <= 15 else None
    return None


def slug(s):
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def make_row(place, name, team, time_s, status="FIN", bib="", year="", meet_slug="", order="auto"):
    first, last = split_name(name, order)
    code, us = team_info(team, meet_slug) if team else ("", 0)
    return dict(place=place, name_raw=re.sub(r"\s+", " ", (name or "").strip()), first=first, last=last,
                team_raw=(team or "").strip(), team_code=code, time_s=time_s, status=status,
                bib=bib, year_of_eligibility=year, is_usports=us)


class Race:
    """A parsed race before validation."""
    def __init__(self, title="", sex=None, dist=None, division="", rows=None, notes=None,
                 keep=True, skip_reason="", src=""):
        self.title = title
        self.sex = sex
        self.dist = dist
        self.division = division
        self.rows = rows if rows is not None else []
        self.notes = notes if notes is not None else []
        self.keep = keep
        self.skip_reason = skip_reason
        self.src = src

    def __repr__(self):
        return f"Race({self.title!r}, {self.sex}, {self.dist}, n={len(self.rows)}, keep={self.keep})"


# Titles that mark races we do not rate (HS / youth / masters / collegial / alumni).
SKIP_TITLE = re.compile(
    r"\b(hs|h\.s\.|high school|highschool|jv|junior varsity|youth|midget|juvenile|bantam|pee ?wee|tyke|"
    r"masters?|alumni|alumnae|grade|kids?|novice|elementary|civil|"
    r"u ?\d{2}|under \d+|\d{1,2}\s*(?:&|and|-|to)\s*\d{1,2}|"
    r"citizen|fun run|family|walk|junior boys|junior girls|senior boys|senior girls|boys|girls)\b",
    re.I)


COLLEGIAL_TITLE = re.compile(r"coll[e\u00e9]gial|c[e\u00e9]gep|ccaa|ocaa|acac|paccwest|pacwest|acaa", re.I)
COLLEGE_TEAM = re.compile(r"\bcollege\b|coll[e\u00e8]ge|c[e\u00e9]gep|\bcc\b|\bacac\b", re.I)
