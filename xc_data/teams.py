"""Map raw team strings from results to U SPORTS team codes.

The alias table is `data/ref/team_aliases.csv` (one row per normalised alias):

    alias_normalised, team_code, team_name, conference, is_usports, context, notes

- `is_usports = 1`: a U SPORTS team (Athlete Version codes from
  data/ref/xc_universities.csv, plus merge-step codes UBC, NIPI, TREN, ALGO,
  UQAC, RMC, MTA, MACE, TRU, MRU, UQAR, UQO for schools missing from that file).
- `is_usports = 0`: a string that looks like a school but is a club, alumni
  group, college or "unattached". Listed so the fuzzy rules below can't map it.
- `is_usports` blank: ambiguous (e.g. Hy-Tek's truncated "University o"). The
  merge step infers these per athlete from the same season.
- `context = us_meet_unsafe`: the alias also names a US school (Western,
  Concordia, St. Mary's, Carleton ...). At a US meet it is not trusted; the
  merge step can still resolve it from teammates who raced in Canada.

Lookup order in `resolve_team`: meet override -> exact alias -> variant (strip
"University of", mascot tails, "EXH" ...) -> unique prefix of an alias (Hy-Tek
truncates team names at ~12-20 characters). Variant and prefix rules never
resolve to an unsafe alias at a US meet, and prefixes are not used there at all
unless they are long (>= 12 characters) and land on a safe alias. Last, a
guest prefix ("Z DALHOUSIE", 2012 CIS) or a rookie / class tag ("DAL R",
"R YORK") is stripped and the rest looked up exactly (`strip_tags`).

Strings are normalised (mojibake and U+FFFD repaired, accents stripped, upper
case, punctuation to spaces, leading bib numbers dropped) before lookup.
Anything not resolved is non-U SPORTS (club, college, unattached, NCAA, unknown).
"""
from __future__ import annotations

import csv
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

ALIAS_CSV = Path(__file__).resolve().parents[1] / "data/ref/team_aliases.csv"

# Meet-specific overrides (meet slug substring -> {normalised raw: (code, is_usports)}; "*" = every row).
# Augustana / Running Room Grand Prix are ACAC college meets: "STMU" is St. Mary's University Calgary,
# "LAKE" Lakeland College, "LETH" Lethbridge College, "CUE" Concordia Edmonton.
# Western's intrasquads split the team into ROOKIES / VETERANS.
# Don Mills and the Stewart Cup print mascots only.
MEET_OVERRIDES: dict[str, dict[str, tuple[str, int]]] = {
    "augustana": {"*": ("", 0)},
    "running-room-grand-prix": {"*": ("", 0)},
    "intrasquad": {"ROOKIES": ("WEST", 1), "VETERANS": ("WEST", 1), "ROOKIE": ("WEST", 1), "VETERAN": ("WEST", 1)},
    "intra-squad": {"ROOKIES": ("WEST", 1), "VETERANS": ("WEST", 1), "ROOKIE": ("WEST", 1), "VETERAN": ("WEST", 1)},
    "don-mills": {"WARRIORS": ("WATE", 1), "GOLDEN HAWKS": ("WLAU", 1), "UNIVERSITY OF WA": ("WATE", 1),
                  # 2012-13 Don Mills (backfill): mascots only. Badgers = Brock, Paladins = RMC, Gaels = Queen's
                  # (Liane Girard is QUEEN'S GAELS at the 2013 OUA champs).
                  "BADGERS": ("BROC", 1), "PALADINS": ("RMC", 1), "GAELS": ("QUEE", 1)},
    "stewart-cup": {"HUSKIES": ("SASK", 1), "BISONS": ("MANI", 1), "COUGERS": ("REGI", 1), "COUGARS": ("REGI", 1),
                    "U OF C ATHLE": ("CALG", 1), "PANDAS": ("ALBE", 1), "DINOS": ("CALG", 1)},
    "bison-time-trial": {"U OF M": ("MANI", 1)},
    "bisons-time-trial": {"U OF M": ("MANI", 1)},
    # Hargett Harrison 2012 (Oakland, Michigan; a US meet): 'Western Universi' is Western (Ontario). The runners
    # (Blackney, Balestrini, Parrot-Migas ...) are the Mustangs on the 2012 Mustang Open results (backfill parser note).
    "hargett-harrison": {"WESTERN UNIVERSI": ("WEST", 1)},
}

