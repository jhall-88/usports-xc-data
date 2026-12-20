"""Format-family parsers for the pdfB part. Entry point: parse_file()."""
from __future__ import annotations

import re

from xc_data.parse.formats.pdf_layout_common import (TIME_RE, is_time, parse_time, tokens, split_name, YOUTH_RE, sex_from, dist_from,
                         STATUS_WORDS)

YEAR_TOK = re.compile(r"^(\d{1,2}|[MF]\d{2}|FR|SO|JR|SR|GR|5Y|E\d|Y\d)$")
GRADES = {"FR", "SO", "JR", "SR", "GR", "5Y"}


def new_race(title, sex=None, dist=None, division=""):
    return dict(title=title, sex=sex if sex else sex_from(title), dist_km=dist if dist else dist_from(title),
                division=division, rows=[], notes=[])


def keep_title(title):
    """True if title looks like a university/senior/open race (not youth, masters, collegial)."""
    return not YOUTH_RE.search(title)


def row_from_time_tail(toks_right):
    """Strip trailing points/heat ints and seed/avg times from right-hand tokens.
    Returns (team_tokens, time_s|None, status|None, ok)."""
    t = [x for x in toks_right]
    # trailing ints only if a time/status sits to their left
    def has_time(ts):
        return any(is_time(x) or x.upper() in STATUS_WORDS for x in ts)
    while t and re.fullmatch(r"\d{1,3}", t[-1]) and has_time(t[:-1]):
        t.pop()
    if not t:
        return [], None, None, False
    last = t[-1]
    if is_time(last):
        time_s = parse_time(last)
        t.pop()
        while t and is_time(t[-1]):
            t.pop()
        return t, time_s, "FIN", True
    if last.upper() in STATUS_WORDS:
        t.pop()
        return t, None, STATUS_WORDS[last.upper()], True
    return t, None, None, False


# ====================================================================== Hy-Tek
SEC_RE = re.compile(r"^(?P<lab>.*?)\s*(?:Results|R[ée]sultats)\s*-\s*(?P<sx>Men|Women|Hommes|Femmes|Mixed)(?P<rest>.*)$", re.I)


def parse_hytek(lay_pages):
    lines = []
    for p in lay_pages:
        lines += p.split("\n")
    races = {}
    order = []
    cur_title = None
    cur_section = ""
    cur_sex = None
    team_col = None
    in_ind = False
    cur = None
    unparsed = []
    team_mode = False
    prev_nonblank = ""
    i = 0
    n = len(lines)
    while i < n:
        ln = lines[i]
        s = ln.strip()
        i += 1
        if not s:
            continue
        if re.match(r"^(#\s*)?(Comp#\s+)?(Name|Nom)\s+.*\b(Team|School|\u00c9quipe|Equipe|\u00c9cole|Ecole)\b", s) and i < n and re.fullmatch(r"=+", lines[i].strip()) \
                and not re.fullmatch(r"=+", (lines[i - 3].strip() if i >= 3 else "x")):
            # header printed before the ==== rule (UPEI style): title is the line above the header
            m = re.search(r"\b(Team|School|\u00c9quipe|Equipe|\u00c9cole|Ecole)\b", ln)
            team_col = m.start() if m else None
            cur_title = prev_nonblank
            cur_section = ""
            cur_sex = None
            in_ind = True
            team_mode = False
            cur = None
            i += 1
            continue
        if re.fullmatch(r"=+", s):
            # header block: the line after is the column header (if it names Name/Nom)
            nxt = lines[i].strip() if i < n else ""
            if re.match(r"^(#\s*)?(Comp#\s+)?(Name|Nom)\b", nxt):
                hdr = lines[i]
                m = re.search(r"\b(Team|School|Équipe|Equipe|École|Ecole)\b", hdr)
                team_col = m.start() if m else None
                cur_title = prev_nonblank
                cur_section = ""
                cur_sex = None
                in_ind = True
                team_mode = False
                cur = None
                i += 1
                continue
            prev_nonblank = s
            continue
        if s.startswith("Team Scores"):
            in_ind = False
            team_mode = True
            continue
        msec = SEC_RE.match(s)
        if msec and in_ind and not team_mode:
            cur_section = (msec.group("lab") or "").strip()
            sx = msec.group("sx").lower()
            cur_sex = "F" if sx in ("women", "femmes") else ("M" if sx in ("men", "hommes") else None)
            cur = None
            continue
        if s.startswith("...."):
            # continuation header of the same event (rows follow)
            in_ind = not team_mode
            prev_nonblank = s.lstrip(".")
            continue
        if re.search(r"Hy-Tek's MEET MANAGER", s):
            continue
        mrow = re.match(r"^(\d+|--)\s+\S", s)
        if mrow and in_ind and cur_title is not None:
            key = (cur_title, cur_section, cur_sex)
            if cur is None or cur["_key"] != key:
                if key in races:
                    cur = races[key]
                else:
                    cur = new_race(cur_title, sex=cur_sex or None, division=cur_section)
                    if cur_sex:
                        cur["sex"] = cur_sex
                    if cur["dist_km"] is None:
                        cur["dist_km"] = dist_from(cur_section)
                    cur["_key"] = key
                    races[key] = cur
                    order.append(key)
            row = hytek_row(ln, team_col)
            if row:
                kk = (row["place"], row["name"])
                if row["place"] is not None and kk in cur.setdefault("_seen", set()):
                    continue
                cur["_seen"].add(kk)
                cur["rows"].append(row)
            else:
                unparsed.append(s)
            continue
        prev_nonblank = s
    out = [races[k] for k in order]
    for r in out:
        r.pop("_key", None)
        r.pop("_seen", None)
        if unparsed:
            r["notes"].append(f"{len(unparsed)} unparsed row-like lines in file (e.g. {unparsed[0][:50]!r})")
    return out


