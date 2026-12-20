"""Parsers for free-text results (Trackie inline <pre>/body text, runhigh pages).

`generic_lines` handles the many one-runner-per-line layouts (Leone, HY-TEK,
Speed River text, Finish Right, racedaytiming.ca text ...). `stacked_*` handle
pages where each field is on its own line.
"""
from __future__ import annotations

import re

from xc_data.parse.formats.html_common import (Race, make_row, parse_time, sex_from, dist_from, team_info,
                         is_team_string, SKIP_TITLE)

CLASS_TOK = re.compile(r"^(FR|SO|JR|SR|GR|Fr|So|Jr|Sr|Gr|Ju|Se|Fr\.|So\.|Jr\.|Sr\.|[1-5]Y|E\d|R|NA|UN)$")
SKIP_NUM = re.compile(r"^(\d+|#\d+|\(?[<>]?\)?|\(?[<>]?\s*\d*\)?|DNS|DQ|--+|\*+)$")
SPLIT_TIME = re.compile(r"^\(?\d{1,2}:\d{2}(?:\.\d+)?\)?$")
STATUS = {"DNF", "DNS", "DQ", "DQ.", "DNF.", "NT"}
NONNAME = re.compile(r"\b(avg|average|total|team|score|points|scorers?|finish|wait|last updated)\b", re.I)


def _tok_time(tok, dot):
    tok = tok.strip("()")
    if len(tok) > 1 and tok[0] in "xX" and tok[1].isdigit():
        tok = tok[1:]          # HY-TEK 'x' = exhibition / non-scoring
    return parse_time(tok, dot)


def split_body(tokens):
    """Split name/team tokens (no place/bib/time). Returns (name, team, year)."""
    if not tokens:
        return "", "", ""
    # Last, First
    for i, t in enumerate(tokens[:-1]):
        if t.endswith(",") and i <= 3:
            name_end = i + 2
            name = " ".join(tokens[:name_end])
            rest = tokens[name_end:]
            year = ""
            while rest and (CLASS_TOK.match(rest[0]) or re.match(r"^\d{1,2}$", rest[0]) or re.match(r"^[JSF]R-\d$", rest[0])):
                year = year or rest[0]
                rest = rest[1:]
            return name.replace(" ,", ","), " ".join(rest), year
    # class token separates name and team
    for j in range(2, len(tokens)):
        if CLASS_TOK.match(tokens[j]) and tokens[j] not in ("R", "NA", "UN"):
            rest = tokens[j + 1:]
            if rest and re.match(r"^\d{1,2}$", rest[0]):
                rest = rest[1:]
            return " ".join(tokens[:j]), " ".join(rest), tokens[j]
    # known team alias as suffix
    for k in range(2, len(tokens)):
        cand = " ".join(tokens[k:])
        if is_team_string(cand):
            return " ".join(tokens[:k]), cand, ""
    if len(tokens) >= 3 and tokens[-1].lower() in ("unattached", "una", "una."):
        return " ".join(tokens[:-1]), tokens[-1], ""
    return " ".join(tokens[:2]), " ".join(tokens[2:]), ""


def _columns_or_tokens(raw, body, j, toks):
    """Use 2+-space columns when the line has them, else token heuristics."""
    pre = raw
    # cut the raw line at the first time token
    m = re.search(r"\s(\d{1,2}:\d{2}(?:\.\d+)?|\d{1,2}\.\d{2})(?:\s|$)", raw)
    if m:
        pre = raw[:m.start()]
    pre = re.sub(r"^\s*(?:\d+|DNF|DNS|DQ)\s+", "", pre, count=1)
    pre = re.sub(r"^\s*(?:(?:\d+|#\d+|\(?[<>]?\s*\d*\)?|DNS)\s+)+", "", pre)
    fields = [f for f in re.split(r"\s{2,}", pre.strip()) if f]
    if len(fields) >= 2:
        name = fields[0]
        yr = ""
        team = ""
        for f in fields[1:]:
            ft = f.split()
            while ft and (CLASS_TOK.match(ft[0]) or re.match(r"^\d{1,2}$", ft[0]) or re.match(r"^[JSF]R-\d$", ft[0])) and len(ft) > 1:
                yr = yr or ft[0]
                ft = ft[1:]
            if len(ft) == 1 and (CLASS_TOK.match(ft[0]) or re.match(r"^\d{1,2}$", ft[0])):
                yr = yr or ft[0]
                continue
            team = " ".join(ft)
        nt = name.split()
        if len(nt) > 2 and CLASS_TOK.match(nt[-1]) and nt[-1] not in ("R", "NA", "UN") and "," not in name:
            yr = yr or nt[-1]
            name = " ".join(nt[:-1])
        return name, team, yr
    return split_body(list(body))