# Region overrides: in Atlantic Canada (AUS meets and meets in NS/NB/PE/NL) "UdeM" is the Universite de Moncton.
REGION_OVERRIDES: dict[str, dict[str, tuple[str, int]]] = {
    "ATL": {"UDEM": ("MONC", 1), "U DE M": ("MONC", 1), "UDM": ("MONC", 1),
            "UNIVERSITE DE MO": ("MONC", 1)},       # Hy-Tek truncation at AUS league meets (2011 Dal Open)
}

# Tail words that can be dropped from a team string without changing the school.
SAFE_TAIL = set("""UN UNI UNIV UNIVE UNIVER UNIVERS UNIVERSI UNIVERSIT UNIVERSITY UNIVERSITE U GOLDEN GAEL GAELS VARSITY
BLUE BLUES MUSTANGS MUSTANG GRYPHONS GRYPHON WARRIORS WARRIOR LANCERS LANCER MARAUDERS MARAUDER THUNDERWOLVES
THUNDERWOLV THNDERWL THNDRWOLVES LIONS LION RAVENS RAVEN GEE GEES VOYAGERS VOYAGEURS VOYAGUERS RAMS BADGERS BISONS BISON
HUSKIES HUSKIE DINOS PANDAS BEARS VIKES COUGARS COUGAR HEAT PRONGHORNS TIGERS TIGER AXEMEN AXEWOMEN SEAHAWKS SEA HAWKS
REDS STINGERS REDBIRDS MARTLETS REDMEN PATRIOTES CARABINS CITADINS INUK INUKS TBIRDS THUNDERBIRDS SPARTANS VERT ET OR
ROUGE TOMMIES PANTHERS CAPERS MOUNTIES AIGLES BLEUS BLEU EXCALIBUR PALADINS GRIFFINS WOLFPACK XC EXH X MEN WOMEN
AND CANADA""".split())
_PREFIX_RE = re.compile(r"^(THE|L|UNIVERSITY OF|UNIV OF|U OF|UOF|UNIVERSITE DE|UNIVERSITE DU|UNIVERSITE|UNIV DE|UNIV|"
                        r"U DE|U|UNI|UNIVERSITY)\s+")
# Guest / class tags glued to a team string in 2010-2013 files (tried only when nothing else matched):
# - a leading "Z " marks a guest / non-scoring runner at the 2012 CIS championships ("Z DALHOUSIE"); the runner
#   is still a U SPORTS athlete of that school;
# - rookie and class tags: "DAL-R", "R York" (2012 OUA), "(R)", "FR"/"SO"/"JR"/"SR"/"GR"/"RS", "E1".."E5".
# The remainder must map exactly (alias or variant, never a prefix) to a U SPORTS team, so "Z UNATTACHED",
# "Z WINDSOR ALUM" or "LIONS GATE R" stay non-U SPORTS.
GUEST_PREFIX = {"Z"}
CLASS_TAGS = {"R", "RS", "FR", "SO", "JR", "SR", "GR", "ROOKIE", "E1", "E2", "E3", "E4", "E5"}
_NO_PREFIX = {"UNATTACHED", "UNIVERSITY", "UNIVERSITE", "UNIV", "UNIVERSITY O", "UNIVERSITY D", "UNIVERSITE D",
              "UNIVERSITY OF", "UNIVERSITE DE", "UNIVERSITE DU", "COLLEGE", "CEGEP"}


def _fix_mojibake(s: str) -> str:
    if "Ã" in s or "Â" in s:
        try:
            return s.encode("latin-1").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    return s


def normalise_team(raw) -> str:
    if raw is None:
        return ""
    s = _fix_mojibake(str(raw))
    s = s.replace("�", "E")          # 2015-16 CIS files: 'Universit� de Sherbrooke'
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = re.sub(r"[^A-Za-z0-9]+", " ", s).strip().upper()
    s = re.sub(r"^\d+\s+(?=[A-Z])", "", s)  # bib number glued to the team ('117 McMaster Marauders')
    if s.isdigit():
        return ""                           # a bib in the team column (2011 Vic Matthews, one 2015 AUS row): no team
    return s


@lru_cache(maxsize=1)
def _table() -> dict[str, dict]:
    out = {}
    with ALIAS_CSV.open(newline="") as f:
        for r in csv.DictReader(f):
            out[r["alias_normalised"]] = dict(code=r["team_code"], isu=r["is_usports"],
                                             unsafe=r["context"] == "us_meet_unsafe",
                                             name=r["team_name"], conference=r["conference"])
    return out


