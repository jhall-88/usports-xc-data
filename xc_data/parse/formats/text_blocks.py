"""Text parsers for the 2010-2013 Trackie inline pages and a few PDFs that share their layouts.

All return lists of NR race dicts (see rows.py). Text comes in as one string (lines separated by \\n).
"""
from __future__ import annotations

import re

from xc_data.parse.formats import rows as B
from xc_data.parse.formats.rows import nr, row, ptime

NB = "\xa0"


def clean(text):
    return text.replace(NB, " ").replace("\u00ad", "-")


def lines_of(text):
    return [l.rstrip() for l in clean(text).splitlines()]


def sex_of(s):
    s = s.lower().replace("_", " ")
    if re.search(r"\b(women|womens|female|femmes?|feminin|girls)\b|women'?s", s):
        return "F"
    if re.search(r"\b(men|mens|male|hommes?|masculin|boys)\b|men'?s", s):
        return "M"
    return None


# ------------------------------------------------------------------ Race Management Systems (Speed River) text
RMS_ROW = re.compile(
    r"^\s*(?P<pl>\d+|DNF|DNS|DQ|DSQ)\s+(?P<name>\S.*?)\s{2,}(?:(?P<team>\S.*?)\s{2,})?(?P<bib>\d{1,4})\s+(?:(?P<age>\d{1,2})\s+)?"
    r"(?P<g>[MF])\s+(?:(?P<agp>\d+)\s+)?(?P<ag>\d+-\d+)?\s*(?P<t1>\d{1,2}:\d{2}(?:\.\d)?)?\s*(?P<t2>\d{1,2}:\d{2}(?:\.\d)?)?\s*$")
RMS_ROW2 = re.compile(
    r"^\s*(?P<pl>\d+|DNF|DNS|DQ|DSQ)\s+(?P<name>\S.*?)\s{2,}(?P<bib>\d{1,4})\s+(?:(?P<age>\d{1,2})\s+)?"
    r"(?P<g>[MF])\s+(?:(?P<agp>\d+)\s+)?(?P<ag>\d+-\d+)?\s*(?P<t1>\d{1,2}:\d{2}(?:\.\d)?)?\s*(?P<t2>\d{1,2}:\d{2}(?:\.\d)?)?\s*$")


FIXED_ROW = re.compile(r"^\s*(?P<pl>\d+)\s+\d+\s+(?P<bib>\d+)\s+\S.*?\s+(?P<t>\d{1,2}:\d{2}\.\d)\s+\d:\d{2}/K\s*$")