def hytek_row(ln, team_col):
    tk = tokens(ln)
    if not tk:
        return None
    pl = tk[0][1]
    place = None if pl == "--" else int(pl)
    rest = tk[1:]
    bib = ""
    while rest and re.fullmatch(r"#?\d+", rest[0][1]) and len(rest) > 2:
        # leading bib / comp#: only if followed by a name-like token
        if re.search(r"[A-Za-z]", rest[1][1]):
            bib = rest[0][1].lstrip("#")
            rest = rest[1:]
        break
    if team_col is not None:
        left = [x for x in rest if x[0] < team_col - 2]
        right = [x for x in rest if x[0] >= team_col - 2]
    else:
        left, right = rest, []
    notime = False
    yr = ""
    if len(left) >= 2 and YEAR_TOK.match(left[-1][1]) and "," in " ".join(x[1] for x in left[:-1]):
        yr = left[-1][1]
        left = left[:-1]
    elif len(left) >= 3 and YEAR_TOK.match(left[-1][1]):
        yr = left[-1][1]
        left = left[:-1]
    # if the layout put everything on the left (no team col), peel time tail here
    teamt, time_s, status, ok = row_from_time_tail([x[1] for x in right])
    if not ok and team_col is None:
        return None
    if not ok and place is not None and right:
        # rows with a points column but no time (e.g. Vert et Or 2017 women): keep place, blank time
        t2 = [x[1] for x in right]
        while t2 and re.fullmatch(r"\d{1,3}", t2[-1]):
            t2.pop()
        if t2 and not any(is_time(x) for x in t2):
            teamt, time_s, status, ok = t2, None, "FIN", True
            notime = True
    if not ok:
        # maybe time spilled into left side due to long name
        allt = [x[1] for x in left + right]
        teamt2, time_s, status, ok2 = row_from_time_tail(allt)
        if not ok2:
            return None
    name = " ".join(x[1] for x in left)
    if not name:
        return None
    if not yr and len(teamt) > 1 and re.fullmatch(r"[MWF]?\d{2}", teamt[0]):
        teamt = teamt[1:]
    return dict(place=place, name=name, team=" ".join(teamt), time_s=time_s, status=status, bib=bib,
                yr=yr if yr in GRADES else "")



# ====================================================================== shared helpers
GRADE_SET = {"FR", "SO", "JR", "SR", "GR", "5Y"}


def mk_row(place, name, team, time_s, status="FIN", bib="", yr="", first=None, last=None):
    d = dict(place=place, name=name.strip(), team=(team or "").strip(), time_s=time_s, status=status, bib=str(bib or ""),
             yr=yr if yr in GRADES else "")
    if first is not None:
        d["first"], d["last"] = first, last
    return d


def undouble(s):
    """Collapse bold-overstrike text ('RRaaccee ##22' -> 'Race #2') token by token."""
    def dbl(t):
        return len(t) >= 4 and len(t) % 2 == 0 and any(c.isalpha() for c in t) and all(t[i] == t[i + 1] for i in range(0, len(t), 2))
    if not any(dbl(t) for t in s.split(" ")):
        return s
    out = []
    for tok in s.split(" "):
        if len(tok) >= 2 and len(tok) % 2 == 0 and all(tok[i] == tok[i + 1] for i in range(0, len(tok), 2)):
            out.append(tok[::2])
        else:
            out.append(tok)
    return " ".join(out)


def lines_of(pages):
    out = []
    for p in pages:
        out += p.split("\n")
    return out


def last_time(toks):
    """last time-like token in list -> (idx, seconds) or (None, None)"""
    for k in range(len(toks) - 1, -1, -1):
        if is_time(toks[k]):
            return k, parse_time(toks[k])
    return None, None


# ====================================================================== Running by Design / "LICENSED TO" (Easyware)
GRADE_TOK = re.compile(r"^(E\d|R|[A-Z]\d|FR|SO|JR|SR|GR|PR|Y\d|\d{1,2})$")


def parse_rbd(lay_pages):
    races, cur, in_ind = [], None, False
    for ln in lines_of(lay_pages):
        s = ln.strip()
        m = re.match(r"^Event\s*#?\s*\d+\s+(.*)$", s)
        if m:
            # page headers repeat the event line on every page: only a new title starts a new race
            if cur is None or cur["title"] != m.group(1):
                cur = new_race(m.group(1))
                races.append(cur)
                in_ind = False
            continue
        if re.match(r"^PLACE\s+PLACE\s+NUM\s+NAME", s):
            if cur is not None and cur["rows"]:
                cur = new_race(cur["title"])      # a second race printed under the same event title
                races.append(cur)
            in_ind = True
            continue
        if re.match(r"^PLACE\s+TEAM\s+SCORE", s) or s.startswith("Top 5"):
            in_ind = False
            continue
        if not (in_ind and cur) or not s:
            continue
        tk = s.split()
        if not tk[0].isdigit():
            continue
        k = 0
        ints = []
        while k < len(tk) and tk[k].isdigit():
            ints.append(tk[k]); k += 1
        rest = tk[k:]
        if not rest or len(ints) < 2:
            continue
        # tail: time, avg/km time, optional team place
        rt = [re.sub(r"[#!$%*]+$", "", x) for x in rest]
        if not rt or not is_time(rt[-1]):
            # DNF-like rows
            continue
        t_s = parse_time(rt.pop())
        if rt and is_time(rt[-1]):
            rt.pop()
        if rt and rt[-1].isdigit():
            rt.pop()
        # name = leading non-caps tokens; skip age ints
        j = 1
        while j < len(rt) and not (rt[j].isupper() and len(rt[j]) >= 2 and not (rt[j].endswith(".") and len(rt[j]) <= 3)) \
                and not (rt[j].isdigit()):
            j += 1
        if j < len(rt) and rt[j].isdigit():
            j2 = j
            j = j2
        nm = rt[:j]
        while len(nm) > 2 and re.fullmatch(r"[A-Z]", nm[-1]):
            nm = nm[:-1]
        name = " ".join(nm)
        team = rt[j:]
        while team and (GRADE_TOK.match(team[0]) and (len(team) > 1)):
            team = team[1:]
        if not name:
            continue
        cur["rows"].append(mk_row(int(ints[0]), name, " ".join(team), t_s, bib=ints[-1]))
    return [r for r in races if r["rows"]]