@lru_cache(maxsize=1)
def teams() -> dict[str, tuple[str, str]]:
    """team_code -> (team_name, conference) for every U SPORTS code in the table."""
    return {v["code"]: (v["name"], v["conference"]) for v in _table().values() if v["isu"] == "1"}


def _alias_to_code() -> dict[str, str]:
    return {a: v["code"] for a, v in _table().items() if v["isu"] == "1"}


ALIAS_TO_CODE: dict[str, str] = _alias_to_code()      # kept for the parsers


def _is_us(meet_type: str) -> bool:
    return meet_type == "us_meet"


def _variants(key: str) -> list[str]:
    out = []
    k = key
    for _ in range(3):
        m = _PREFIX_RE.match(k)
        if not m:
            break
        k = k[m.end():]
        out.append(k)
    toks = key.split()
    for n in range(len(toks) - 1, 0, -1):
        if all(t in SAFE_TAIL or t.isdigit() for t in toks[n:]):
            head = " ".join(toks[:n])
            out.append(head)
            m = _PREFIX_RE.match(head)
            if m:
                out.append(head[m.end():])
    seen, res = set(), []
    for v in out:
        if v and v not in seen and v != key:
            seen.add(v)
            res.append(v)
    return res


@lru_cache(maxsize=50000)
def resolve_team(raw, meet_slug: str = "", meet_type: str = "", region: str = "") -> tuple[str, int | None, str]:
    """(team_code, is_usports, how). is_usports is None for an ambiguous string.

    how: blank | override | alias | variant | prefix | guest_prefix | class_tag | ambiguous | unsafe | nonus | none
    'unsafe' means the string names a U SPORTS team in Canada but the meet is a
    US meet, so it was not trusted (returns the candidate code with is_usports 0).
    """
    key = normalise_team(raw)
    for ms, over in MEET_OVERRIDES.items():
        if ms in meet_slug:
            if "*" in over:
                return over["*"][0], over["*"][1], "override"
            if key in over:
                return over[key][0], over[key][1], "override"
    if not key:
        return "", 0, "blank"
    if key in REGION_OVERRIDES.get(region, {}):
        c, u = REGION_OVERRIDES[region][key]
        return c, u, "override"
    tbl = _table()
    us = _is_us(meet_type)

    def hit(a, how):
        v = tbl[a]
        if v["isu"] == "":
            return "", None, "ambiguous"
        if v["isu"] == "0":
            return "", 0, "nonus"
        if us and v["unsafe"]:
            return v["code"], 0, "unsafe"
        return v["code"], 1, how

    if key in tbl:
        return hit(key, "alias")
    for v in _variants(key):
        if v in tbl and tbl[v]["isu"] == "1":
            return hit(v, "variant")
    if key not in _NO_PREFIX and len(key) >= (12 if us else 8):
        cands = [a for a, v in tbl.items() if a.startswith(key) and len(a) > len(key)]
        codes = {tbl[a]["code"] for a in cands if tbl[a]["isu"] == "1" and not (us and tbl[a]["unsafe"])}
        others = [a for a in cands if tbl[a]["isu"] != "1"]
        if len(codes) == 1 and not others:
            return codes.pop(), 1, "prefix"
    tagged = strip_tags(key)
    if tagged:
        rest, how = tagged
        for v in [rest] + _variants(rest):
            if v in tbl and tbl[v]["isu"] in ("1", ""):       # U SPORTS, or ambiguous ('Z NEW BRUNSWICK')
                return hit(v, how)
    return "", 0, "none"


def strip_tags(key: str) -> tuple[str, str] | None:
    """('DALHOUSIE', 'guest_prefix') for 'Z DALHOUSIE'; ('DAL', 'class_tag') for 'DAL R' / 'R YORK'; else None."""
    toks = key.split()
    if len(toks) < 2:
        return None
    if toks[0] in GUEST_PREFIX:
        return " ".join(toks[1:]), "guest_prefix"
    if toks[-1] in CLASS_TAGS:
        return " ".join(toks[:-1]), "class_tag"
    if toks[0] in CLASS_TAGS:
        return " ".join(toks[1:]), "class_tag"
    return None


def map_team(raw, meet_slug: str = "", meet_type: str = "", region: str = "") -> tuple[str, int]:
    """Return (team_code, is_usports) for a raw team string (ambiguous -> ('', 0))."""
    code, isu, how = resolve_team(raw, meet_slug, meet_type, region)
    if isu != 1:
        return "", 0
    return code, 1
