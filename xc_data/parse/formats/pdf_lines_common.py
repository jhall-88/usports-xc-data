"""Shared helpers for the pdfA parser (2014-2016 PDF results)."""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from xc_data.parse.paths import ROOT
from xc_data.teams import ALIAS_TO_CODE, map_team, normalise_team

TIME_RE = re.compile(r"^\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d+)?$")
TIME_FIND = re.compile(r"\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d+)?")
YEAR_TOK = re.compile(r"^(FR|SO|JR|SR|GR|5Y|E\d|R|XX|[1-5]|\d{2}|\d{4})$", re.I)


def parse_time(s: str):
    """'20:02.44' / '1:03:05' / '25,3' -> seconds (float) or None."""
    s = s.strip().replace(",", ".")
    if not re.match(r"^\d{1,2}:\d{2}(?::\d{2})?(?:\.\d+)?$", s):
        return None
    parts = s.split(":")
    sec = 0.0
    for p in parts:
        sec = sec * 60 + float(p)
    return sec


def is_time(tok: str) -> bool:
    return bool(TIME_RE.match(tok))


def dist_km(label: str):
    """Distance in km from an event label like '6k', '10K', '8km', '7500 Meter', '5 Mile', '6000-METER'."""
    s = label.lower().replace(",", "")
    m = re.search(r"(\d+(?:\.\d+)?)\s*-?\s*(km|k\b|kilometers?)", s)
    if m:
        return float(m.group(1))
    m = re.search(r"(\d+(?:\.\d+)?)\s*-?\s*(meter|metre|m\b)", s)
    if m:
        v = float(m.group(1))
        return round(v / 1000, 3)
    m = re.search(r"(\d+(?:\.\d+)?)\s*-?\s*mile", s)
    if m:
        return round(float(m.group(1)) * 1.609344, 3)
    return None


def sex_of(label: str):
    s = label.upper()
    if re.search(r"WOMEN|WOMAN|GIRL|FEMALE|FEMININ|FEMME|\bFEMME\b|\bF_|\(F\)|\bUNIF\b", s):
        return "F"
    if re.search(r"\bMEN\b|MEN'S|MENS|\bMEN\b|BOY|\bMALE|MASCULIN|HOMME|\bH_|\(H\)|\bUNIH\b", s):
        return "M"
    return None


YOUTH_RE = re.compile(
    r"pee ?wee|midget|bantam|juvenile|juv\b|youth|junior|\bjr\b|master|veteran|vétéran|"
    r"high school|\bhs\b|primaire|cadet|minime|benjamin|\bben\b|puce|colibri|coccinelle|"
    r"age class|novice|u1[0-9]|u20|'?s? ?5k? ?fun|fun run",
    re.I,
)

# ---- team mapping with local supplements (teams.py is read-only) ----
SAFE_TAIL = set("""UN UNI UNIV UNIVE UNIVER UNIVERS UNIVERSI UNIVERSIT UNIVERSITY GOLDEN GAEL GAELS VARSITY BLUE BLUES BLU
MUSTANGS MUSTANG GRYPHONS GRYPHON WARRIORS WARRIOR LANCERS LANCER MARAUDERS MARAUDER THUNDERWOLVES THUNDERWOLV THNDERWL
LIONS LION RAVENS GEE GEES VOYAGERS VOYAGEURS RAMS BADGERS BISONS BISON HUSKIES HUSKIE DINOS PANDAS BEARS VIKES COUGARS
HEAT PRONGHORNS TIGERS AXEMEN SEAHAWKS REDS STINGERS REDBIRDS MARTLETS PATRIOTES CARABINS CITADINS INUK TBIRDS
THUNDERBIRDS SPARTANS VERT ET OR ROUGE UQ TOMMIES VARSITIES VARSITYBLUES XC ATHLETICS""".split())