def parse_record_line(line, dot=False, order="auto", slug_="", team_after_ok=True):
    """Parse one runner line, or return None."""
    raw = line.rstrip()
    if not raw.strip():
        return None
    toks = [t for t in raw.replace("\u00a0", " ").split() if not re.match(r"^-{2,}$", t) and not re.match(r"^\((?:lost|late|dq|dns)\)$", t, re.I)]
    if len(toks) < 3:
        return None
    first = toks[0].rstrip(".")
    status = "FIN"
    if first.upper() in STATUS:
        status = first.upper().rstrip(".")
        place = None
        i0 = 1
    elif re.match(r"^\d{1,4}$", first):
        place = int(first)
        i0 = 1
    else:
        return None
    # skip pts / bib / adj place tokens (only numerics before the name)
    j = i0
    skipped = []
    while j < len(toks) and SKIP_NUM.match(toks[j]) and not _tok_time(toks[j], False):
        skipped.append(toks[j])
        j += 1
    # time tokens
    times = [(k, _tok_time(t, dot)) for k, t in enumerate(toks) if k >= j and _tok_time(t, dot) is not None
             and not t.endswith("/K") and not t.endswith("/M")]
    if status == "FIN" and not times:
        return None
    if status != "FIN" and not times:
        k_first = len(toks)
        t_s = None
        after = []
    else:
        k_first = times[0][0]
        k_fin, t_s = max(times, key=lambda x: x[1])
        after = toks[k_fin + 1:]
    body = toks[j:k_first]
    # strip splits-looking tokens in body? (none: cut at first time)
    if not body:
        return None
    name_s = " ".join(body)
    if NONNAME.search(name_s) and not re.search(r"[A-Za-z]{2,}\s+[A-Za-z]{2,}", name_s):
        return None
    if status == "FIN" and t_s is not None and t_s < 600 and False:
        return None
    # team after the time?
    after_txt = []
    for a in after:
        if re.match(r"^[xX]?[\d:./()*+<>-]+$", a) or re.match(r"^\d+:\d+/[KM]$", a, re.I):
            continue
        if a in ("Q", "q", "PR", "SB", "NR", "MR", "CR", "(PR)", "(SB)"):
            continue
        after_txt.append(a)
    # if after text exists, body is the name (with optional class tokens)
    if team_after_ok and after_txt and len(body) >= 2:
        name_toks = list(body)
        year = ""
        # drop trailing class tokens from name, drop commas of 'Name, Yr'
        while len(name_toks) > 2 and (CLASS_TOK.match(name_toks[-1].strip(",")) or re.match(r"^\d{1,2}$", name_toks[-1].strip(","))):
            year = year or name_toks[-1].strip(",")
            name_toks = name_toks[:-1]
        name = " ".join(name_toks).rstrip(",")
        name = re.sub(r",\s*(Fr|So|Jr|Sr|Gr|\d)\S*$", "", name)
        team = " ".join(after_txt)
        # strip trailing age token
        team = re.sub(r"\s+\d{1,2}$", "", team)
    else:
        name, team, year = _columns_or_tokens(raw, body, j, toks)
        name = re.sub(r"^#\d+\s*", "", name)
    name = re.sub(r"^#\d+\s*", "", name).strip()
    if name.lower() in ("unknown", "unknown unknown"):
        return None
    if not name or not re.search(r"[A-Za-z]", name):
        return None
    bib = ""
    for sk in skipped:
        if sk.startswith("#"):
            bib = sk[1:]
    if not bib and len(skipped) >= 2:
        # 'place pts bib' -> bib is the last purely numeric skipped token
        bib = skipped[-1] if re.match(r"^\d+$", skipped[-1]) else ""
    row = make_row(place, name, team, t_s, status=status, bib=bib, year=year, meet_slug=slug_, order=order)
    return row


HEADER_SEX = re.compile(r"\b(men|women|mens|womens|male|female|boys?|girls?|ladies|homme|femme|hommes|femmes)\b", re.I)


