"""Athlete matching: give every result row a stable `athlete_id`.

U SPORTS rows (is_usports == 1) get careful matching:

1. Name key. Accents, case, apostrophes, hyphens and spaces are stripped,
   "LAST, First" is turned round, trailing class tags (FR/SO/JR/SR/GR/RS) are
   dropped. The key is first + last glued together ("Jean-Simon Desgagnés" ->
   "jeansimondesgagnes"), so a missing hyphen or a different first/last split
   ("Jan Erik | Naess" vs "Jan | Erik Naess") gives the same key. Names with a
   garbled character (U+FFFD in the 2015-16 CIS files) are repaired against the
   clean keys of the same sex when exactly one fits.
2. Exact links. Rows with the same sex + key are one person across races and
   seasons, with team history as the evidence: the same key on two different
   teams in the same season is two people; a later season continues the person
   whose last team matches, or (one person, one team) is a transfer. Two rows
   with the same key in the same race (Don Mills lists a few runners twice,
   different bibs) are two athlete_ids.
3. Fuzzy links between the resulting people (same sex): a one-letter typo,
   a short first name (Matt / Matthew), a missing part of a hyphenated surname,
   or first and last swapped. Pairs that ever raced in the same race are never
   linked. A pair is auto-merged only when it shares a team in the same or an
   adjacent season and merging creates no same-season team conflict; every
   other candidate goes to the review list with its evidence.
   Three more candidate kinds are found within blocks of the same first name or the same surname:
   `typo2` (edit distance 2 on one part: 'Fransceca' / 'Francesca',
   'Kimmer' / 'Kimmerer' is `truncated`), `truncated` (one surname is a
   prefix of the other, Hy-Tek cuts names at a fixed width:
   'Marcotte-Toa' / 'Marcotte-Toale'; auto-merged only when the cut surname
   has at least 8 letters) and `initial` ('J Thibodeau' /
   'Jean-Philippe Thibodeau'). They are only considered for people seen in the
   same or adjacent seasons who share a team, or where one side has an
   unknown team, or whose team lists overlap (a transfer). `truncated` is
   auto-merged only with a shared team in the same season; `typo2` and
   `initial` always go to the review list.
   Spelling variants on the same team in the same or adjacent seasons are one
   person: a `variant` kind, found among people who ran for the same team (same
   first name and a surname at most two letters off, both surnames 6+ letters; or an equivalent first name
   and a surname one letter off), auto-merged with a shared team in the same or an adjacent season; more
   nickname entries (Maddy/Madeline, Lizzie/Elizabeth, ...) and symmetric spellings (Rachael/Rachelle,
   Jakub/Jacob); initials as one first name ('E.J.' = 'EJ'); `truncated` may use an adjacent season. A
   cluster guard refuses any link that would join, through earlier links, two people who raced in the same
   race or ran for different teams in the same season.
4. Anyone seen in more than 5 seasons (U SPORTS eligibility is 5) is flagged.
5. Overrides: `link_overrides` (data/ref/athlete_link_overrides.csv) pin rows
   to a given athlete_id (documented splits, e.g. the two Regina Johnsons), and
   `decisions` (on review-list items) force or forbid a fuzzy link.

Other rows get a simple per-name id (`<sex>:x:<last>-<first>`), unless the same
name raced for a U SPORTS team that season, in which case they share that
athlete's id (so a runner's unattached or club races stay in their history,
still unrated because is_usports = 0). A row with no team listed (blank,
'Unattached', a bib number in the team column) also takes the id of the only
U SPORTS athlete with exactly that name, when that athlete raced in the same
or an adjacent season or the row comes after their U SPORTS years.
Possible links held apart as ambiguous are listed in
data/ref/athlete_link_unresolved.csv (shown on the review list).

IDs are built from the name (and, when one name is several people, the first
season and team), so they are stable across reruns and don't shift when new
races are added unless those races change who is who.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import Counter, defaultdict

import pandas as pd

try:
    from seasons import season_gap
except ImportError:          # imported as pipeline.match_athletes
    from .seasons import season_gap

# trailing class tags, also hyphen-glued ('Ryan Cassidy-FR', 2011 Victoria); case-sensitive, so 'Cassidy-Fr' is kept
CLASS_TAG_RE = re.compile(r"(?:\s+|,|-)\(?(?:FR|SO|JR|SR|GR|RS|R-FR|R-SO|R-JR|R-SR|5Y|RFR|RSO|RJR|RSR)\)?\.?\s*$")
# year-of-eligibility notes glued into a name ('HILL (3RD YEAR), Eric', 2021 Don Mills); none in 2010-19
YEAR_NOTE_RE = re.compile(r"\s*\(\s*\d+\s*(?:st|nd|rd|th)\s+year\s*\)", re.IGNORECASE)
# rookie tag after the name ('Max Cook - R', 2022 U SPORTS Nationals; the parser split it as first 'Max Cook -', last 'R')
ROOKIE_RE = re.compile(r"\s+-\s*R\s*$")
NOISE = {"univ", "universitaire", "uni", "exh", "hc"}
NICK = {  # short form -> long forms (same person)
    "matt": {"matthew", "mathew", "matthieu"}, "mike": {"michael"}, "alex": {"alexander", "alexandre", "alexandra", "alexis"},
    "chris": {"christopher", "christian", "christina", "christine"}, "nick": {"nicholas", "nicolas", "nickolas"},
    "nic": {"nicholas", "nicolas"}, "sam": {"samuel", "samantha"}, "dan": {"daniel", "danielle"}, "danny": {"daniel"},
    "dave": {"david"}, "tom": {"thomas"}, "tommy": {"thomas"}, "will": {"william"}, "bill": {"william"},
    "ben": {"benjamin"}, "jake": {"jacob"}, "joe": {"joseph"}, "josh": {"joshua"}, "jon": {"jonathan"},
    "john": {"jonathan"}, "andy": {"andrew"}, "drew": {"andrew"}, "rob": {"robert"}, "bob": {"robert"},
    "jim": {"james"}, "jimmy": {"james"}, "jamie": {"james"}, "steve": {"steven", "stephen"}, "greg": {"gregory"},
    "tim": {"timothy"}, "zach": {"zachary"}, "zack": {"zachary"}, "max": {"maxime", "maximilian", "maxwell"},
    "pat": {"patrick"}, "rick": {"richard"}, "rich": {"richard"}, "kate": {"katherine", "kathryn", "catherine"},
    "katie": {"katherine", "kathryn", "catherine"}, "cathy": {"catherine"}, "liz": {"elizabeth"}, "beth": {"elizabeth"},
    "jen": {"jennifer"}, "jenn": {"jennifer"}, "jess": {"jessica"}, "becky": {"rebecca"}, "abby": {"abigail"},
    "maggie": {"margaret"}, "meg": {"megan", "margaret"}, "vicky": {"victoria"}, "tori": {"victoria"},
    "sasha": {"alexandra"}, "nate": {"nathan", "nathaniel"}, "ed": {"edward"}, "ted": {"edward"},
    "fred": {"frederick", "frederic"}, "jeff": {"jeffrey"}, "ken": {"kenneth"}, "tony": {"anthony"},
    "fil": {"filip"}, "phil": {"philip", "phillip", "philippe"}, "gab": {"gabriel", "gabrielle"},
    "gabe": {"gabriel"}, "manny": {"emmanuel"}, "emmy": {"emily"}, "em": {"emily", "emma"},
    # spellings seen for one runner on the same team
    "maddy": {"madeline", "madeleine", "madelyn", "madalene", "madelaine", "madison"},
    "maddie": {"madeline", "madeleine", "madelyn", "madalene", "madelaine", "madison"},
    "madi": {"madeline", "madeleine", "madelyn", "madalene", "madelaine", "madison"},
    "maddi": {"madeline", "madeleine", "madelyn", "madalene", "madelaine", "madison"},
    "lizzie": {"elizabeth"}, "lizzy": {"elizabeth"}, "lizzi": {"elizabeth"},
    "kathy": {"catherine", "kathleen", "katherine"}, "tory": {"victoria"}, "ginny": {"virginia"},
    "becki": {"rebecca"}, "becca": {"rebecca"}, "brodi": {"broderick"}, "brody": {"broderick"},
    "gerry": {"gerasimos", "gerald", "gerard"}, "jackie": {"jacqueline", "jaqueline", "jacquelyn"},
    "jenny": {"jennifer"}, "charly": {"charles"}, "charlie": {"charles"}, "alec": {"alexander"},
}
NICK["katie"] = NICK["katie"] | {"kathleen"}
NICK["tony"] = NICK["tony"] | {"antonio"}
# one name, several spellings (symmetric): Rachelle / Rachael Edwards, Jakub / Jacob Misiek
NAME_VARIANTS = [{"rachael", "rachel", "rachelle", "racheal"}, {"jakub", "jacob", "jakob"}]


# ------------------------------------------------------------------ names
def _ascii(s: str) -> str:
    s = str(s)
    if "Ã" in s:
        try:
            s = s.encode("latin-1").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    s = s.replace("�", "?")
    s = unicodedata.normalize("NFKD", s)
    return "".join(ch for ch in s if not unicodedata.combining(ch))


def _tokens(s: str) -> list[str]:
    s = _ascii(s).lower().replace("'", "").replace("’", "").replace("`", "")
    return re.sub(r"[^a-z?]+", " ", s).split()


def split_name(name_raw: str, first: str = "", last: str = "") -> tuple[list[str], list[str]]:
    """(first tokens, last tokens) from the parser's first/last, else from name_raw."""
    if ROOKIE_RE.search(str(name_raw or "")):      # the parser's split is wrong for these; re-split the name
        name_raw, first, last = ROOKIE_RE.sub("", str(name_raw)), "", ""
    name_raw = CLASS_TAG_RE.sub("", YEAR_NOTE_RE.sub("", str(name_raw or "")).strip())
    first = str(first or "").strip()
    last = CLASS_TAG_RE.sub("", YEAR_NOTE_RE.sub("", str(last or "")).strip())
    if first or last:
        f, l = _tokens(first), _tokens(last)
    elif "," in name_raw:
        a, b = name_raw.split(",", 1)
        f, l = _tokens(b), _tokens(a)
    else:
        t = _tokens(name_raw)
        f, l = t[:1], t[1:]
    if not f and len(l) > 1:
        f, l = l[:1], l[1:]
    # a first name written as initials ('E.J.', 'J K', 'J.R.') is one token, so 'E.J.' and 'EJ' agree
    if len(f) > 1 and all(len(t) == 1 for t in f):
        f = ["".join(f)]
    if len(l) > 1 and all(len(t) == 1 for t in l):      # the same initials in the surname slot (swapped parse)
        l = ["".join(l)]
    # category words glued into names by some parsers ('Camille Univ. Desrochers')
    f = [t for t in f if t not in NOISE] or f
    l = [t for t in l if t not in NOISE] or l
    # middle initials and trailing markers ('Craig Klomp R' = redshirt, 'Lisanne W Guerin')
    if len(f) > 1:
        f = [f[0]] + [t for t in f[1:] if len(t) > 1]
    while len(l) > 1 and len(l[-1]) == 1:
        l = l[:-1]
    return f, l