LOCAL_ALIASES = {
    "ACA": "ACAD", "ACADIA": "ACAD", "SMU": "STMA", "ST MARY S HUSKIES": "STMA", "ST MARYS HUSKIES": "STMA",
    "DALHOUSE": "DALH", "DALHOUSE TIGERS": "DALH", "DALHOUSIE UN": "DALH", "DAL": "DALH", "DALHOUSIE UNIVERSITY": "DALH",
    "ST FRANCIS XAVIER": "STFX", "ST FRANCIS X": "STFX", "ST FRANCIS": "STFX", "ST FRANCIS XAV": "STFX",
    "ST THOMAS TOMMIES": "STTH", "STU": "STTH", "ST THOMAS": "STTH",
    "MEMORIAL UNIVERSITY SEAHAWKS": "MEM", "MEMORIAL UNIV": "MEM",
    "UNB VARSITY REDS": "UNB", "UNB REDS": "UNB", "UNIVERSITY OF NEW BRUNSWICK": "UNB",
    "UOFA": "ALBE", "U OF A": "ALBE", "U OF ALBERTA": "ALBE", "UOF ALBERTA": "ALBE", "UNIV OF ALBERTA": "ALBE", "UNIV OF ALBERT": "ALBE",
    "U OF CALGARY": "CALG", "U CALGARY": "CALG", "UNIV OF CALGARY": "CALG", "CALGARY DINOS": "CALG", "UOF CALGARY": "CALG",
    "U OF SASKATCHEWAN": "SASK", "UOF SASKATCHEWAN": "SASK", "HUSKIES": "SASK", "USASK HUSKIES": "SASK",
    "U OF MANITOBA": "MANI", "UOF MANITOBA": "MANI", "BISONS": "MANI",
    "U OF REGINA": "REGI", "UOF REGINA": "REGI", "REGINA": "REGI",
    "U OF TORONTO": "TORO", "UNIV OF TORONTO": "TORO", "UNIVERSITY OF TORONT": "TORO", "UNIV OF TORONT": "TORO",
    "U OF T": "TORO", "UNIV TORONTO": "TORO", "TORONTO VARSITY BLUE": "TORO", "TORONTO VARSITY BLUES": "TORO",
    "UNIVERSITY OF WATERL": "WATE", "UNIV OF WATERLOO": "WATE", "WATERLOO WARRIORS": "WATE", "WARRIORS": "WATE",
    "WILFRID LAURIER UNIV": "WLAU", "WILFRID LAURIER": "WLAU", "WLU": "WLAU", "LAURIER": "WLAU",
    "QUEEN S GOLDEN GAEL": "QUEE", "QUEEN S GOLDEN GAELS": "QUEE", "QUEENS UNIVERSITY": "QUEE", "QUEEN S EXH": "QUEE",
    "QUEEN S UNIVERSITY": "QUEE",
    "UNIVERSITY OF OTTAWA": "OTTA", "UNIV OF OTTAWA": "OTTA", "U OF OTTAWA": "OTTA", "OTTAWA LIONS": "OTTA",
    "OTTAWA GEE GEES": "OTTA",
    "LAKEHEAD THUNDERWOLV": "LAKE", "LAKEHEAD THNDERWL": "LAKE", "LAKEHEAD UNIVERSITY": "LAKE",
    "MCMASTER MARAUDER": "MCMA", "MCMASTER UNIVERSITY": "MCMA", "MCMASTER": "MCMA",
    "LAURENTIAN UNIVE": "LAUR", "LAURENTIAN VOYAGER": "LAUR", "LAURENTIAN VOYAGERS": "LAUR",
    "WESTERN UNIVERSITY": "WEST", "UNIV OF WESTERN ONTARIO": "WEST", "WESTERN ONTARIO": "WEST", "WESTERN MUSTANGS": "WEST",
    "WESTERN UNIV": "WEST", "UWO": "WEST",
    "YORK LIONS": "YORK", "YORK UNIVERSITY": "YORK", "UNIVERSITY OF WINDSOR": "WIND", "WINDSOR LANCERS": "WIND",
    "WINDSOR": "WIND", "U OF WINDSOR": "WIND",
    "BROCK UNIVERSITY": "BROC", "BROCK": "BROC", "UNIVERSITY OF GUELPH": "GUEL", "GUELPH": "GUEL",
    "RYERSON RAMS": "RYER", "RYERSON UNIVERSITY": "RYER",
    "UNIVERSITY OF VICTORIA": "VICT", "U OF VICTORIA": "VICT", "UNIV VICTORIA BC": "VICT", "U VICTORIA": "VICT",
    "UNIVERSITY OF LETHBRIDGE": "LETH", "LETH": "LETH",
    "UNIVERSITY OF BRITISH COLUMBIA": "", "BRITISH COLUMB": "", "BRITISH COLUMBIA": "", "UBC": "",
    "TRINITY WESTERN": "TRIN", "TRINITY WESTERN UNIV": "TRIN", "TWU": "TRIN",
    "CAPE BRETON": "CAPE", "CAPE BRETON UNIVERSITY": "CAPE", "CBU": "CAPE", "CAPE BRETON CAPERS": "CAPE",
    "MOUNT ALLISON": "", "MOUNT ALLISON MOUNTIES": "",
    "MONCTON": "MONC", "UNIV DE MONCTON": "MONC", "UNIVERSITE DE MONCTON": "MONC", "U DE MONCTON": "MONC",
    "U MCGILL": "MCGI", "UNIVERSITE MCGILL": "MCGI", "MCGILL UNIV": "MCGI", "MCGILL UNIVERSITY": "MCGI", "UNIVERSITE LAVAL": "LAVA",
    "U LAVAL": "LAVA", "LAVAL ROUGE ET OR": "LAVA", "UNIVERSITE DE SHERBROOKE": "SHER", "U SHERBROOKE": "SHER",
    "SHERBROOKE VERT OR": "SHER", "SHERBROOKE VERT ET OR": "SHER", "UNIVERSITE DE MONTREAL": "UdeM", "UDEM": "UdeM",
    "UNIVERSITE DE MONTRE": "UdeM", "UNIVERSITE DE MONTR": "UdeM", "UNIV DE MONTREAL": "UdeM", "U DE M": "UdeM",
    "CLUB UDEM": "UdeM", "U UDEM": "UdeM", "UQAC INUK": "", "U QUEBEC A TROIS RIVIERES": "UQTR",
    "U QUEBEC A TROIS RIVIE": "UQTR", "UNIVERSITE DU QUEBEC A TROIS RIVIERES": "UQTR", "UQTR PATRIOTES": "UQTR",
    "U QUEBEC A MONTREAL": "UQAM", "UQAM CITADINS": "UQAM", "U QUEBEC A MONTRE": "UQAM",
    "UQAC": "", "U QUEBEC A CHICOUTIMI": "", "UQAC INUK": "", "INUK": "",
    "CONCORDIA STINGERS": "CONC", "CONCORDIA UNIVERSITY": "CONC", "U CONCORDIA": "CONC", "CONCORDIA": "CONC",
    "CARLETON RAVENS": "CARL", "CARLETON UNIVERSITY": "CARL", "U CARLETON": "CARL",
    "NIPISSING LAKERS": "", "NIPISSING UNIVERSITY": "", "TRENT UNIVERSITY": "", "TRENT": "", "ALGOMA U": "", "ALGOMA": "",
    "UPEI PANTHERS": "UPEI", "PEI": "UPEI", "UNIVERSITY OF PEI": "UPEI",
    "U ALBERTA": "ALBE", "ALBERTA PANDAS": "ALBE", "UBCO HEAT": "UBCO", "UBC OKANAGAN": "UBCO",
    "MOUNT ROYAL UNIVERSITY": "", "MRU": "",
    "U N B": "UNB", "MGILL": "MCGI", "MCGILL REDMEN": "MCGI", "DU QC A TROIS RIVIERES": "UQTR", "DU QC A MONTREAL": "UQAM",
    "DU QC A CHICOUTIMI": "", "DE SHERBROOKE": "SHER", "CARABINS UNIVERSITE": "UdeM", "PATRIOTES UQTR": "UQTR",
    "UQAC DE L INUK": "", "LAKEHEAD THNDRWOLVES": "LAKE", "LAURENTIAN VOYAGUERS": "LAUR", "NIPPISSING UNIVE": "",
    "ACADIA UNIVERSITY AXEWOMEN": "ACAD", "ACADIA UNIVERSITY": "ACAD", "STFX WOMEN": "STFX", "STFX MEN": "STFX",
    "U DE M AIGLES BLEUS": "MONC", "AIGLES BLEUS": "MONC", "UNIVERSITE DE MONCTON AIGLES BLEUS": "MONC",
    "UNIVERSITY OF NEW BRUNSWICK": "UNB", "UNB FREDERICTON": "UNB", "MUN": "MEM", "UDEM": "UdeM",
}
# context-specific aliases (meet slug substring -> {normalised raw: code}); '' = U SPORTS school without code
MEET_ALIASES = {
    "don-mills": {"WARRIORS": "WATE", "GOLDEN HAWKS": "WLAU", "UNIVERSITY OF WA": "WATE"},
    "stewart-cup": {"HUSKIES": "SASK", "BISONS": "MANI", "COUGERS": "REGI", "COUGARS": "REGI", "U OF C ATHLE": "CALG",
                    "PANDAS": "ALBE", "DINOS": "CALG"},
}
# codes that are blank but U SPORTS ('' means U SPORTS school without Athlete Version code)
_BLANK_USPORTS = {k for k, v in LOCAL_ALIASES.items() if v == ""}
# these ambiguous keys are deliberately NOT treated as U SPORTS in my table
for _k in ("HUSKIES", "BISONS", "REGINA", "MOUNT ROYAL UNIVERSITY", "MRU", "TRENT", "INUK", "UQAC INUK", "LETH",
           "PEI", "WARRIORS", "ALGOMA", "UBC"):
    pass