def rms_text(text, default_sexes=None):
    """'Place Name  Team  Bib Age Gend AgeGroup Time' blocks (OUA 2010, Vic Matthews 2011). A block starts at a
    heading ('women', 'men', 'Overall Finish List - Women') or when the place column restarts at 1; it is closed by
    'Team Results'. Block sex comes from the heading, else from the Gend column of its first rows."""
    blocks, cur, active, last_pl, offs = [], None, True, 0, None
    for l in lines_of(text):
        s_ = l.strip()
        hs = re.match(r"^(women|men)$", s_, re.I) or re.match(r"^Overall Finish List\s*-\s*(Women|Men)", s_, re.I)
        if hs:
            sx = "F" if re.search(r"women", s_, re.I) else "M"
            cur = dict(sex=sx, rows=[], gend=[], head=True)
            blocks.append(cur)
            active, last_pl = True, 0
            continue
        if re.search(r"Team Results|Team Scor", s_, re.I) and not RMS_ROW.match(l):
            active = False
            continue
        mh = re.search(r"Bib No\s+Name\s+Team", l)
        if mh:
            offs = (l.index("Name"), l.index("Team"))
            continue
        mf = FIXED_ROW.match(l) if offs else None
        if mf and active and cur is not None:
            if len(offs) == 2:           # calibrate the header offsets against the first row (they can be off by a char)
                mm = re.search(r"\d\s+\d+\s+\d+\s+(\S.*?\S)\s{2,}(\S)", l)
                ns = mm.start(1) if mm else offs[0]
                ts = mm.start(2) if mm else offs[1]
                offs = (ns, ts, True)
            nm, tm = l[offs[0]:offs[1]].strip(), l[offs[1]:mf.start("t")].strip()
            cur["rows"].append(row(int(mf.group("pl")), nm, tm, ptime(mf.group("t")), "FIN", mf.group("bib")))
            cur["gend"].append(cur["sex"] or "M")
            continue
        m = RMS_ROW.match(l) or RMS_ROW2.match(l)
        if not m or not active:
            continue
        d = m.groupdict()
        t = ptime(d["t2"] or d["t1"]) if (d["t1"] or d["t2"]) else None
        if d["pl"].isdigit():
            if t is None:
                continue
            pl, st = int(d["pl"]), "FIN"
            if cur is None or (pl == 1 and last_pl > 1 and not cur.get("head")):
                cur = dict(sex=None, rows=[], gend=[], head=False)
                blocks.append(cur)
            last_pl = pl
        else:
            pl, st, t = None, ("DQ" if d["pl"] in ("DQ", "DSQ") else d["pl"]), None
            if cur is None:
                cur = dict(sex=None, rows=[], gend=[], head=False)
                blocks.append(cur)
        cur["rows"].append(row(pl, d["name"], d.get("team") or "", t, st, d["bib"], ""))
        cur["gend"].append(d["g"])
    out = []
    for b in blocks:
        if not b["rows"]:
            continue
        sx = b["sex"] or (max(set(b["gend"][:20]), key=b["gend"][:20].count))
        mism = sum(1 for g in b["gend"] if g != sx)
        notes = [f"{mism} rows carry the other sex in the Gend column; sex taken from the block heading/majority"] if mism else []
        out.append(nr(f"RMS list ({sx})", sx, None, b["rows"], notes, family="rms_text"))
    return out


# ------------------------------------------------------------------ Atlantic Chip Timing (AUS)
CHIP = re.compile(r"^(?P<pl>\d+|DNF|DNS|DQ)\s+(?P<bib>\d+)\s+(?P<team>\S.*?)\s{2,}(?P<name>\S.*?)\s{2,}(?:(?P<team2>\S.*?)\s{2,})?"
                  r"(?P<t>\d{1,2}:\d{2}(?::\d{2})?(?:\.\d+)?)(?P<rest>\s.*)?$")
CHIP_NOTEAM = re.compile(r"^(?P<pl>\d+|DNF|DNS|DQ)\s+(?P<bib>\d+)\s+(?P<name>\S.*?)\s{2,}(?P<t>\d{1,2}:\d{2}(?::\d{2})?(?:\.\d+)?)\s*$")


def chip_text(text, default_sexes=None, kind="AUS Atlantic Chip"):
    """'Place No. Team First Name Last Name [Team] Finish' with ===== rules. Races start at a heading line containing
    men/women (or Male/Female) before the 'Place No.' header; sex falls back to default_sex."""
    races, cur, pend = [], None, None
    for l in lines_of(text):
        s = l.strip()
        if re.match(r"^Place\s+No\.", s):
            sx_ = sex_of(pend or "") or (default_sexes[len(races)] if default_sexes and len(races) < len(default_sexes) else None)
            cur = nr(pend or "", sx_, B_dist(pend or ""), [], family="chip_text")
            if not sex_of(pend or "") and sx_:
                cur["notes"].append("no sex heading in source; sex taken from block order (women's race first)")
            races.append(cur)
            continue
        if re.search(r"Team Scoring|=====Cross Country|^Place\s+Pts", s):
            cur = None
            continue
        if not s or s.startswith("====="):
            continue
        m = CHIP.match(s)
        if cur is not None and not (m and ptime(m.group("t")) is not None):
            m2 = CHIP_NOTEAM.match(s)
            if m2:
                d = m2.groupdict()
                cur["rows"].append(row(int(d["pl"]), d["name"], "", ptime(d["t"]), "FIN", d["bib"]))
                cur["notes"].append("some rows have no team in the Team column") if "some rows have no team in the Team column" not in cur["notes"] else None
                continue
        if m and cur is not None and ptime(m.group("t")) is not None:
            d = m.groupdict()
            # the first token pair after team is the first/last name; team column may be one word
            cur["rows"].append(row(int(d["pl"]) if d["pl"].isdigit() else None, d["name"], d["team"], ptime(d["t"]),
                                   "FIN" if d["pl"].isdigit() else d["pl"], d["bib"]))
            continue
        if re.search(r"Cross Country (Meet|Championships?)|\(.*(Female|Male|Women|Men).*\)", s, re.I) and len(s) < 110:
            pend = s
        elif cur is None or not cur["rows"]:
            if re.search(r"women|men|female|male|km", s, re.I) and len(s) < 90:
                pend = s
        elif re.match(r"^(\d+|DNF|DNS)\s+\d+", s):
            pass
    return [r for r in races if r["rows"]]