def name_key(name_raw: str, first: str = "", last: str = "") -> str:
    f, l = split_name(name_raw, first, last)
    return "".join(f) + "".join(l)


def name_parts(name_raw: str, first: str = "", last: str = "") -> tuple[str, str]:
    f, l = split_name(name_raw, first, last)
    return "".join(f), "".join(l)


def repair_garbled(keys: pd.Series, sexes: pd.Series) -> pd.Series:
    """Replace keys with '?' (garbled accent) by the unique clean key of the same sex that fits."""
    clean = defaultdict(set)
    for k, s in zip(keys, sexes):
        if "?" not in k:
            clean[s].add(k)
    cache = {}
    out = []
    for k, s in zip(keys, sexes):
        if "?" not in k:
            out.append(k)
            continue
        if (k, s) not in cache:
            pat = re.compile("^" + re.escape(k).replace(r"\?", "[a-z]?") + "$")
            hits = [c for c in clean[s] if len(c) in (len(k), len(k) - k.count("?")) and pat.match(c)]
            cache[(k, s)] = hits[0] if len(hits) == 1 else k.replace("?", "")
        out.append(cache[(k, s)])
    return pd.Series(out, index=keys.index)


# ------------------------------------------------------------ display names
# Trailing tokens some result files glue onto names: rookie/redshirt letters ('R', 'Z'),
# birth years and year-of-eligibility digits, 'XX'/'U.'/'ST.' category marks, 'W95' age codes.
_DISPLAY_JUNK_RE = re.compile(
    r"(?:\s+(?:\d{1,4}(?:\s+LA)?|[A-Z]\d{2}|[A-Za-z]\.?|XX|xx|U\.|ST\.|\(\s*R\s*\)))+\s*$")