# ====================================================================== RSEQ / Vert et Or / Quebec provincial (Nom Ecole/Club Temps)
def parse_rseq(lay_pages):
    lines = lines_of(lay_pages)
    races, cur = [], None
    name_col = team_col = None
    alt = False
    last_title = ""
    pend_title = ""
    for idx, ln in enumerate(lines):
        s = ln.strip()
        if not s:
            continue
        if re.search(r"r[ée]sultats individuels", s, re.I):
            # title = nearest preceding line containing km or _Univ
            t = ""
            for b in range(idx - 1, max(idx - 6, -1), -1):
                if re.search(r"\d\s*km|km\)|[HFM]_", lines[b]):
                    t = lines[b].strip()
                    break
            if t != last_title or cur is None:
                cur = new_race(re.sub(r"\s+", " ", t))
                races.append(cur)
                last_title = t
            continue
        if re.search(r"r[ée]sultats par [ée]quipes?", s, re.I):
            cur = None
            continue
        if re.match(r"^Overall\s+place", s):
            name_col = ln.find("Nom")
            team_col = ln.find("Ecole")
            alt = False
            continue
        if re.match(r"^Rang\s+Temps", s):
            name_col = ln.find("Nom")
            team_col = max(ln.find("\u00c9cole"), ln.find("Ecole"))
            alt = True
            continue
        if cur is None or name_col is None:
            continue
        if alt:
            tk = tokens(ln)
            if len(tk) < 5 or not tk[0][1].isdigit() or not is_time(tk[1][1]):
                continue
            body = [x for x in tk[3:]]
            nm = [x for x in body if x[0] < team_col - 2]
            tm = [x for x in body if x[0] >= team_col - 2]
            while tm and (re.fullmatch(r"\d{4}", tm[-1][1]) or tm[-1][1].upper() in ("SC", "HC", "X")):
                tm.pop()
            if nm:
                cur["rows"].append(mk_row(int(tk[0][1]), " ".join(x[1] for x in nm), " ".join(x[1] for x in tm),
                                          parse_time(tk[1][1]), bib=tk[2][1]))
            continue
        tk = tokens(ln)
        if not tk or not tk[0][1].isdigit():
            continue
        if not is_time(tk[-1][1]) and tk[-1][1].upper() not in STATUS_WORDS:
            continue
        k = 0
        while k < len(tk) and tk[k][1].isdigit():
            k += 1
        left = tk[:k]
        rest = tk[k:]
        mid = [x for x in rest if x[0] < team_col - 2]
        right = [x for x in rest if x[0] >= team_col - 2]
        if not left or not mid or not right:
            continue
        tail = right[-1][1]
        team = " ".join(x[1] for x in right[:-1])
        if is_time(tail):
            t_s, st = parse_time(tail), "FIN"
        else:
            t_s, st = None, STATUS_WORDS[tail.upper()]
        bib = left[-1][1] if len(left) >= 2 else ""
        cur["rows"].append(mk_row(int(left[0][1]), " ".join(x[1] for x in mid), team, t_s, st, bib))
    return [r for r in races if r["rows"]]


def parse_rseq2018_full(plain_pages):
    """RSEQ 2018: 'Position Equipe Dossard Athlete Naissance Temps' rows with section titles."""
    races, cur, in_ind = [], None, False
    for ln in lines_of(plain_pages):
        s = ln.strip()
        m = re.match(r"^(\d+)\s*km\s+(.*)$", s)
        if m:
            cur = new_race(s)
            races.append(cur)
            continue
        m = re.match(r"^(\d+)\s+(.+?)\s+(\d+)\s+([^,\d]+,\s*[^\d]+?)\s+(\d{4})\s+(" + TIME_RE + r")$", s)
        if m and cur is not None:
            cur["rows"].append(mk_row(int(m.group(1)), m.group(4), m.group(2), parse_time(m.group(6)), bib=m.group(3)))
            continue
        m = re.match(r"^(\d+)\s+(.+?)\s+(\d+)\s+([^,\d]+,\s*[^\d]+?)\s+(\d{4})\s+(Abs\w*|DNF|DQ|Dis\w*)", s, re.I)
        if m and cur is not None:
            cur["rows"].append(mk_row(None, m.group(4), m.group(2), None, "DNF", m.group(3)))
    return [r for r in races if r["rows"]]


# ====================================================================== FinishTiming "OFFICIAL MEET REPORT"
MR_RE = re.compile(
    r"(?P<pl>\d{1,4})\s*(?P<last>[A-ZÀ-Ý'’\-\. ]+),\s+(?P<first>[A-Za-zÀ-ÿ'’\-\.]+(?: [A-Za-zÀ-ÿ'’\-\.]+)??)"
    r"(?:\s+(?P<yr>FR|SO|JR|SR|GR|5Y))?(?:\s+(?P<bib>\d+))?\s+(?P<team>[A-Za-zÀ-ÿ'’\-\.&/\(\) ]+?)\s+"
    r"(?P<score>-|\d+|\(\d+\))\s+(?P<time>" + TIME_RE + r")(?:\s+(?:---|\d+:\d\d(?:\.\d)?))*")