def B_dist(s):
    return B.PB.dist_from(s or "")


# ------------------------------------------------------------------ OUA 2011 (Race-management fixed width, "Place Time Pace # Name University Yr")
OUA11 = re.compile(r"^\s*(?P<pl>\d+)\s+(?P<t>\d{1,2}:\d{2}(?:\.\d)?)\s+(?P<pace>\d:\d{2})\s+(?P<bib>\d+)\s+(?P<name>\S.*?)\s{2,}(?P<team>\S.*?)\s{2,}(?P<yr>\S+)\s*$")


def oua2011(text):
    races, cur = [], None
    for l in lines_of(text):
        s = l.strip()
        if re.search(r"\d+\s*km\s+Course", s, re.I) or re.search(r"Course\s+(Hommes|Femmes)", s):
            cur = nr(s, sex_of(s) or ("F" if re.search(r"Femme", s) else "M" if re.search(r"Homme", s) else None),
                     B_dist(s), [], family="oua2011")
            races.append(cur)
            continue
        m = OUA11.match(l)
        if m and cur is not None:
            d = m.groupdict()
            cur["rows"].append(row(int(d["pl"]), d["name"], d["team"], ptime(d["t"]), "FIN", d["bib"], d["yr"]))
    return [r for r in races if r["rows"]]


# ------------------------------------------------------------------ tab / space separated 'Place Name School Time Pace' (Don Mills 2012)
def place_name_school(text, sexes=("M", "F")):
    """Lists headed 'Place<TAB>Name<TAB>School<TAB>Time<TAB>Pace'; successive lists take the sexes in order."""
    races, cur = [], None
    for l in lines_of(text):
        p = [x.strip() for x in re.split(r"\t+", l)]
        if len(p) >= 4 and p[0] == "Place" and p[1] == "Name":
            cur = nr("Place Name School Time Pace", sexes[len(races)] if len(races) < len(sexes) else None, None, [], family="tab_table")
            races.append(cur)
            continue
        if len(p) >= 2 and p[0] == "Place":
            cur = None
            continue
        if cur is not None and len(p) >= 4 and p[0].isdigit() and ptime(p[3]) is not None:
            cur["rows"].append(row(int(p[0]), re.sub(r"\s+", " ", p[1]), p[2], ptime(p[3]), "FIN"))
    return [r for r in races if r["rows"]]


# ------------------------------------------------------------------ stacked (one field per line)
def _typ(s):
    s = s.strip()
    if re.fullmatch(r"\d{1,4}", s):
        return "I"
    if re.fullmatch(r"\d{1,2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:/[KkMm])?\*?", s):
        return "T"
    if re.fullmatch(r"[MF]", s):
        return "G"
    if re.match(r"^\d+\s+\S", s):
        return "N"
    return "S"


def stacked(text, pattern, build, hdr_re=None, stop_re=None, family="stacked"):
    ls = [l.strip() for l in clean(text).splitlines() if l.strip()]
    ty = "".join(_typ(l) for l in ls)
    pat = re.compile(pattern)
    races, cur, stopped = [], None, False
    i = 0
    while i < len(ls):
        if hdr_re and hdr_re.search(ls[i]) and ty[i] in "SN" and not pat.match(ty, i):
            cur = nr(ls[i], sex_of(ls[i]), B_dist(ls[i]), [], family=family)
            races.append(cur)
            stopped = False
            i += 1
            continue
        if stop_re and stop_re.search(ls[i]) and ty[i] == "S":
            stopped = True
            i += 1
            continue
        m = None if stopped else pat.match(ty, i)
        if m:
            r = build(ls[i:m.end()])
            if r is not None:
                if cur is None:
                    cur = nr("", None, None, [], family=family)
                    races.append(cur)
                cur["rows"].append(r)
            i = m.end()
        else:
            i += 1
    return [r for r in races if r["rows"]]