_ROMAN = {"II", "III", "IV"}


def _clean_display_part(s: str) -> str:
    s = CLASS_TAG_RE.sub("", s.strip())
    prev = None
    while prev != s:
        prev = s
        s = _DISPLAY_JUNK_RE.sub("", s).strip()
        s = re.sub(r"(?<=[^\W\d_])(?:19|20)\d\d$", "", s)      # glued birth year ('Lapointe1994')
        s = CLASS_TAG_RE.sub("", s).strip()
    return s


def _fix_case(name: str) -> str:
    """Title-case ALL-CAPS tokens (and all-lowercase names); keep mixed case as written."""
    def cap(tok: str) -> str:
        return "-".join("'".join(p[:1].upper() + p[1:].lower() for p in part.split("'"))
                        for part in tok.split("-"))
    toks = name.split()
    all_lower = name == name.lower()
    out = []
    for t in toks:
        if t in _ROMAN:
            out.append(t)
        elif (t.isupper() and len(t) > 1) or all_lower:
            out.append(cap(t))
        else:
            out.append(t)
    return " ".join(out)


def clean_display_name(name_raw: str, first: str = "", last: str = "") -> str:
    """'Rebecca Johnson R' -> 'Rebecca Johnson'; 'Johnson, Rebecca' -> 'Rebecca Johnson';
    'AVERY, Benet' -> 'Benet Avery'. With the parser's first/last, a surname-first
    name without a comma ('Lapointe Alice XX', first='Alice') is turned round too.
    Display only: matching never uses this."""
    s = re.sub(r"\s+", " ", str(name_raw or "")).strip()
    f, l = _clean_display_part(str(first or "")), _clean_display_part(str(last or ""))
    if f and l and "," not in s and _clean_display_part(s).casefold() == f"{l} {f}".casefold():
        s = f"{f} {l}"
    s = CLASS_TAG_RE.sub("", s).strip()
    if s.count(",") == 1:
        last, first = (x.strip() for x in s.split(","))
        last, first = _clean_display_part(last), first.strip()
        # junk after the first name ('Lee, Sam R'), but keep a lone initial ('SWARTZ-IRELAND, T')
        first_c = _clean_display_part(first)
        first = first_c if first_c else first
        s = f"{first} {last}".strip() if first else last
    else:
        s = _clean_display_part(s)
    return _fix_case(s) if s else str(name_raw or "").strip()


def display_name(names, firsts=None, lasts=None) -> str:
    """Display name for one athlete from all the raw spellings of their rows.

    Cleans every spelling, then picks the most common cleaned form, preferring
    forms that were written in mixed case in the source (better capitalisation)."""
    names = [str(n) for n in names]
    firsts = [""] * len(names) if firsts is None else list(firsts)
    lasts = [""] * len(names) if lasts is None else list(lasts)
    tally: dict[str, list[int]] = {}
    for n, fi, la in zip(names, firsts, lasts):
        c = clean_display_name(n, fi, la)
        mixed = int(n != n.upper() and n != n.lower())
        t = tally.setdefault(c, [0, 0])
        t[0] += mixed
        t[1] += 1
    return max(tally.items(), key=lambda kv: (kv[1][0] > 0, kv[1][1], kv[1][0], kv[0]))[0]


def _slug(first: str, last: str) -> str:
    return f"{last or 'x'}-{first or 'x'}"


# ------------------------------------------------------------------ helpers
class _UF:
    def __init__(self):
        self.p = {}

    def find(self, a):
        self.p.setdefault(a, a)
        while self.p[a] != a:
            self.p[a] = self.p[self.p[a]]
            a = self.p[a]
        return a

    def union(self, a, b, keep):
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return
        k = self.find(keep)
        other = rb if k == ra else ra
        self.p[other] = k


def _deletes(s: str) -> set[str]:
    return {s[:i] + s[i + 1:] for i in range(len(s))}


def _lev1(a: str, b: str) -> bool:
    """Levenshtein distance <= 1 (or a single adjacent transposition)."""
    if a == b:
        return True
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    if la == lb:
        diff = [i for i in range(la) if a[i] != b[i]]
        if len(diff) == 1:
            return True
        return len(diff) == 2 and diff[1] == diff[0] + 1 and a[diff[0]] == b[diff[1]] and a[diff[1]] == b[diff[0]]
    if la > lb:
        a, b = b, a
    return any(b[:i] + b[i + 1:] == a for i in range(len(b)))


def lev(a: str, b: str, cap: int = 3) -> int:
    """Levenshtein distance, stopped early at `cap` (returns cap when it is at least cap)."""
    if a == b:
        return 0
    if abs(len(a) - len(b)) >= cap:
        return cap
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb))
        if min(cur) >= cap:
            return cap
        prev = cur
    return min(prev[-1], cap)


def item_id(kind, sex, key, athlete_id, evidence) -> str:
    """Stable id of a review item (decisions are saved under it)."""
    raw = f"{kind}|{sex}|{key}|{athlete_id}|{evidence}"
    return hashlib.sha1(raw.encode()).hexdigest()[:12]


# kinds of fuzzy candidate, best first (a pair found by several rules is judged under the first)
KIND_ORDER = ["typo", "swapped", "nickname", "surname_part", "variant", "truncated", "typo2", "initial"]
NEW_KINDS = {"truncated", "typo2", "initial"}