SUPPLEMENT_USED: dict[str, tuple[str, int]] = {}


def map_team2(raw: str, slug: str = "") -> tuple[str, int]:
    """teams.map_team first; then local supplements (truncation/abbreviation handling)."""
    raw = (raw or "").strip()
    if not raw:
        return "", 0
    if "intrasquad" in slug or "intra-squad" in slug or "intra-squad" in slug:
        return "WEST", 1
    if "running-room-grand-prix" in slug:   # ACAC college-league meet in Alberta (UofA-Augustana host); LAKE/LETH/CUE are colleges
        return "", 0
    code, us = map_team(raw, slug)
    if us:
        return code, us
    key = normalise_team(raw)
    if not key:
        return "", 0
    for ms, tbl in MEET_ALIASES.items():
        if ms in slug and key in tbl:
            r = (tbl[key], 1)
            SUPPLEMENT_USED[raw] = r
            return r
    # direct local alias (skip the ambiguous single-word ones unless the meet is domestic: handled by caller)
    if key in LOCAL_ALIASES and key not in AMBIG:
        r = (LOCAL_ALIASES[key], 1)
        SUPPLEMENT_USED[raw] = r
        return r
    # truncated name: key is a prefix of a full alias (>= 8 chars to avoid false hits)
    if len(key) >= 8:
        hits = {c for a, c in ALIAS_TO_CODE.items() if a.startswith(key) and len(a) >= len(key)}
        hits |= {c for a, c in LOCAL_ALIASES.items() if a.startswith(key) and a not in AMBIG}
        if len(hits) == 1:
            c = hits.pop()
            SUPPLEMENT_USED[raw] = (c, 1)
            return c, 1
    # alias + safe tail words (e.g. 'DALHOUSIE UN', 'QUEEN S GOLDEN GAEL')
    toks = key.split()
    for n in range(len(toks) - 1, 0, -1):
        head, tail = " ".join(toks[:n]), toks[n:]
        if all(t in SAFE_TAIL or t.isdigit() for t in tail):
            if head in ALIAS_TO_CODE and head not in AMBIG:
                SUPPLEMENT_USED[raw] = (ALIAS_TO_CODE[head], 1)
                return ALIAS_TO_CODE[head], 1
            if head in LOCAL_ALIASES and head not in AMBIG:
                SUPPLEMENT_USED[raw] = (LOCAL_ALIASES[head], 1)
                return LOCAL_ALIASES[head], 1
    return "", 0