def parse_meetreport(plain_pages):
    races, cur = [], None
    race_no = ""
    for ln in lines_of(plain_pages):
        s = undouble(ln.strip())
        mr = re.match(r"^Race #(\d+)", s)
        if mr:
            race_no = mr.group(1)
            continue
        m = re.match(r"^(?:MEN|WOMEN)\b.*(?:Kilomet|km|K\b)|^(?:Men|Women)'?s?\b.*(?:km|K)\b", s, re.I)
        if m and "INDIVIDUAL" not in s.upper() and len(s) < 60:
            cur = new_race(s)
            cur["title"] = f"Race #{race_no} {s}"
            races.append(cur)
            continue
        if cur is None:
            continue
        s = re.sub(r"\s*-\s*R\b", "", s)
        for mm in MR_RE.finditer(s):
            cur["rows"].append(mk_row(int(mm.group("pl")), f"{mm.group('last').strip()}, {mm.group('first')}", mm.group("team"),
                                      parse_time(mm.group("time")), bib=mm.group("bib") or "", yr=mm.group("yr") or ""))
    return merge_all([r for r in races if r["rows"]])


# ====================================================================== Inland Empire (text report)
def parse_inland(lay_pages):
    races, cur, title = [], None, ""
    for ln in lines_of(lay_pages):
        s = ln.strip()
        if re.search(r"Inland Empire (Men|Women)", s) and not s.startswith("Place"):
            title = s
            cur = None
            continue
        m = re.match(r"^(\d+)\.\s+(\d+)\s+(?:(\d+)\s+)?(.+?)\s+([MF])\s+(.*?)\s*(" + TIME_RE + r")\s+(\d+:\d\d)\s*$", s)
        if m:
            sx = m.group(5)
            if cur is None or cur["sex"] != sx:
                cur = new_race(title, sex=sx)
                cur["dist_km"] = None
                cur["notes"].append("sex taken from the M/F column (heading text unreliable); distance not stated")
                races.append(cur)
            cur["rows"].append(mk_row(int(m.group(1)), m.group(4), m.group(6), parse_time(m.group(7)), bib=m.group(2)))
    return [r for r in races if r["rows"]]


# ====================================================================== "Overall Finish List" (Bradley, EMU, UND Ron Pynn)
def parse_finishlist(lay_pages, plain_pages):
    races, cur, active = [], None, False
    for ln in lines_of(lay_pages):
        s = ln.strip()
        if re.search(r"Final Team Results|Team Results|Team Score", s):
            active = False
            continue
        if re.match(r"^Place\s+Score\s+Bib", s):
            active = True
            continue
        if re.match(r"^(Men|Women)'s\b", s) and not re.search(TIME_RE, s):
            if cur is None or cur["title"] != s:
                cur = new_race(s)
                races.append(cur)
            continue
        if not (active and cur is not None):
            continue
        m = re.match(r"^(\d+)\s+(\(.*?\)|\S+)\s+(\d+)\s+(.*)$", s)
        if not m:
            continue
        rest = m.group(4)
        toks = rest.split()
        if toks and "/" in toks[-1]:
            toks = toks[:-1]
        k, t_s = last_time(toks)
        if k is None:
            continue
        flds = [f for f in re.split(r"\s{2,}", rest) if f]
        if len(flds) < 3 or len(flds[0].split()) > 3:
            # single-space layout: name = first two tokens, team = tokens up to the first time
            kk = [j for j, t in enumerate(rest.split()) if is_time(t)][0]
            pre = rest.split()[:kk]
            flds = [" ".join(pre[:2]), " ".join(pre[2:])]
            if len(pre) < 3:
                continue
        name, team = flds[0], flds[1]
        yr = ""
        # team may carry the grade when only one space separates them
        mt = re.match(r"^(.*?)\s+(FR|SO|JR|SR|GR)$", team)
        if mt:
            team, yr = mt.group(1), mt.group(2)
        elif len(flds) > 3 and flds[2] in GRADE_SET:
            yr = flds[2]
        cur["rows"].append(mk_row(int(m.group(1)), name, team, t_s, "FIN", m.group(3), yr))
    return [r for r in races if r["rows"]]


# ====================================================================== Leone timing (Buffalo)
def parse_leone(lay_pages):
    races, cur = [], None
    for ln in lines_of(lay_pages):
        s = ln.strip()
        if re.search(r"(MENS|WOMENS|MEN'S|WOMEN'S) RACE", s, re.I):
            cur = new_race(s)
            races.append(cur)
            continue
        if s.startswith("TEAM SCORES"):
            cur = None
        if cur is None:
            continue
        m = re.match(r"^(\d+)\s+(\(\s*\d+\)|\d+)?\s*(.+?)\s+(FR|SO|JR|SR|GR)\s+(?:(\d+)\s+)?(.*?)\s*(" + TIME_RE + r")(?:\s+\d+:\d\d)?\s*$", s)
        if m:
            cur["rows"].append(mk_row(int(m.group(1)), m.group(3), m.group(6), parse_time(m.group(7)), yr=m.group(4)))
            continue
        m = re.match(r"^(\d+)\s+(\(\s*\d+\)|\d+)?\s*(\S+(?: \S+)?)\s+(.+?)\s+(" + TIME_RE + r")(?:\s+\d+:\d\d)?\s*$", s)
        if m and re.search(r"[A-Za-z]", m.group(3)):
            cur["rows"].append(mk_row(int(m.group(1)), m.group(3), m.group(4), parse_time(m.group(5))))
    return [r for r in races if r["rows"]]