def _nick(a: str, b: str) -> bool:
    if a == b or not a or not b:
        return False
    if b in NICK.get(a, ()) or a in NICK.get(b, ()):
        return True
    if any(a in g and b in g for g in NAME_VARIANTS):
        return True
    s, l = sorted((a, b), key=len)
    return len(s) >= 3 and l.startswith(s) and len(l) - len(s) >= 2


def _variant(fa: str, la: str, fb: str, lb: str) -> bool:
    """Spelling variant of one name (same team, same or adjacent seasons = same person).

    Either the same first name and a surname at most two letters off ('Kannenberg' / 'Kennanberg',
    'Seccafien' / 'Secaffien'; both surnames at least 6 letters), or an equivalent first name (nickname,
    known variant, or one letter off) and a surname one letter off ('Katlynn Rammage' / 'Katelynn Ramage',
    'Jenny Hulbert' / 'Jennifer Hulburt'). A cut surname ('Kimmer' / 'Kimmerer') is left to the
    `truncated` rule, and an identical surname to the nickname / typo rules."""
    if not (fa and fb and la and lb) or la == lb:
        return False
    s_, l_ = sorted((la, lb), key=len)
    if l_.startswith(s_):
        return False
    if fa == fb:
        return len(s_) >= 6 and lev(la, lb, 3) <= 2
    first_ok = _nick(fa, fb) or (min(len(fa), len(fb)) >= 4 and _lev1(fa, fb))
    return first_ok and len(s_) >= 4 and _lev1(la, lb)