def vicm_rms_stacked(text):
    """Vic Matthews 2012: Place, Name, [Team], Bib, [Age], Gender, 'n  0-99', Time (one field per line)."""
    def build(g):
        place = int(g[0])
        name = g[1]
        gi = next(k for k, x in enumerate(g) if x in ("M", "F"))
        mid = g[2:gi]
        ints = [x for x in mid if re.fullmatch(r"\d{1,4}", x)]
        team = " ".join(x for x in mid if not re.fullmatch(r"\d{1,4}", x))
        bib = ints[0] if ints else ""
        r = row(place, name, team, ptime(g[-1]), "FIN", bib)
        r["_sex"] = g[gi]
        return r
    races = stacked(text, r"IS(?:S)?(?:I)?I?GNT|IS(?:S)?(?:I)?I?GNT", build, hdr_re=re.compile(r"^(women|men)$", re.I),
                    stop_re=re.compile(r"Team (Results|Scor)", re.I), family="vicm_stacked")
    return _split_sex(races)


def vicm_stacked2(text):
    """Vic Matthews 2013: Place, Name, [Team], Bib, Time; headings 'WOMEN'/'MEN'."""
    def build(g):
        place = int(g[0])
        name = g[1]
        team = g[2] if len(g) == 5 else ""
        return row(place, name, team, ptime(g[-1]), "FIN", g[-2])
    return stacked(text, r"IS[SN]?IT", build, hdr_re=re.compile(r"^(women|men)$", re.I),
                   stop_re=re.compile(r"Team (Results|Scor)", re.I), family="vicm_stacked2")


def _split_sex(races):
    out = []
    for r in races:
        by = {}
        for x in r["rows"]:
            by.setdefault(x.pop("_sex", r["sex"]), []).append(x)
        for sx, rs in by.items():
            out.append(nr(r["title"], sx, r["dist"], rs, family=r["family"]))
    return out


def rouge2013(text):
    """Épreuve / Prénom / Nom / Âge / Sexe / Ville / Résultat / Km/Min / Overall, one field per line (the Épreuve
    cell holds two lines: '7,5 km' + 'universitaire')."""
    ls = [l.strip() for l in clean(text).splitlines() if l.strip()]
    rows = {"M": [], "F": []}
    kinds = {}
    i = 0
    while i < len(ls) - 11:
        if re.fullmatch(r"[\d,\.]+ ?km", ls[i]) and ls[i + 1].lower().startswith(("univ", "coll", "cadet", "juni", "senior", "ouvert", "civil", "mast", "puce", "juv", "ben", "min")):
            ep = ls[i + 1].lower()
            first, last, age, sx, city, res, pace, ov = ls[i + 2:i + 10]
            if sx in "MF" and ptime(res.strip()) is not None and ov.isdigit():
                kinds.setdefault((sx, ep, ls[i]), []).append(row(int(ov), f"{first} {last}", city, ptime(res.strip()), "FIN", "", age,
                                                               first=first.title(), last=last.title()))
                i += 10
                continue
        i += 1
    out = []
    for (sx, ep, dist), rs in kinds.items():
        out.append(nr(f"{dist} {ep}", sx, float(dist.split()[0].replace(",", ".").replace("km", "")), rs, family="rouge2013", division=ep))
    return out