# ====================================================================== Texas A&M
def parse_texas(plain_pages):
    races, cur = [], None
    for ln in lines_of(plain_pages):
        s = ln.strip()
        if re.match(r"^(Men|Women)'s\s+\d+k", s, re.I):
            cur = new_race(s)
            races.append(cur)
            continue
        m = re.match(r"^(\d+)\s+(.+)$", s)
        if m and cur is not None and re.search(TIME_RE, s) and re.search(r"\d\s*$", s):
            toks = m.group(2).split()
            idxs = [k for k, t in enumerate(toks) if is_time(t)]
            if not idxs:
                continue
            pre = toks[:idxs[0]]
            t_s = parse_time(toks[idxs[-1]])
            if len(pre) < 3:
                continue
            nm = pre[:2]
            rest = pre[2:]
            yr = ""
            if rest and rest[0] in GRADE_SET:
                yr = rest[0]; rest = rest[1:]
            cur["rows"].append(mk_row(int(m.group(1)), " ".join(nm), " ".join(rest), t_s, yr=yr))
    return [r for r in races if r["rows"]]


# ====================================================================== Paul Short (runhigh.com)
PS_RE = re.compile(r"(?P<bib>\d{3,4})\s+(?P<pl>\d{1,4})\s+(?:(?P<tp>\d{1,3})\s+)?(?P<name>[^,\d][^,]*?),\s+(?P<gr>\w{1,3})\s+"
                   r"(?:(?P<split>\d:\d\d)\s+)?(?P<time>\d{1,2}:\d\d)\s+(?P<pace>\d:\d\d)\s+(?P<team>[A-Za-z][A-Za-z\.\'’&\- \(\)]*?)(?=\s+\d{3,4}\s+\d{1,4}\s|\s*$)")


PS2_RE = re.compile(r"(?P<pl>\d{1,4})\s+(?P<tp>\d{1,3})\s+(?P<name>[^,\d][^,]*?),\s+(?P<gr>\w{1,3})\s+(?P<bib>\d{1,4})\s+"
                    r"(?:(?P<split>\d:\d\d)\s+)?(?P<time>\d{1,2}:\d\d)\s+(?P<pace>\d:\d\d)\s+(?P<team>[A-Za-z][A-Za-z\.\'’&\- \(\)]*?)(?=\s+\d{1,4}\s+\d{1,3}\s+[A-Z]|\s*$)")


def parse_paulshort(plain_pages):
    lines = lines_of(plain_pages)
    title = " ".join(l.strip() for l in lines[:3])
    r = new_race(title)
    seen = set()
    for ln in lines:
        for m in list(PS_RE.finditer(ln)) + list(PS2_RE.finditer(ln)):
            if m.group("team").startswith("Total"):
                continue
            pl = int(m.group("pl"))
            if pl in seen:
                continue
            seen.add(pl)
            r["rows"].append(mk_row(pl, m.group("name"), m.group("team"), parse_time(m.group("time")), bib=m.group("bib")))
    r["rows"].sort(key=lambda x: x["place"])
    if re.search(r"WOMEN", title, re.I):
        r["sex"] = "F"
    elif re.search(r"MEN", title, re.I):
        r["sex"] = "M"
    return [r] if r["rows"] else []


# ====================================================================== Roy Griak (team-grouped, two column)
def parse_griak(plain_pages):
    races, cur = [], None
    team = None
    for ln in lines_of(plain_pages):
        s = ln.strip()
        m = re.match(r"^Roy Griak Cross Invitational - (.*)$", s)
        if m:
            cur = new_race(m.group(1))
            races.append(cur)
            continue
        m = re.match(r"^\d+\.\s+\d+\s+(.+?)\s+\(\d", s)
        if m:
            team = m.group(1)
            continue
        if cur is None or team is None:
            continue
        for mm in re.finditer(r"(?:^|\s)(\d{1,2})\s+(?:\(\s*)?(\d{1,4})\)?\s+(\d{3,4})\s+([A-Za-zÀ-ÿ'’\.\- ]+?)\s+(FR|SO|JR|SR|GR|\d|[A-Z]{2})\s+(" + TIME_RE + ")", s):
            cur["rows"].append(mk_row(int(mm.group(2)), mm.group(4), team, parse_time(mm.group(6)), bib=mm.group(3)))
    return merge_all([r for r in races if r["rows"]])


# ====================================================================== Loyola Lakefront (Individual Results pages)
def parse_loyola(lay_pages):
    races, cur, lastp = [], None, 10 ** 9
    started = False
    for ln in lines_of(lay_pages):
        s = ln.strip()
        if s.startswith("Individual Results"):
            started = True
            continue
        if not started:
            continue
        m = re.match(r"^(\d+)\s+(\d+)?\s*(\d+)\s+(.+?)\s+([mf])\s+(?:(FR|SO|JR|SR|GR|5Y)\s+)?(.+?)\s+(" + TIME_RE + r")\s+(\d+:\d\d)\s*$", s)
        if m:
            pl = int(m.group(1))
            if cur is None or pl < lastp:
                cur = new_race(f"Loyola race {len(races) + 1}", sex=m.group(5).upper())
                races.append(cur)
            lastp = pl
            cur["rows"].append(mk_row(pl, m.group(4), m.group(7), parse_time(m.group(8)), bib=m.group(3), yr=m.group(6) or ""))
    for r in races:
        r["dist_km"] = 8.0 if r["sex"] == "M" else 5.0
        r["notes"].append("distance assumed from team-results headings (men 8K, women 5K); title in file mislabelled")
    return [r for r in races if r["rows"]]