# ------------------------------------------------------------------ main
def match(results: pd.DataFrame, link_overrides: pd.DataFrame | None = None,
          decisions: dict | None = None) -> dict:
    """results needs: race_id, season, date, sex, place, name_raw, first, last, team_code, is_usports, bib
    (and team_raw when link_overrides use team_raw_regex).

    link_overrides: rows of data/ref/athlete_link_overrides.csv (see load_link_overrides).
    decisions: {"same": set of frozenset({pid_a, pid_b}), "different": same shape,
                "split_transfer": set of (sex, key, season, team)} from review decisions.

    Returns dict(athlete_id=Series aligned to results.index, athletes=DataFrame,
                 review=DataFrame, stats=dict).
    """
    decisions = decisions or {}
    force_same = decisions.get("same", set())
    force_diff = decisions.get("different", set())
    split_transfer = decisions.get("split_transfer", set())
    decision_log: list[dict] = []
    df = results[["race_id", "season", "date", "sex", "place", "name_raw", "first", "last", "team_code",
                  "is_usports", "bib"]].copy()
    df["season"] = df["season"].astype(int)
    df["place_n"] = pd.to_numeric(df["place"], errors="coerce")
    parts = [name_parts(n, f, l) for n, f, l in zip(df["name_raw"], df["first"], df["last"])]
    df["pf"] = [p[0] for p in parts]
    df["pl"] = [p[1] for p in parts]
    df["key"] = repair_garbled(df["pf"] + df["pl"], df["sex"])
    garbled_fixed = int(((df["pf"] + df["pl"]).str.contains(r"\?", regex=True) & ~df["key"].str.contains(r"\?")).sum())
    # first/last parts after repair (keep split; only the key is repaired)
    df.loc[df["key"] != df["pf"] + df["pl"], ["pf", "pl"]] = None
    review: list[dict] = []
    us = df[(df["is_usports"].astype(int) == 1) & (df["key"] != "")].copy()

    # ---- within-race duplicate names (two rows, one key, one race)
    us = us.sort_values(["race_id", "key", "place_n", "bib"], na_position="last", kind="mergesort")
    us["dup_rank"] = us.groupby(["race_id", "sex", "key"]).cumcount()
    dups = us[us["dup_rank"] > 0]

    # ---- exact linking per (sex, key)
    person_of_row: dict[int, str] = {}
    persons: dict[str, dict] = {}   # pid -> info
    main = us[us["dup_rank"] == 0]
    for (sex, key), g in main.groupby(["sex", "key"], sort=True):
        plist: list[dict] = []
        for season, gs in g.groupby("season", sort=True):
            teams = sorted(set(gs["team_code"]) - {""})
            claimed = set()
            for t in teams:
                cands = [p for p in plist if season not in p["hist"] and id(p) not in claimed]
                same = [p for p in cands if p["last_team"] == t]
                if same:
                    p = max(same, key=lambda p: p["last_season"])
                elif len(cands) == 1 and len(teams) == 1 and (sex, key, season, t) not in split_transfer:
                    p = cands[0]
                    if season_gap(season, p["last_season"]) >= 2:      # 2019 -> 2021 is not a gap
                        review.append(dict(kind="transfer_after_gap", sex=sex, key=key,
                                           evidence=f"{p['last_season']}:{p['last_team']} -> {season}:{t}"))
                    p["transfers"] += 1
                else:
                    if (sex, key, season, t) in split_transfer:
                        decision_log.append(dict(action="split_transfer", detail=f"{sex} {key} {season}:{t}"))
                    elif cands:
                        review.append(dict(kind="ambiguous_continuation", sex=sex, key=key,
                                           evidence=f"{season}:{t} could continue "
                                                    + ", ".join(f"{p['last_season']}:{p['last_team']}" for p in cands)))
                    p = dict(first_season=season, first_team=t, hist={}, last_team=t, last_season=season,
                             rows=[], transfers=0)
                    plist.append(p)
                p["hist"][season] = t
                p["last_team"], p["last_season"] = t, season
                p["rows"] += gs.index[gs["team_code"] == t].tolist()
                claimed.add(id(p))
            if len(teams) > 1:
                review.append(dict(kind="same_name_same_season", sex=sex, key=key,
                                   evidence=f"{season}: {' / '.join(teams)} kept as {len(teams)} people"))
            blank = gs.index[gs["team_code"] == ""].tolist()
            if blank:
                here = [p for p in plist if season in p["hist"]]
                near = [p for p in plist if season_gap(p["last_season"], season) <= 1
                        or (p["first_season"] > season and season_gap(p["first_season"], season) == 1)]
                if len(here) == 1:
                    here[0]["rows"] += blank
                elif not here and len(near) == 1:
                    near[0]["rows"] += blank
                    near[0]["hist"].setdefault(season, "")
                elif not here and not plist:
                    p = dict(first_season=season, first_team="", hist={season: ""}, last_team="",
                             last_season=season, rows=blank, transfers=0)
                    plist.append(p)
                else:
                    review.append(dict(kind="team_unknown_ambiguous", sex=sex, key=key,
                                       evidence=f"{season}: team unknown, {len(here) or len(plist)} candidates"))
                    p = dict(first_season=season, first_team="", hist={season: ""}, last_team="",
                             last_season=season, rows=blank, transfers=0)
                    plist.append(p)
        # ids
        fst = Counter(zip(g["pf"].dropna(), g["pl"].dropna())).most_common(1)
        f0, l0 = fst[0][0] if fst else ("", key)
        base = f"{sex}:{_slug(f0, l0)}"
        plist.sort(key=lambda p: (p["first_season"], p["first_team"]))
        for i, p in enumerate(plist):
            pid = base if len(plist) == 1 else f"{base}@{p['first_season']}{p['first_team'] or 'NA'}"
            while pid in persons:
                pid += "+"
            persons[pid] = dict(sex=sex, key=key, first=f0, last=l0, hist=dict(p["hist"]), rows=p["rows"],
                                transfers=p["transfers"])
            for r in p["rows"]:
                person_of_row[r] = pid
    # within-race duplicates: their own id each
    for idx, r in dups.iterrows():
        f0, l0 = r["pf"] or "", r["pl"] or r["key"]
        tag = r["bib"] or f"row{idx}"
        pid = f"{r['sex']}:{_slug(f0, l0)}#bib{tag}"
        while pid in persons:
            pid += "+"
        persons[pid] = dict(sex=r["sex"], key=r["key"], first=f0, last=l0,
                            hist={int(r["season"]): r["team_code"]}, rows=[idx], transfers=0)
        person_of_row[idx] = pid
        review.append(dict(kind="duplicate_in_race", sex=r["sex"], key=r["key"], athlete_id=pid,
                           evidence=f"{r['race_id']}: listed twice (bib {r['bib'] or '?'}, place {r['place']}); "
                                    "second listing given its own id"))

    # ---- fuzzy candidates between persons
    races_of = {pid: set(us.loc[p["rows"], "race_id"]) for pid, p in persons.items()}
    uf = _UF()
    cand_kinds: dict[tuple[str, str], set[str]] = defaultdict(set)
    by_sex = defaultdict(list)
    for pid, p in persons.items():
        if "#bib" not in pid:
            by_sex[p["sex"]].append(pid)

    def add(a, b, kind):
        a, b = sorted((a, b))
        cand_kinds[(a, b)].add(kind)

    for sex, pids in by_sex.items():
        dele = defaultdict(set)
        for pid in pids:
            k = persons[pid]["key"]
            if len(k) >= 8:
                dele[k].add(pid)
                for d in _deletes(k):
                    dele[d].add(pid)
        for grp in dele.values():
            if 1 < len(grp) < 30:
                g = sorted(grp)
                for i in range(len(g)):
                    for j in range(i + 1, len(g)):
                        add(g[i], g[j], "typo")
        by_last = defaultdict(list)
        by_first = defaultdict(list)
        for pid in pids:
            p = persons[pid]
            if p["last"]:
                by_last[p["last"]].append(pid)
            if p["first"]:
                by_first[p["first"]].append(pid)
        for last, g in by_last.items():
            g = sorted(g)
            if len(g) > 300:
                continue
            for i in range(len(g)):
                for j in range(i + 1, len(g)):
                    fa, fb = persons[g[i]]["first"], persons[g[j]]["first"]
                    if _nick(fa, fb):
                        add(g[i], g[j], "nickname")
                    if len(last) >= 4 and fa and fb and fa != fb:
                        s_, l_ = sorted((fa, fb), key=len)
                        if len(s_) == 1 and l_.startswith(s_):
                            add(g[i], g[j], "initial")
                        elif min(len(fa), len(fb)) >= 4 and lev(fa, fb, 3) == 2:
                            add(g[i], g[j], "typo2")
        # missing part of a hyphenated surname: same first, one last is a prefix/suffix part of the other
        for first, g in by_first.items():
            g = sorted(g)
            if len(g) > 300:
                continue
            for i in range(len(g)):
                for j in range(i + 1, len(g)):
                    a, b = persons[g[i]]["last"], persons[g[j]]["last"]
                    if not a or not b or a == b:
                        continue
                    s_, l_ = sorted((a, b), key=len)
                    if len(s_) >= 4 and (l_.startswith(s_) or l_.endswith(s_)) and len(l_) - len(s_) >= 3:
                        if len(g) <= 200:
                            add(g[i], g[j], "surname_part")
                    if len(first) >= 2 and len(s_) >= 6 and l_.startswith(s_) and len(l_) - len(s_) <= 2:
                        add(g[i], g[j], "truncated")          # Hy-Tek cut the surname ('Kimmer' / 'Kimmerer')
                    elif len(first) >= 2 and min(len(a), len(b)) >= 4 and lev(a, b, 3) == 2:
                        add(g[i], g[j], "typo2")
        swap = {}
        for pid in pids:
            p = persons[pid]
            swap.setdefault((p["first"], p["last"]), []).append(pid)
        for pid in pids:
            p = persons[pid]
            for q in swap.get((p["last"], p["first"]), []):
                if q != pid and p["first"] != p["last"]:
                    add(pid, q, "swapped")
        # spelling variants among people who ever ran for the same team (the decision step below then needs
        # the shared team in the same or an adjacent season)
        by_team = defaultdict(list)
        for pid in pids:
            for t in set(persons[pid]["hist"].values()) - {""}:
                by_team[t].append(pid)
        for t, g in by_team.items():
            blocks = defaultdict(set)
            for pid in g:
                p = persons[pid]
                if not (p["first"] and p["last"]):
                    continue
                blocks[("f", p["first"])].add(pid)            # same first name, surname two letters off
                for d in _deletes(p["last"]) | {p["last"]}:
                    blocks[("l", d)].add(pid)                 # surname one letter off
            for grp in blocks.values():
                if not 1 < len(grp) < 60:
                    continue
                g2 = sorted(grp)
                for i in range(len(g2)):
                    for j in range(i + 1, len(g2)):
                        pa_, pb_ = persons[g2[i]], persons[g2[j]]
                        if _variant(pa_["first"], pa_["last"], pb_["first"], pb_["last"]):
                            add(g2[i], g2[j], "variant")

    n_auto = Counter()
    n_new_review = Counter()
    n_skipped = Counter()
    n_blocked = Counter()
    # cluster-level guard: a link must not join, through earlier links, two people who raced in
    # the same race or ran for different teams in the same season ('Brett' ~ 'Brent Meiddinger' ~ 'Brent Meidinger')
    cl_r = {pid: set(races_of[pid]) for pid in persons}
    cl_h = {pid: {s: ({t} if t else set()) for s, t in persons[pid]["hist"].items()} for pid in persons}

    def clash(a, b, races_only=False):
        ra, rb = uf.find(a), uf.find(b)
        if ra == rb:
            return ""
        if cl_r[ra] & cl_r[rb]:
            return "would join two people who raced in the same race (through other links)"
        if not races_only and any(ts and cl_h[rb].get(s) and not (ts & cl_h[rb][s]) for s, ts in cl_h[ra].items()):
            return "would join two people on different teams in the same season (through other links)"
        return ""

    def join(a, b, keep):
        ra, rb = uf.find(a), uf.find(b)
        uf.union(a, b, keep)
        r = uf.find(keep)
        for o in {ra, rb} - {r}:
            cl_r[r] |= cl_r.pop(o)
            for s_, ts in cl_h.pop(o).items():
                cl_h[r].setdefault(s_, set()).update(ts)

    for (a, b) in sorted(cand_kinds):
        pa, pb = persons[a], persons[b]
        if pa["key"] == pb["key"]:
            continue          # same name, already split on purpose
        kinds = cand_kinds[(a, b)]
        if "typo" in kinds and not _lev1(pa["key"], pb["key"]):
            kinds = kinds - {"typo"}
        if not kinds:
            continue
        kind = next(k for k in KIND_ORDER if k in kinds)
        pair = frozenset((a, b))
        same_race = bool(races_of[a] & races_of[b])
        if same_race and pair not in force_same:
            continue          # raced each other: two people
        ha, hb = pa["hist"], pb["hist"]
        close = any(season_gap(x, y) <= 1 for x in ha for y in hb)
        ta, tb = {t for t in ha.values() if t}, {t for t in hb.values() if t}
        blank = any(not t for t in ha.values()) or any(not t for t in hb.values())
        if kind in NEW_KINDS and not (close and (ta & tb or blank)):
            n_skipped[kind] += 1          # far apart, or never on a common team: not a plausible typo pair
            continue
        conflict = any(s in hb and ha[s] and hb[s] and ha[s] != hb[s] for s in ha)
        shared = [(sa, sb) for sa, ta_ in ha.items() for sb, tb_ in hb.items() if ta_ and ta_ == tb_ and season_gap(sa, sb) <= 1]
        same_season = [sa for sa, ta_ in ha.items() if ta_ and hb.get(sa) == ta_]
        ev = (f"{kind}: '{pa['first']} {pa['last']}' {fmt_hist(ha)} vs '{pb['first']} {pb['last']}' {fmt_hist(hb)}")
        if kind in ("typo2", "initial"):
            auto = False
        elif kind == "truncated":
            # a cut of >= 8 letters ('Goodfell' / 'Goodfellow'); shorter ones can be real surnames ('Ouellet')
            # the shared team may be in an adjacent season ('Marcotte-Toa' 2010 / 'Marcotte-Toale' 2011)
            short = min(len(pa["last"] or ""), len(pb["last"] or ""))
            auto = bool(shared) and not conflict and short >= 8
        else:
            auto = bool(shared) and not conflict
        pair_txt = f"{a} | {b}"
        if pair in force_diff:
            decision_log.append(dict(action="kept_apart", detail=pair_txt))
            auto_final = False
        elif pair in force_same:
            if same_race:
                decision_log.append(dict(action="refused_same_race", detail=pair_txt))
                auto_final = False
            else:
                decision_log.append(dict(action="forced_link", detail=pair_txt))
                auto_final = True
        else:
            auto_final = auto
        blocked = ""
        if auto_final:
            blocked = clash(a, b, races_only=pair in force_same)
            if blocked:
                n_blocked[kind] += 1
                if pair in force_same:
                    decision_log.append(dict(action="refused_same_race", detail=pair_txt))
                auto = auto_final = False
        if auto:
            keep = a if len(pa["rows"]) >= len(pb["rows"]) else b
            if auto_final:
                join(a, b, keep)
                n_auto[kind] += 1
            review.append(dict(kind=f"auto_merged_{kind}", sex=pa["sex"], key=f"{pa['key']}|{pb['key']}",
                               athlete_id=uf.find(keep) if auto_final else keep, evidence=ev, needs_check=0,
                               pair=pair_txt))
        else:
            if auto_final:
                keep = a if len(pa["rows"]) >= len(pb["rows"]) else b
                join(a, b, keep)
            if blocked:
                why = blocked
            elif not close:
                why = "seasons far apart"
            elif kind == "typo2":
                why = "two letters differ"
            elif kind == "initial":
                why = "first initial only"
            elif kind == "truncated":
                why = "no shared team in the same or an adjacent season, or the cut surname is under 8 letters"
            elif conflict:
                why = "different teams in the same season"
            else:
                why = "no shared team in adjacent seasons"
            if kind in NEW_KINDS:
                n_new_review[kind] += 1
            review.append(dict(kind=f"fuzzy_{kind}", sex=pa["sex"], key=f"{pa['key']}|{pb['key']}",
                               athlete_id=pair_txt, evidence=f"{ev}; not merged: {why}", needs_check=1,
                               pair=pair_txt))

    # a pair that is already joined through other links (A~B auto-merged, B~C typo) needs no question
    n_transitive = 0
    keep_rows = []
    for r in review:
        if r["kind"].startswith("fuzzy_") and r.get("pair"):
            a_, b_ = (x.strip() for x in r["pair"].split("|"))
            if uf.find(a_) == uf.find(b_):
                n_transitive += 1
                continue
        keep_rows.append(r)
    review = keep_rows
    final = {pid: uf.find(pid) for pid in persons}
    # ---- assign ids
    aid = pd.Series("", index=df.index, dtype=object)
    for r, pid in person_of_row.items():
        aid.at[r] = final[pid]
    # non-U SPORTS rows: link to the U SPORTS athlete of the same name active that season, else per-name id.
    # The lookup is per athlete (every name key of a linked athlete counts, so 'Joshua Kozelj'
    # finds the athlete whose 2018 rows say 'Josh'), and a row with no team listed (blank, 'Unattached', or a
    # bib number where the team should be) also links to the only U SPORTS athlete with exactly that name when
    # that athlete raced in the same or an adjacent season, or the row comes after their U SPORTS years
    # (post-collegiate races). The missing team is not used as evidence of anything else. Never into a race
    # the athlete is already in.
    cl_seasons, cl_races, by_key = defaultdict(set), defaultdict(set), defaultdict(set)
    for pid, p in persons.items():
        c = final[pid]
        cl_seasons[c] |= set(p["hist"])
        cl_races[c] |= races_of[pid]
        by_key[(p["sex"], p["key"])].add(c)
    team_raw_all = results["team_raw"].astype(str) if "team_raw" in results.columns else pd.Series("", index=df.index)
    used = set()
    rest = df.index[aid == ""]
    for r in rest:
        sex, key, season, race = df.at[r, "sex"], df.at[r, "key"], int(df.at[r, "season"]), df.at[r, "race_id"]
        cands = by_key.get((sex, key), set()) if key else set()
        same = {c for c in cands if season in cl_seasons[c]}
        pick = None
        if len(same) == 1:
            pick = next(iter(same))
        elif len(cands) == 1 and no_team_listed(team_raw_all.at[r], season):
            c = next(iter(cands))
            if any(season_gap(season, x) <= 1 for x in cl_seasons[c]) or season > max(cl_seasons[c]):
                pick = c
        if pick is not None and race not in cl_races[pick] and (race, pick) not in used:
            aid.at[r] = pick
            used.add((race, pick))
        else:
            f0, l0 = df.at[r, "pf"] or "", df.at[r, "pl"] or (key or f"row{r}")
            aid.at[r] = f"{sex}:x:{_slug(f0, l0)}" if key else f"{sex}:x:unnamed-{df.at[r, 'race_id']}-{r}"

    # ---- documented link overrides (data/ref/athlete_link_overrides.csv): pin rows to an athlete_id
    ov_log = []
    if link_overrides is not None and len(link_overrides):
        tr = results["team_raw"].astype(str) if "team_raw" in results.columns else pd.Series("", index=df.index)
        done = pd.Series(False, index=df.index)
        for o in link_overrides.itertuples():
            keys = set(o.name_keys.split("|"))
            m = (df["sex"] == o.sex) & df["key"].isin(keys) & ~done
            m &= df["season"].between(int(o.season_from), int(o.season_to))
            if o.team_code:
                m &= df["team_code"] == o.team_code
            if o.team_raw_regex:
                m &= tr.str.contains(o.team_raw_regex, case=False, regex=True)
            if not m.any() and not STRICT_LINK_OVERRIDES:
                continue          # the gap-fill parser's in-memory base merge lacks the later parts' rows
            if not m.any():
                raise ValueError(f"athlete link override matches no row: {o.sex} {o.name_keys} "
                                 f"{o.season_from}-{o.season_to} team={o.team_code!r} raw~{o.team_raw_regex!r}")
            ov_log.append(dict(athlete_id=o.athlete_id, rows=int(m.sum()),
                               was="|".join(sorted(set(aid[m]))), reason=getattr(o, "reason", "")))
            aid[m] = o.athlete_id
            done |= m
        clash = df.assign(a=aid)[done].groupby(["race_id", "a"]).size()
        if (clash > 1).any():
            raise ValueError(f"athlete link overrides put one id twice in a race: {clash[clash > 1].index.tolist()[:5]}")

    # ---- athletes table
    df["athlete_id"] = aid
    athletes, over5 = athletes_table(df)
    review += over5
    us_ath = athletes[athletes["is_usports"] == 1]
    rv = pd.DataFrame(review, columns=["kind", "sex", "key", "athlete_id", "evidence", "needs_check", "pair"])
    rv["pair"] = rv["pair"].astype(object).fillna("")
    rv["needs_check"] = rv["needs_check"].fillna(1).astype(int)
    rv["athlete_id"] = rv["athlete_id"].astype(object).fillna("")
    rv = rv.sort_values(["needs_check", "kind", "sex", "key", "athlete_id"], ascending=[False, True, True, True, True],
                        kind="mergesort").reset_index(drop=True)
    stats = dict(garbled_fixed=garbled_fixed, n_people_exact=len(persons), auto_merged=dict(n_auto),
                 n_auto=sum(n_auto.values()), n_review=int(rv["needs_check"].sum()),
                 transfers=sum(p["transfers"] for p in persons.values()), within_race_dups=len(dups),
                 new_kind_review=dict(n_new_review), new_kind_skipped=dict(n_skipped),
                 review_dropped_already_linked=n_transitive, blocked_by_cluster_guard=dict(n_blocked),
                 decision_log=decision_log, link_override_log=ov_log)
    athletes = athletes.drop(columns="is_usports")
    athletes = athletes[["athlete_id", "sex", "display_name", "first", "last", "name_variants", "teams", "seasons",
                         "n_races"]]
    return dict(athlete_id=aid, athletes=athletes, review=rv, stats=stats,
                usports_ids=set(us_ath["athlete_id"]))