# Single words that are ambiguous outside their conference context
AMBIG = {"HUSKIES", "BISONS", "REGINA", "MRU", "MOUNT ROYAL UNIVERSITY", "TRENT", "INUK", "UQAC INUK", "LETH",
         "PEI", "WARRIORS", "ALGOMA", "UBC", "WINDSOR", "GUELPH", "BROC", "BROCK", "MCMASTER", "MONCTON", "CONCORDIA",
         "LAURIER", "DAL", "SMU", "STU", "UQAC"}
# the ones teams.py already maps (e.g. DAL, SMU, STU, UQAC, GUELPH...) never reach LOCAL_ALIASES. Ambiguous extras
# (HUSKIES etc.) stay unmapped, so they appear in the gaps file.


def name_split(name: str) -> tuple[str, str]:
    """'Last, First' -> (first, last); 'First Last' -> (first, last)."""
    name = re.sub(r"\s+", " ", name).strip()
    if "," in name:
        last, first = [x.strip() for x in name.split(",", 1)]
        return first, last
    toks = name.split(" ")
    if len(toks) == 1:
        return "", toks[0]
    return toks[0], " ".join(toks[1:])


def name_display(first: str, last: str) -> str:
    return f"{first} {last}".strip()


@dataclass
class Row:
    place: int | None
    name_raw: str
    first: str
    last: str
    team_raw: str
    time_s: float | None
    status: str = "FIN"
    bib: str = ""
    year: str = ""


@dataclass
class Race:
    sex: str | None
    label: str
    distance_km: float | None
    rows: list = field(default_factory=list)
    division: str = ""
    skip_reason: str = ""
    notes: list = field(default_factory=list)
    unplaced: int = 0


def slugify(s: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")
    return s


COLLEGIAL_RE = re.compile(r"coll[eé]gial|\bcoll\b|college\b|\bccaa\b|c[eé]gep|collf|collh|\bcol\b", re.I)