# ====================================================================== simple column tables (plain text)
T = TIME_RE


def _ft_rows(cur, lines, rx, build):
    for ln in lines:
        m = rx.match(ln.strip())
        if m:
            row = build(m)
            if row:
                cur["rows"].append(row)


def parse_simple(kind, plain_pages, lay_pages):
    lines = lines_of(plain_pages)
    races = []

    def start(title, **kw):
        r = new_race(title, **kw)
        races.append(r)
        return r

    cur = None
    if kind == "brock":
        rx = re.compile(r"^(\d+)(?: (\d+))? (\S+) (\S+) (.+?) (" + T + r")$")
        for ln in lines:
            s_ = ln.strip()
            if re.search(r"(Women|Men)'s \d+km Results$", s_):
                cur = start(s_)
            elif re.search(r"Team Results", s_):
                cur = None
            elif cur is not None:
                m = rx.match(s_)
                if m:
                    cur["rows"].append(mk_row(int(m.group(1)), f"{m.group(3)} {m.group(4)}", m.group(5), parse_time(m.group(6)),
                                              first=m.group(3), last=m.group(4)))
    elif kind == "capital17":
        rx = re.compile(r"^(\d+)(?: (\d+))? (\S+) (\S+)(?: (.+?))? (" + T + r")$")
        for ln in lines:
            s_ = ln.strip()
            if re.match(r"^JIM HOWE MEMORIAL RACE - (MEN|WOMEN)$", s_):
                if cur is None or cur["title"] != s_:
                    cur = start(s_, dist=5.0 if False else None)
            elif "TEAM SCORING" in s_:
                cur = None
            elif cur is not None:
                m = rx.match(s_)
                if m:
                    cur["rows"].append(mk_row(int(m.group(1)), f"{m.group(4)} {m.group(3)}", m.group(5), parse_time(m.group(6)),
                                              first=m.group(4), last=m.group(3)))
    elif kind == "aus17":
        rx = re.compile(r"^(\d+) (\d+) (\S+) (\S+) (.+?) (" + T + r")$")
        cur = start(lines[0].strip() if lines else "")
        for ln in lines:
            if "Teams" in ln and "Cross Country" in ln:
                break
            m = rx.match(ln.strip())
            if m:
                cur["rows"].append(mk_row(int(m.group(1)), f"{m.group(3)} {m.group(4)}", m.group(5), parse_time(m.group(6)),
                                          bib=m.group(2), first=m.group(3), last=m.group(4)))
    elif kind == "aus17m":
        cur = start("Mens 10K Overall Results")
        seen = set()
        for ln in lines:
            m = re.match(r"^(\d+) ([A-Z]+) (.+?),[\u2013\-] (Male|Female) (\d\d:\d\d:\d\d(?:\.\d+)?) \d\d:\d\d \d+ (\d+)$", ln.strip())
            if m and int(m.group(1)) not in seen:
                seen.add(int(m.group(1)))
                team = re.sub(r"(?<=[a-z\.])(?=[A-Z])", " ", m.group(3))
                team = re.sub(r"Universityof", "University of ", team)
                team = re.sub(r"\bof(?=[A-Z])", "of ", team)
                team = re.sub(r"(?<=[a-z])(?=\bUniversity)", " ", team)
                team = re.sub(r"\s+", " ", team).strip()
                r_ = mk_row(int(m.group(1)), m.group(2), team, parse_time(m.group(5)), bib=m.group(6))
                r_["squished"] = True
                cur["rows"].append(r_)
        cur["notes"].append("names squished (no spaces) in source; split via names seen in other 2017 files where possible")
    elif kind == "rouge":
        rx = re.compile(r"^(\d+) (\S+) (\S+) (.+?) (\d+) (" + T + r")$")
        for ln in lines:
            s_ = ln.strip()
            m = re.match(r"^(\d+) KM$", s_)
            if m:
                km = float(m.group(1))
                if cur is None or cur["dist_km"] != km:
                    cur = start(s_, dist=km, sex="F" if km == 8 else "M")
                    cur["notes"].append("sex inferred from distance (8 KM women, 10 KM men; heading has no sex)")
                continue
            m = rx.match(s_)
            if m and cur is not None:
                cur["rows"].append(mk_row(int(m.group(5)), f"{m.group(2)} {m.group(3)}", m.group(4), parse_time(m.group(6)),
                                          bib=m.group(1), first=m.group(2), last=m.group(3)))
    elif kind == "bison":
        rx = re.compile(r"^(?:(\d+)\. )?(\S+(?: \S+)?) (U of M|Alumni|Friend|[A-Za-z ]+?) (" + T + r")$")
        for ln in lines:
            s_ = ln.strip()
            if re.match(r"^(WOMEN|MEN)\s*\(", s_):
                cur = start(s_)
                continue
            if cur is None:
                continue
            m = re.match(r"^(?:(\d+)\.\s+)?(.+?)\s+(" + T + r")$", s_)
            if m:
                body = m.group(2).split()
                # name = first two tokens, rest team
                nm = " ".join(body[:2])
                team = " ".join(body[2:])
                if len(body) >= 3 and body[1].lower() in ("passler-bates",):
                    pass
                cur["rows"].append(mk_row(int(m.group(1)) if m.group(1) else None, nm, team, parse_time(m.group(3))))
    elif kind == "stewart18":
        rx = re.compile(r"^(\d+) (\d+) ([^,]+), (\S+(?: \S+)??) (\S+) (\d\d:" + T + r") (\d+) ([MF]) (\S+)$")
        for ln in lines:
            m = rx.match(ln.strip())
            if m:
                key = (m.group(8), m.group(9))
                if cur is None or cur.get("_k") != key:
                    cur = start(f"Stewart Cup {m.group(8)} {m.group(9)}", sex=m.group(8), dist=dist_from(m.group(9)))
                    cur["_k"] = key
                cur["rows"].append(mk_row(int(m.group(1)), f"{m.group(3)}, {m.group(4)}", m.group(5), parse_time(m.group(6)), bib=m.group(2)))
        for r in races:
            r.pop("_k", None)
    elif kind == "ubco":
        rx = re.compile(r"^(\d+) (\d+) (\S+) (\S+) (\S+)(?: (\d+))?$")
        rx2 = re.compile(r"^(\d+) (\d+) (\S+(?: \S+)?) (\S+) (" + T + r")(?: \d+)?$")
        for ln in lines:
            s_ = ln.strip()
            if s_.startswith("UBCO Invite"):
                cur = start(s_)
                continue
            m = re.match(r"^(\d+) (\d+) (.+?) (\S+) (" + T + r")(?: (\d+))?$", s_)
            if m and cur is not None:
                cur["rows"].append(mk_row(int(m.group(1)), m.group(3), m.group(4), parse_time(m.group(5)), bib=m.group(2)))
    elif kind == "sleddog":
        for ln in lines:
            s_ = ln.strip()
            m = re.match(r"^Event - (.*)$", s_)
            if m:
                ttl = m.group(1)
                if cur is None or cur["title"] != ttl:
                    cur = start(ttl)
                continue
            m = re.match(r"^(\d+) (\d+) (\S+(?: \S+)??) (\S+) (.+?) (" + T + r")(?: .*)?$", s_)
            if m and cur is not None:
                body = m.group(3) + " " + m.group(4)
                cur["rows"].append(mk_row(int(m.group(1)), body, m.group(5), parse_time(m.group(6)), bib=m.group(2)))
    elif kind == "sask":
        for ln in lines:
            s_ = ln.strip()
            if re.match(r"^(Open|Junior|Masters|Youth|Midget|Bantam|Pee Wee)\b.*(Men|Women|Girls|Boys)", s_) or re.match(r"^(Open) (Women|Men)$", s_):
                cur = None if "Teams" in s_ else start(s_)
                continue
            m = re.match(r"^(\d+)\. (.+?) (" + T + r")$", s_)
            if m and cur is not None:
                body = m.group(2).split()
                cur["rows"].append(mk_row(int(m.group(1)), " ".join(body[:2]), " ".join(body[2:]), parse_time(m.group(3))))
    return [r for r in races if r["rows"]]