def athletes_table(df: pd.DataFrame) -> tuple[pd.DataFrame, list[dict]]:
    """One row per athlete_id (with an is_usports column) and the over-5-seasons review rows.

    df needs athlete_id, race_id, season, sex, name_raw, first, last, team_code, is_usports."""
    rows, review = [], []
    for a, g in df.groupby("athlete_id", sort=True):
        gu = g[g["is_usports"].astype(int) == 1]
        teams = sorted({(int(s), t) for s, t in zip(gu["season"], gu["team_code"]) if t})
        disp = Counter(g["name_raw"]).most_common(1)[0][0]     # raw form (name_variants lists the others)
        fl = Counter(zip(g["first"], g["last"])).most_common(1)[0][0]
        rows.append(dict(athlete_id=a, sex=g["sex"].iat[0], display_name=display_name(g["name_raw"], g["first"], g["last"]),
                         first=fl[0], last=fl[1],
                         name_variants="|".join(sorted(set(g["name_raw"]) - {disp})),
                         teams="|".join(f"{s}:{t}" for s, t in teams),
                         seasons="|".join(str(s) for s in sorted(set(g["season"].astype(int)))),
                         n_races=int(g["race_id"].nunique()), is_usports=int(len(gu) > 0)))
    athletes = pd.DataFrame(rows)
    us_ath = athletes[athletes["is_usports"] == 1]
    # eligibility flag
    for r in us_ath.itertuples():
        ss = sorted({int(x.split(":")[0]) for x in r.teams.split("|") if x})
        n = len(ss)
        if n > 5:
            # what the flag looks like: a run of consecutive seasons at one school (a real long career, e.g. a
            # redshirt year or a master's) or a gap / school change (a transfer, or two people with one name)
            schools = sorted({x.split(":")[1] for x in r.teams.split("|") if x})
            gap = max(season_gap(a, b) for a, b in zip(ss, ss[1:]))
            shape = ("consecutive seasons, one school" if gap == 1 and len(schools) == 1 else
                     f"longest gap {gap - 1} season(s), {len(schools)} school(s)")
            review.append(dict(kind="over_5_seasons", sex=r.sex, key="", athlete_id=r.athlete_id,
                               evidence=f"U SPORTS team in {n} seasons, {ss[0]}-{ss[-1]} ({r.teams}); {shape}; "
                                        "eligibility is 5 seasons, so check for a false merge",
                               needs_check=1))
    return athletes, review