def bowles(text):
    """Individual lists: Place, Name 'Last, First', Team, Time, Score (score optional)."""
    ls = [l.strip() for l in clean(text).splitlines() if l.strip()]
    races, cur = [], None
    i = 0
    while i < len(ls):
        s = ls[i]
        if re.match(r"^(Men|Women)'s \d+ Meters", s):
            cur = nr(s, sex_of(s), int(re.search(r"(\d+) Meters", s).group(1)) / 1000, [], family="bowles")
            if "(" in s:
                cur["division"] = re.search(r"\((.*?)\)", s).group(1)
            races.append(cur)
            cur["mode"] = "team"
            i += 1
            continue
        if cur is not None and s == "Place" and ls[i + 1:i + 5] == ["Name", "Team", "Time", "Score"]:
            cur["mode"] = "ind"
            cur["exp"] = 1
            i += 5
            continue
        if cur is not None and cur.get("mode") == "ind":
            if s.isdigit() and int(s) == cur["exp"] and i + 3 < len(ls) and ptime(ls[i + 3]) is not None:
                name, team, t = ls[i + 1], ls[i + 2], ptime(ls[i + 3])
                cur["rows"].append(row(int(s), name, team, t, "FIN"))
                cur["exp"] += 1
                i += 4
                if i < len(ls) and ls[i].isdigit() and int(ls[i]) <= int(s) and not (int(ls[i]) == cur["exp"]):
                    i += 1       # team-score column
                continue
        i += 1
    for r in races:
        r.pop("mode", None)
        r.pop("exp", None)
    return [r for r in races if r["rows"]]


def bronco(text):
    """Bronco 2013: Place, Name, G, Yr, Team, Time, Pace stacked; blank cells are omitted so Yr / Team may be missing."""
    ls = [l.strip() for l in clean(text).splitlines() if l.strip()]
    races, cur = [], None
    i = 0
    while i < len(ls):
        s = ls[i]
        if re.match(r"^Individual (Men|Women)'s Results", s, re.I):
            cur = nr(s, sex_of(s), None, [], family="bronco")
            races.append(cur)
            i += 1
            continue
        if re.match(r"^Team (Men|Women)", s, re.I) or re.match(r"^(Men|Women)'s Team", s, re.I):
            cur = None
        if cur is not None and s.isdigit() and i + 4 < len(ls) and ls[i + 2] in ("M", "F"):
            j = i + 3
            tms = []
            body = []
            while j < len(ls) and not (ptime(ls[j]) is not None):
                body.append(ls[j])
                j += 1
                if len(body) > 4:
                    break
            if j < len(ls) and ptime(ls[j]) is not None and len(body) <= 4:
                yr = ""
                if body and re.fullmatch(r"(FR|SO|JR|SR|GR|5Y|[1-5])", body[0].strip(), re.I):
                    yr = body.pop(0)
                team = " ".join(body)
                r_ = row(int(s), ls[i + 1], team, ptime(ls[j]), "FIN", "", yr)
                r_["_sex"] = ls[i + 2]
                prev = max([x["place"] for x in cur["rows"] if x["_sex"] == r_["_sex"]] or [0])
                if int(s) >= prev:          # a later, shorter table (place restarts) is not part of the overall list
                    cur["rows"].append(r_)
                i = j + 2          # time, pace
                continue
        i += 1
    return _split_sex([r for r in races if r["rows"]])


def windsor_intrasquad(text):
    """Name  time lines under 'Women 4.25km' / 'Men 7.5km'; no places printed (derived from time order)."""
    races, cur = [], None
    for l in lines_of(text):
        s = l.strip()
        m = re.match(r"^(Women|Men)\s+([\d.]+)\s*km", s, re.I)
        if m:
            cur = nr(s, "F" if m.group(1).lower() == "women" else "M", float(m.group(2)), [], family="windsor_intra")
            races.append(cur)
            continue
        if re.match(r"^Team Results", s):
            cur = None
        if cur is not None:
            m = re.match(r"^(\S.*?)\s{2,}.*?(\d{1,2}:\d{2}(?:\.\d+)?)\s*$", s)
            if m:
                cur["rows"].append(row(None, m.group(1), "Windsor Lancers", ptime(m.group(2))))
    for r in races:
        r["rows"].sort(key=lambda x: x["time_s"])
        for i, x in enumerate(r["rows"], 1):
            x["place"] = i
        r["notes"].append("no places or team column printed in source (single-team Windsor intrasquad); places derived from time order, team set to Windsor Lancers")
    return [r for r in races if r["rows"]]


# ------------------------------------------------------------------ Running by Design text without 'OVERALL SCORE' markers
GRADE_TOK = re.compile(r"^(E\d|R|FR|SO|JR|SR|GR|[1-5]Y?|5Y)$")
RBD = re.compile(r"^(?P<pl>\d+)\s+(?:(?P<tp>\d+)\s+)?(?P<bib>\d+)\s+(?P<rest>\S.*?)\s+(?:(?P<tpos>\d+)\s+)?(?P<t>\d{1,2}:\d{2}(?:\.\d+)?)\s*$")