def parse_canwest(lay_pages):
    """Canada West 2019: overall list lacks teams; team code comes from the team-grouped listing (joined on bib)."""
    CODES = {"CAL": "Calgary", "ALB": "Alberta", "SAS": "Saskatchewan", "USK": "Saskatchewan", "MAN": "Manitoba", "REG": "Regina",
             "UBC": "UBC", "UVI": "Victoria", "VIC": "Victoria", "TWU": "Trinity Western", "LET": "Lethbridge",
             "UBCO": "UBC Okanagan", "TRU": "TRU", "UNBC": "UNBC", "UNA": "UNA", "MRU": "MRU", "SFU": "SFU", "UFV": "UFV"}
    lines = lines_of(lay_pages)
    races, cur, mode = [], None, None
    bibteam = {}
    for ln in lines:
        s_ = ln.strip()
        m = re.match(r"^Canada West (Men|Women)'s (\d+K)$", s_)
        if m:
            cur = new_race(s_, dist=dist_from(m.group(2)))
            races.append(cur); mode = "overall"; continue
        m = re.match(r"^Division:\s+Canada West (Men|Women)'s (\d+K)$", s_)
        if m:
            cur = new_race(s_, dist=dist_from(m.group(2)))
            races.append(cur); mode = "overall"; continue
        m = re.match(r"^XC Division: Canada West (Men|Women)'s (\d+K)$", s_)
        if m:
            mode = "team"; continue
        if re.match(r"^Canada West (Men|Women)'s Team", s_):
            mode = "team"; continue
        if mode == "overall" and cur is not None:
            m = re.match(r"^(\d+)\s+(\d+)\s+(.+?)\s+(" + T + r")\s+(\d+)\s+([MF])\s+\S+$", s_)
            if m:
                cur["rows"].append(mk_row(int(m.group(1)), m.group(3), "", parse_time(m.group(4)), bib=m.group(2)))
        elif mode == "team":
            m = re.match(r"^(\d+)\s+(\d+)\s+(.+?)\s+(" + T + r")\s+\d+\s+\d+\s+[MF]\s+\S+\s+(\S+)$", s_)
            if m:
                bibteam[(cur["sex"] if cur else None, m.group(2))] = m.group(5)
    # team listing gives (sex-less) bib -> team; bibs are unique across the meet
    allb = {}
    for (sx, bib), t in bibteam.items():
        allb[bib] = t
    for r in races:
        miss = 0
        for x in r["rows"]:
            t = allb.get(x["bib"])
            if t:
                x["team"] = CODES.get(t, t)
            else:
                miss += 1
        if miss:
            r["notes"].append(f"{miss} runners had no team in the team listing")
        r["notes"].append("team codes expanded from Canada West abbreviations (CAL, ALB...)")
    return [r for r in races if r["rows"]]