NO_TEAM_RE = re.compile(r"^(?:|-+|n/?a|none|unatt\w*(?:[\s-]+\w+)?|independ\w*|ind[eé]pendant\w*|\d+)$", re.IGNORECASE)


# 'Unattached British Columbia' (2010 and 2023 BC champs, 2022 TWU Open): unattached plus a two- or three-word
# province, for seasons up to PROV_RULE_MAX_SEASON. It only changes team evidence when linking athletes.
NO_TEAM_PROV_RE = re.compile(r"^unatt\w*[\s-]+(?:british columbia|new brunswick|nova scotia|prince edward island)$",
                             re.IGNORECASE)
PROV_RULE_MAX_SEASON = 2026


def no_team_listed(team_raw, season=None) -> bool:
    """Blank, 'Unattached' / 'UNATT' / 'Unattached-N' / 'Unattached Alberta', 'Independent', or a bib number in the
    team column; for seasons up to PROV_RULE_MAX_SEASON (2026) also 'Unattached' + a multi-word province."""
    t = re.sub(r"\s+", " ", str(team_raw or "").strip())
    if NO_TEAM_RE.match(t):
        return True
    return (season is None or int(season) <= PROV_RULE_MAX_SEASON) and bool(NO_TEAM_PROV_RE.match(t))