def _is_header(line):
    s = line.strip()
    if not s or len(s) > 110:
        return False
    if re.match(r"^[=\-_\s]+$", s):
        return False
    if not HEADER_SEX.search(s.replace("'", " ").replace("\u2019", " ")):
        return False
    if re.match(r"^\d+[\s.]", s):
        return False
    # runner lines carry a time token and start with a place
    if re.match(r"^\d+[.\s]", s) and any(_tok_time(t, False) is not None for t in s.split()):
        return False
    return True


def generic_lines(text, sex_hint=None, slug_="", order="auto", dot=None, default_title="",
                  header_re=None, row_fn=None):
    """Split free text into races and parse runner lines. Returns list[Race]."""
    lines = text.splitlines()
    races = []
    cur = None
    team_mode = False
    pending_title = ""
    if dot is None:
        n_colon = sum(1 for l in lines if re.match(r"^\s*\d+\s.*\s\d{1,2}:\d{2}(\.\d+)?(\s|$)", l))
        n_dot = sum(1 for l in lines if re.match(r"^\s*\d+\s.*\s\d{1,2}\.\d{2}(\s|$)", l))
        dot = n_dot > n_colon
    for line in lines:
        hdr = (header_re.search(line) if header_re else _is_header(line))
        if re.match(r"^\s*PLACE\s+TEAM\b", line):
            team_mode = True
            cur = None
            continue
        if row_fn is not None:
            row = None if hdr else row_fn(line, slug_)
        else:
            row = None if hdr else parse_record_line(line, dot=dot, order=order, slug_=slug_)
        if hdr and not row:
            s = line.strip()
            if re.search(r"team (results|scores?|scoring|summary|detail|standings)|team score|\bteams\b", s, re.I) or re.match(r"^team\b", s, re.I):
                team_mode = True
                cur = None
                continue
            if team_mode and re.match(r"^Results\b", s):
                continue
            team_mode = False
            # 'Results - Women' immediately after an Event header with no rows: merge titles
            if cur is not None and not cur.rows and (not re.search(r"\d", s) or re.match(r"^Results\b", s)):
                cur.title += " | " + s
                cur.sex = cur.sex or sex_from(s)
                continue
            cur = Race(title=s, sex=sex_from(s, None), dist=dist_from(s))
            races.append(cur)
            continue
        if row is None:
            if re.search(r"team (results|scores?)|team standings|scoring summary", line, re.I):
                team_mode = True
                cur = None
            elif re.match(r"^\s*Event\s+\d+", line) and cur is not None and cur.rows:
                cur = None
                team_mode = False
                pending_title = line.strip()
            elif re.search(r"\b(\d+)\s?(k|km|m)\b|meter|\bevent\b|\brace\b", line, re.I) and len(line.strip()) < 90 \
                    and not re.search(r"\d:\d\d", line):
                # distance / event line extends the current title
                if cur is not None and not cur.rows:
                    cur.title += " | " + line.strip()
                    cur.dist = cur.dist or dist_from(line)
                elif cur is None and not team_mode:
                    pending_title = line.strip()
            continue
        if team_mode:
            continue
        if cur is None:
            cur = Race(title=pending_title or default_title, sex=sex_hint, dist=dist_from(pending_title))
            races.append(cur)
        cur.rows.append(row)
    return [r for r in races if r.rows]


# ---------------------------------------------------------------- runhigh (Lehigh Paul Short)
RUNHIGH = re.compile(r"^\s*(\d+)\s+(?:(\d+)\s+)?(.+?),\s*(\w+)\s+(?:(\d+:\d\d)\s+)?(\d+:\d\d(?:\.\d+)?)\s+(\d+:\d\d)\s*(.*?)\s*$")


def runhigh(text, slug_=""):
    rows = []
    lines = text.splitlines()
    hdr = [i for i, l in enumerate(lines) if re.search(r"PLACE.*FINISHER.*TEAM\s*$", l)]
    if hdr:
        lines = lines[hdr[-1] + 1:]          # last section = overall list with team column
    for line in lines:
        m = RUNHIGH.match(line)
        if not m:
            continue
        pl, pts, name, yr, _, fin, _, team = m.groups()
        rows.append(make_row(int(pl), name, team, parse_time(fin), year=yr, meet_slug=slug_))
    return rows