def rbd_text(text):
    races, cur = [], None
    for l in lines_of(text):
        s = l.strip()
        m = re.match(r"^Event\s*#?\s*(\d+)\s+(.*)$", s)
        if m:
            lab = m.group(2)
            cur = nr(lab, sex_of(lab), B_dist(lab) or B_dist(lab.replace("K", "k")), [], family="rbd_text")
            races.append(cur)
            continue
        if cur is None:
            continue
        m = RBD.match(s)
        if not m:
            continue
        d = m.groupdict()
        toks = d["rest"].split()
        j = 0
        while j < len(toks):
            tk = toks[j]
            if j >= 1 and (GRADE_TOK.match(tk) or (tk.isupper() and len(tk) >= 2 and re.fullmatch(r"[A-Z&.'\-]+", tk))):
                break
            j += 1
        name = " ".join(toks[:j])
        rest = toks[j:]
        yr = ""
        if rest and GRADE_TOK.match(rest[0]):
            yr = rest[0]
            rest = rest[1:]
        cur["rows"].append(row(int(d["pl"]), name, " ".join(rest), ptime(d["t"]), "FIN", d["bib"], yr))
    return [r for r in races if r["rows"]]


def unbopen2010(text):
    """'Bib Place [TeamPl] [ConfPl] Time Last First School ... [0 0] M/F' (Atlantic Chip Timing, hh:mm:ss times); overall place is the 2nd column."""
    races, cur = [], None
    for l in lines_of(text):
        s = l.strip()
        mh = re.match(r"^(MEN|WOMEN)\s+(\d+)\s*km", s, re.I)
        if mh:
            cur = nr(s, "M" if mh.group(1).upper() == "MEN" else "F", float(mh.group(2)), [], family="unbopen2010")
            races.append(cur)
            continue
        m = re.match(r"^(?P<bib>\d+)\s+(?P<pl>\d+)\s+(?P<mid>(?:\d+\s+){0,2})(?P<t>\d{1,2}:\d{2}:\d{2})\s+(?P<rest>\S.*?)\s+(?P<g>[MF])$", s)
        if m and cur is not None:
            d = m.groupdict()
            toks = d["rest"].split()
            while toks and toks[-1] == "0":
                toks.pop()
            last, first = toks[0], toks[1]
            team = " ".join(toks[2:])
            parts = team.split()
            if len(parts) >= 2 and parts[0] == parts[1]:
                team = parts[0]
            cur["rows"].append(row(int(d["pl"]), f"{first} {last}", team, ptime(d["t"]), "FIN", d["bib"], first=first, last=last))
    return [r for r in races if r["rows"]]


def cis2011(text):
    """Laval 2011 Nationals page: tab-separated 'place bib name H/F (blank) team team-place overall time'."""
    races, cur = [], None
    for l in lines_of(text):
        s = l.strip()
        mh = re.match(r"^(MEN|WOMEN)'?S RESULTS", s, re.I)
        if mh:
            cur = nr(s, "M" if mh.group(1).upper() == "MEN" else "F", None, [], family="cis2011_tab")
            races.append(cur)
            continue
        p = [x.strip() for x in l.split("\t")]
        if cur is not None and len(p) >= 8 and p[0].isdigit() and ptime(p[-1]) is not None:
            cur["rows"].append(row(int(p[0]), p[2], p[5], ptime(p[-1]), "FIN", p[1]))
    return [r for r in races if r["rows"]]


def swap_comma_names(races):
    """Source prints 'First, Last' (Hy-Tek export with the name columns flipped): re-split name_raw accordingly."""
    for r in races:
        for x in r["rows"]:
            if "," in x["name"]:
                a, b = [t.strip() for t in x["name"].split(",", 1)]
                x["first"], x["last"] = a, b
                x["name"] = f"{a} {b}"
        r["notes"].append("source prints 'First, Last' in the name column (Hy-Tek export flipped); first/last assigned accordingly")
    return races