def fmt_hist(h: dict) -> str:
    return "[" + ",".join(f"{s}:{t or '?'}" for s, t in sorted(h.items())) + "]"


# a link override that matches no row stops the merge; only gapfill_cw.base_merge() (an in-memory merge of the parts
# parsed before it, used for team inference and race ids) turns this off, since overrides may name rows of later parts
STRICT_LINK_OVERRIDES = True

LINK_OVERRIDE_COLS = ["sex", "name_keys", "season_from", "season_to", "team_code", "team_raw_regex", "athlete_id",
                      "reason"]


def load_link_overrides(path) -> pd.DataFrame:
    """data/ref/athlete_link_overrides.csv: rows of (sex, name keys, season range, team) -> athlete_id.

    The first matching row wins for each result row; a row that matches nothing is an error."""
    from pathlib import Path
    path = Path(path)
    if not path.exists():
        return pd.DataFrame(columns=LINK_OVERRIDE_COLS)
    d = pd.read_csv(path, dtype=str, keep_default_na=False)
    missing = [c for c in LINK_OVERRIDE_COLS if c not in d.columns]
    if missing:
        raise ValueError(f"{path.name}: missing columns {missing}")
    return d[LINK_OVERRIDE_COLS]


UNRESOLVED_COLS = ["sex", "athlete_ids", "seasons", "team", "reason", "scope"]


def unresolved_items(path, scope: str, known_ids) -> pd.DataFrame:
    """data/ref/athlete_link_unresolved.csv -> review rows (kind 'unresolved_inconsistency') for one scope.

    Possible links that were looked at and deliberately left apart because the evidence is ambiguous. They
    stay on the review list with the reason; nothing is linked. An id that no longer exists is an error, so the
    file can't go stale silently."""
    from pathlib import Path
    path = Path(path)
    cols = ["kind", "sex", "key", "athlete_id", "evidence", "needs_check", "pair"]
    if not path.exists():
        return pd.DataFrame(columns=cols)
    d = pd.read_csv(path, dtype=str, keep_default_na=False)
    missing = [c for c in UNRESOLVED_COLS if c not in d.columns]
    if missing:
        raise ValueError(f"{path.name}: missing columns {missing}")
    d = d[d["scope"] == scope]
    known = set(known_ids)
    rows = []
    for r in d.itertuples():
        ids = [x.strip() for x in r.athlete_ids.split("|") if x.strip()]
        gone = [x for x in ids if x not in known]
        if gone:
            raise ValueError(f"{path.name}: unknown athlete ids {gone} (ids changed? update the file)")
        pair = " | ".join(ids)
        rows.append(dict(kind="unresolved_inconsistency", sex=r.sex, key="", athlete_id=pair,
                         evidence=f"{r.seasons} {r.team}: {r.reason}; held, not linked",
                         needs_check=1, pair=pair))
    return pd.DataFrame(rows, columns=cols)