# ---------------------------------------------------------------- stacked (one field per line)
def stacked_records(lines, nfields, validate):
    """Generic: consume lines in groups of nfields; keep groups that validate."""
    out = []
    i = 0
    while i + nfields <= len(lines):
        g = lines[i:i + nfields]
        if validate(g):
            out.append(g)
            i += nfields
        else:
            i += 1
    return out


# ---------------------------------------------------------------- type-string scanner for stacked pages
_PACE_OR_TIME = re.compile(r"^(\d{1,2}:\d{2}(:\d{2})?(\.\d+)?(/[KkMm])?)\*?$")


def _ltype(s):
    s = s.strip()
    if re.match(r"^\d{1,4}$", s):
        return "I"
    if _PACE_OR_TIME.match(s):
        return "T"
    if re.match(r"^\d{1,4}\s+\S", s):
        return "N"          # 'place name' on one line
    if re.match(r"^[-–—]+$", s):
        return "D"
    if s in ("M", "F"):
        return "G"
    return "S"


def scan_stacked(text, pattern, build, header_re=None, stop_re=None, sex_hint=None, slug_="", order="auto"):
    """Walk non-blank lines; wherever the type string matches `pattern` (a regex over
    I/T/N/D/G/S), call build(group_lines) -> row dict. Lines matching header_re start a
    new Race. Returns list[Race]."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    types = "".join(_ltype(l) for l in lines)
    pat = re.compile(pattern)
    races, cur = [], None
    stopped = False
    i = 0
    while i < len(lines):
        if header_re and header_re.search(lines[i]) and types[i] in "SN":
            m_probe = pat.match(types, i)
            if not m_probe:
                stopped = False
                cur = Race(title=lines[i], sex=sex_from(lines[i], sex_hint), dist=dist_from(lines[i]))
                races.append(cur)
                i += 1
                continue
        if stop_re and stop_re.search(lines[i]) and types[i] == "S":
            stopped = True
            i += 1
            continue
        m = pat.match(types, i) if not stopped else None
        if m:
            grp = lines[i:m.end()]
            row = build(grp)
            if row is not None:
                if cur is None:
                    cur = Race(title="", sex=sex_hint)
                    races.append(cur)
                cur.rows.append(row)
            i = m.end()
        else:
            i += 1
    return [r for r in races if r.rows]


def _fin(t):
    return parse_time(t)


def vic2014(text, slug_=""):
    def build(g):
        # place, name, [team], bib, time, pace
        place = int(g[0])
        name = g[1]
        team = g[2] if len(g) == 6 else ""
        bib, t = g[-3], g[-2]
        return make_row(place, name, team, _fin(t), bib=bib, meet_slug=slug_)
    return scan_stacked(text, r"IS(?:S)?ITT", build, header_re=re.compile(r"^(WOMEN|MEN)\b", re.I), slug_=slug_)


def vertor(text, slug_=""):
    def build(g):
        m = re.match(r"^(\d+)\s+(.*)$", g[0])
        return make_row(int(m.group(1)), m.group(2), g[1], _fin(g[2]), meet_slug=slug_)
    return scan_stacked(text, r"NST", build, header_re=re.compile(r"^Event\s+\d+", re.I), slug_=slug_)


def oua2016(text, slug_=""):
    def build(g):
        place, bib, name = int(g[0]), g[1], g[2]
        rest = g[4:]
        # rest: [city] time pace [age] team
        k = 0
        if not _fin(rest[0]) or not re.search(r"\d", rest[0]) or not _PACE_OR_TIME.match(rest[0]):
            k = 1
        t = _fin(rest[k])
        team = rest[-1]
        return make_row(place, name, team, t, bib=bib, meet_slug=slug_)
    return scan_stacked(text, r"IISG(?:S)?TT(?:I)?S", build, header_re=re.compile(r"^(Men|Women)'s (Finish|\d)", re.I), slug_=slug_)


def donmills(text, slug_="", with_bib=True):
    def build(g):
        if with_bib:
            place, bib, t, first, last = int(g[0]), g[1], g[2], g[3], g[4]
            team = g[5] if len(g) > 5 else ""
        else:
            place, bib, t, first, last = int(g[0]), "", g[1], g[2], g[3]
            team = g[4] if len(g) > 4 else ""
        return make_row(place, f"{first} {last}", team, _fin(t), bib=bib, meet_slug=slug_)
    pat = r"IITSSS?" if with_bib else r"ITSSS?"
    hdr = re.compile(r"(INDIVIDUAL RESULTS|^\d+km (Men|Women)|^(Men|Women)'s \d+km)", re.I)
    return scan_stacked(text, pat, build, header_re=hdr, stop_re=re.compile(r"TEAM RESULTS|Team (Scores|Results)", re.I),
                        slug_=slug_)


def ronpynn(text, slug_=""):
    def build(g):
        return make_row(int(g[0]), g[3], g[4], _fin(g[5]), bib=g[2], meet_slug=slug_)
    return scan_stacked(text, r"I.ISSTT", build, header_re=re.compile(r"Overall Finish List", re.I), slug_=slug_)


def tru2017(text, slug_=""):
    def build(g):
        place, bib, nt = int(g[0]), g[1], g[2]
        m = re.match(r"^([^,]+,\s*[A-Za-z'À-ſ\-]+?)(?=[A-Z][a-z]|[A-Z]{2,}|U[A-Z])(.*)$", nt)
        # first boundary where lower->Upper happens after the comma
        mm = re.search(r"^(.+?,\s*\S*?[a-zà-ſ])([A-Z].*)$", nt)
        name, team = (mm.group(1), mm.group(2)) if mm else (nt, "")
        cat, age, t = g[5], g[6], g[7]
        r = make_row(place, name, team.strip(), _fin(t), bib=bib, meet_slug=slug_)
        r["year_of_eligibility"] = f"{cat}/{age}"
        return r
    return scan_stacked(text, r"IISDSSIT", build, header_re=re.compile(r"\b(Men|Women)'?s?\b.*\d\s?k", re.I), slug_=slug_)


def aus2016(text, slug_=""):
    def build(g):
        return make_row(int(g[0]), g[1], "", _fin(g[2]), meet_slug=slug_)
    return scan_stacked(text, r"IST T".replace(" ", ""), build, header_re=re.compile(r"Individual", re.I), slug_=slug_)


def eauclaire2015(text, slug_=""):
    def build(g):
        return make_row(int(g[0]), g[2], g[4], _fin(g[8]), year=g[3], meet_slug=slug_)
    return scan_stacked(text, r"IISSITTTT", build, header_re=re.compile(r"^(Men|Women)\s+\d+M", re.I), slug_=slug_)


# ---------------------------------------------------------------- runhigh-style lines inside Trackie text
RH_LINE = re.compile(r"^\s*(\d+)\s+(?:(\d+)\s+)?(?:(\d+)\s+)?(.+?),\s*(\w{1,3})\s+(?:(\d+:\d\d)\s+)?(\d+:\d\d(?:\.\d)?)\s+(\d+:\d\d)\s*(.*?)\s*$")


def runhigh_line(line, slug_="", idfirst=None):
    m = RH_LINE.match(line)
    if not m:
        return None
    a, b, c, name, yr, _, fin, _, team = m.groups()
    if idfirst:
        place = int(b) if b is not None else int(a)
    elif c is not None:
        place = int(b)          # id, place, score
    else:
        place = int(a)          # place, score
    return make_row(place, name, team, parse_time(fin), year=yr, meet_slug=slug_)


EC_LINE = re.compile(r"^\s*(\d+)\s+(\d+)\s+(?:(\d+)\s+)?(.+?)\s+(\d+:\d\d\.\d)\s*(.*?)\s*$")


def eauclaire2014(text, slug_=""):
    """Overall lists ('ID# PLACE SCORE FINISHER TIME TEAM'); men first, women second."""
    races, cur = [], None
    on = False
    for line in text.splitlines():
        if re.match(r"^\s*ID#\s+PLACE\s+SCORE", line):
            on = True
            cur = Race(title="Eau Claire list %d" % (len(races) + 1), sex="M" if not races else "F")
            races.append(cur)
            continue
        if re.match(r"^\s*(PLACE\s+TEAM|ID#\s+PLACE\s+FINISHER|Individuals|Incomplete Teams)", line) or re.match(r"^Total Time", line):
            on = False if not re.match(r"^\s*ID#", line) else on
            if re.match(r"^\s*(PLACE\s+TEAM|Individuals)", line):
                on = False
            continue
        if not on or cur is None:
            continue
        m = EC_LINE.match(line)
        if not m:
            continue
        idn, place, score, name, tm, team = m.groups()
        name = re.sub(r",\s*\w{1,3}$", "", name)
        cur.rows.append(make_row(int(place), name, team, parse_time(tm), bib=idn, meet_slug=slug_))
    return [r for r in races if r.rows]