# ====================================================================== entry
def route(fname, head, plain):
    low = fname.lower()
    if "udem xc classic" in low:
        return "skip:UdeM XC Classic 2017 holds only children's age-group races (5-and-under to 14+); no university race"
    if "fisuxc" in low:
        return "skip:FISU World University Championships: national teams (country names, no school affiliation); not a U SPORTS race"
    if "Hy-Tek" in head:
        return "hytek"
    if "LICENSED TO" in head:
        return "rbd"
    if "OFFICIAL MEET REPORT" in plain[0][:600] or "OFFICIAL MEET REPORT" in head:
        return "meetreport"
    if "Inland Empire" in head and "Place No." in "\n".join(plain[:1]):
        return "inland"
    if "Overall Finish List" in head:
        return "finishlist"
    if "Leone" in "\n".join(plain[:1]):
        return "leone"
    if "Loyola Lakefront" in head:
        return "loyola"
    if "Roy Griak" in head:
        return "griak"
    if "runhigh.com" in head:
        return "paulshort"
    if "Athlete Names" in "\n".join(plain[:1]):
        return "texas"
    if "Position" in head and "Dossard" in head and "Athl" in "\n".join(plain[:1]):
        return "rseq2018"
    if "résultats individuels" in "\n".join(plain[:1]) or "résultats individuels" in head:
        return "rseq"
    if "brock" in low:
        return "simple:brock"
    if "jim-howe" in low:
        return "simple:capital17"
    if "subway_aus" in low:
        return "simple:aus17+"
    if "rouge-et-or" in low:
        return "simple:rouge"
    if "bison_time_trial" in low:
        return "simple:bison"
    if "stewart-cup" in low:
        return "simple:stewart18"
    if "ubco_invite" in low:
        return "simple:ubco"
    if "sled-dog" in low or "sled_dog" in low:
        return "simple:sleddog"
    if "provincial-age-class" in low:
        return "simple:sask"
    if "canwest" in low:
        return "canwest"
    return None


def merge_all(races):
    """Merge every race sharing a title (non-consecutive too); dedupe on place; sort."""
    out, idx = [], {}
    for r in races:
        k = (r["title"], r["division"], r["sex"])
        if k in idx:
            p = out[idx[k]]
            seen = {x["place"] for x in p["rows"] if x["place"] is not None}
            p["rows"] += [x for x in r["rows"] if x["place"] is None or x["place"] not in seen]
        else:
            idx[k] = len(out)
            out.append(r)
    for r in out:
        r["rows"].sort(key=lambda x: (x["place"] is None, x["place"] or 0))
    return out


def merge_runs(races):
    """Merge consecutive races with the same title/section when the later one continues the place sequence
    (page headers repeat the event title on every page)."""
    out = []
    for r in races:
        if out:
            p = out[-1]
            same = (p["title"], p["division"], p["sex"]) == (r["title"], r["division"], r["sex"])
            pl = [x["place"] for x in p["rows"] if x["place"] is not None]
            nl = [x["place"] for x in r["rows"] if x["place"] is not None]
            if same and pl and nl and min(nl) > max(pl) - 1:
                seen = {x["place"] for x in p["rows"] if x["place"] is not None}
                p["rows"] += [x for x in r["rows"] if x["place"] is None or x["place"] not in seen]
                p["notes"] = list(dict.fromkeys(p["notes"] + r["notes"]))
                continue
        out.append(r)
    for r in out:
        r["rows"].sort(key=lambda x: (x["place"] is None, x["place"] or 0))
    return out


def parse_file(meet_id, fname, plain, lay):
    head = "\n".join(plain[:1])[:2500]
    skipped = []
    fam = route(fname, head, plain)
    if fam is None:
        return "unrouted", [], [f"no family for {fname}"]
    if fam.startswith("skip:"):
        return "skipped", [], [fam[5:]]
    if fam == "hytek":
        raw = parse_hytek(lay)
    elif fam == "rbd":
        raw = parse_rbd(lay)
    elif fam == "rseq":
        raw = parse_rseq(lay)
    elif fam == "rseq2018":
        raw = parse_rseq2018_full(plain)
    elif fam == "meetreport":
        raw = parse_meetreport(plain)
    elif fam == "inland":
        raw = parse_inland(lay)
    elif fam == "finishlist":
        raw = parse_finishlist(lay, plain)
    elif fam == "leone":
        raw = parse_leone(lay)
    elif fam == "loyola":
        raw = parse_loyola(lay)
    elif fam == "griak":
        raw = parse_griak(plain)
    elif fam == "paulshort":
        raw = parse_paulshort(plain)
    elif fam == "texas":
        raw = parse_texas(plain)
    elif fam == "canwest":
        raw = parse_canwest(lay)
    elif fam == "simple:aus17+":
        raw = parse_simple("aus17", plain, lay) + parse_simple("aus17m", plain, lay)
    elif fam.startswith("simple:"):
        raw = parse_simple(fam[7:], plain, lay)
    else:
        return fam, [], [f"unhandled {fam}"]
    raw = merge_runs(raw)
    kept = []
    for r in raw:
        t = r["title"] + " " + (r["division"] or "")
        if YOUTH_RE.search(t) or re.search(r"\bjunior\b", t, re.I) or re.search(r"\bmixed\b", r["title"], re.I) and not r["division"]:
            skipped.append(f"{r['title']} [{r['division']}] ({len(r['rows'])} rows): youth/junior/masters/collegial/mixed")
            continue
        if r["sex"] is None:
            skipped.append(f"{r['title']} ({len(r['rows'])} rows): sex undetermined")
            continue
        if len(r["rows"]) < 3:
            skipped.append(f"{r['title']} [{r['division']}] ({len(r['rows'])} rows): fewer than 3 rows")
            continue
        kept.append(r)
    return fam, kept, skipped
