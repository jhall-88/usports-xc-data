"""Family parsers for 2024-2026 result files that the pdfB parsers (imported) don't cover.

Every family returns a list of race dicts like pdfB's:
  {title, sex (M|F|None), dist_km, division, rows: [{place, name, first, last, team, time_s, status, bib, yr}], notes}
Column-based PDF families use pdfplumber words grouped into lines, with columns taken from the
header line's word x positions (robust to the name/team boundary, which plain text loses).
"""
from __future__ import annotations

import re
import unicodedata

import pdfplumber
from bs4 import BeautifulSoup

TIME_RX = re.compile(r"^(?:(?:\d{1,2}:)?\d{1,2}:\d{2}(?:[.,]\d{1,3})?|\d{1,2}\.\d{2}\.\d{1,3})$")
STATUS = {"DNF": "DNF", "DNS": "DNS", "DQ": "DQ", "DSQ": "DQ", "NT": "DNF", "ABD": "DNF", "ABS": "DNS", "AB": "DNF"}


def ptime(s):
    if s is None:
        return None
    s = s.strip().lstrip("X").rstrip("*").replace("‐", "-")
    s = re.sub(r",(\d{1,3})$", r".\1", s)                       # '0:18:31,20'
    m = re.fullmatch(r"(\d{1,2})\.(\d{2})\.(\d{1,3})", s)           # '26.17.09' = 26:17.09
    if m:
        s = f"{m.group(1)}:{m.group(2)}.{m.group(3)}"
    m = re.fullmatch(r"(?:(\d{1,2}):)?(\d{1,2}):(\d{2})(?:\.(\d{1,3}))?", s)
    if not m:
        return None
    h, mi, se = int(m.group(1) or 0), int(m.group(2)), int(m.group(3))
    if se >= 60 or mi >= 60 and m.group(1):
        return None
    fr = float("0." + m.group(4)) if m.group(4) else 0.0
    t = h * 3600 + mi * 60 + se + fr
    return round(t, 3)


def split_name(raw: str):
    s = re.sub(r"\s+", " ", raw or "").strip()
    s = re.sub(r"\s*\((R|r)\)\s*", " ", s).strip()
    if "," in s:
        last, _, first = s.partition(",")
        return first.strip(), last.strip()
    toks = s.split(" ")
    if len(toks) == 1:
        return "", s
    caps = [t for t in toks if len(re.sub(r"[^A-Za-zÀ-ÿ]", "", t)) > 1 and t == t.upper() and re.search(r"[A-Z]", t)]
    if caps and len(caps) < len(toks):
        # 'Philippe MORNEAU-CARTIER' / 'Madelyn EYBERGEN': upper-case tokens are the surname
        i = next(i for i, t in enumerate(toks) if t in caps)
        if all(t in caps for t in toks[i:]):
            return " ".join(toks[:i]), " ".join(toks[i:]).title()
    return toks[0], " ".join(toks[1:])


def row(place, name, team, t, status="FIN", bib="", yr="", first=None, last=None):
    if first is None:
        first, last = split_name(name)
    if last and last == last.upper() and re.search(r"[A-Z]{2}", last):
        last = last.title()
    if first and first == first.upper() and re.search(r"[A-Z]{2}", first):
        first = first.title()
    return dict(place=place, name=re.sub(r"\s+", " ", name).strip(), first=first, last=last,
                team=re.sub(r"\s+", " ", team or "").strip(), time_s=t, status=status, bib=str(bib or ""), yr=yr or "")


def race(title, sex, dist, rows, division="", notes=None):
    return dict(title=title, sex=sex, dist_km=dist, division=division, rows=rows, notes=list(notes or []))


# ------------------------------------------------------------------ word lines
def word_lines(path, ytol=2.5):
    """[(page_no, [words sorted by x])] for every visual line of the PDF."""
    out = []
    with pdfplumber.open(path) as pdf:
        for pno, p in enumerate(pdf.pages):
            ws = p.extract_words(keep_blank_chars=False, use_text_flow=False, x_tolerance=1.5)
            ws.sort(key=lambda w: (round(w["top"]), w["x0"]))
            lines = []
            for w in ws:
                if lines and abs(lines[-1][0] - w["top"]) <= ytol:
                    lines[-1][1].append(w)
                else:
                    lines.append([w["top"], [w]])
            for top, l in lines:
                l.sort(key=lambda w: w["x0"])
                out.append((pno, l))
    return out


def text_of(ws):
    return " ".join(w["text"] for w in ws)


def columns(header_ws, merge=()):
    """[(name, x0)] from header words; `merge` lists multi-word header names to join ('School Name')."""
    cols = []
    i = 0
    while i < len(header_ws):
        w = header_ws[i]
        done = False
        for m in merge:
            parts = m.split()
            if [x["text"] for x in header_ws[i:i + len(parts)]] == parts:
                cols.append((m, w["x0"]))
                i += len(parts)
                done = True
                break
        if not done:
            cols.append((w["text"], w["x0"]))
            i += 1
    seen, out = {}, []
    for n, x in cols:                       # repeated header names ('Time Time Time') -> Time, Time_2, ...
        seen[n] = seen.get(n, 0) + 1
        out.append((n if seen[n] == 1 else f"{n}_{seen[n]}", x))
    return out


def assign(ws, cols, tol=8.0):
    """{col_name: text} assigning each word to the right-most column whose header x0 <= word x0 + tol."""
    out = {}
    for w in ws:
        best = None
        for n, x in cols:
            if x <= w["x0"] + tol:
                best = n
        best = best or cols[0][0]
        out.setdefault(best, []).append(w["text"])
    return {k: " ".join(v) for k, v in out.items()}


# ------------------------------------------------------------------ families
def fam_columns(path, header_rx, name_col, team_col, merge=(), sex_rules=None, dist=None, place_rx=r"^\(?(\d+)[./)]?",
                time_col=None, bib_col=None, yr_col=None, title_rx=None, extra_team_cols=(), reset_rx=None, notime_status=None, fallback_team_col=None):
    """Generic column family. Lines after a header line whose first word is a place number become rows.
    sex_rules: list of (regex, sex) tested on non-row lines to set the current section."""
    lines = word_lines(path)
    races, cur, cols, sex, title = [], None, None, None, ""
    for pno, ws in lines:
        txt = text_of(ws)
        if re.search(header_rx, txt):
            cols = columns(ws, merge)
            continue
        if reset_rx and re.search(reset_rx, txt):
            cols = None
            cur = None
            continue
        m = re.match(place_rx, ws[0]["text"])
        has_t = any(TIME_RX.match(w["text"]) or w["text"] in STATUS for w in ws)
        if cols and m and len(ws) >= 3 and (has_t or notime_status):
            a = assign(ws, cols)
            name = a.get(name_col, "")
            team = a.get(team_col, "")
            if not team and fallback_team_col and a.get(fallback_team_col):
                # no university affiliation: keep the club, marked so it can never map to a university code
                team = "CIVIL: " + re.sub(r"\s*(?:\d{1,2}:)?\d{1,2}:\d{2}(?:[.,]\d+)?$", "", a[fallback_team_col]).strip()
            for c in extra_team_cols:
                if a.get(c):
                    team = (team + " " + a[c]).strip()
            tval = None
            st = "FIN"
            if time_col and a.get(time_col):
                tt = [x for x in a[time_col].split() if TIME_RX.match(x) or x in STATUS]
                if tt:
                    if tt[0] in STATUS:
                        st = STATUS[tt[0]]
                    else:
                        tval = ptime(tt[0])
            if tval is None and any(w["text"] in STATUS for w in ws):
                st = next(STATUS[w["text"]] for w in ws if w["text"] in STATUS)
            if tval is None and st == "FIN" and not time_col:
                tt = [w["text"] for w in ws if TIME_RX.match(w["text"])]
                tval = ptime(tt[0]) if tt else None
                if tval is None and any(w["text"] in STATUS for w in ws):
                    st = next(STATUS[w["text"]] for w in ws if w["text"] in STATUS)
            if tval is None and st == "FIN" and notime_status and not has_t:
                st = notime_status
            if st != "FIN":
                place = None
            else:
                place = int(m.group(1))
            bib = re.sub(r"\D", "", a.get(bib_col, "")) if bib_col else ""
            yr = a.get(yr_col, "") if yr_col else ""
            if cur is None:
                cur = race(title or "race", sex, dist, [])
                races.append(cur)
            cur["rows"].append(row(place, name, team, tval, st, bib, yr))
            continue
        # section lines
        if sex_rules:
            for rx, sx in sex_rules:
                if re.search(rx, txt):
                    if sx != sex or (title_rx and re.search(title_rx, txt)):
                        sex = sx
                        title = txt
                        cur = None
                    break
    return races


def undouble(s):
    """'RRaaccee ##22' -> 'Race #2' (bold text extracted 2-5 times per glyph)."""
    toks = [t for t in s.split(" ") if t]
    if not toks:
        return s
    for k in (5, 4, 3, 2):
        if all(len(t) % k == 0 and all(len(set(t[i:i + k])) == 1 for i in range(0, len(t), k)) for t in toks):
            if all(len(t) == k for t in toks) and k > 2:
                continue
            return " ".join(t[::k] for t in toks)
    return s


def fam_sms_report(path):
    """SportMadeSimple 'OFFICIAL MEET REPORT' (OUA 2024, Marauder, 2026 Nationals).
    'Race #n' / 'Final Results' / <race title> on every page; rows: PL Name [YR] BIB Team [score|(score)|-] TIME GAP ..."""
    with pdfplumber.open(path) as pdf:
        text = "\n".join((p.extract_text() or "") for p in pdf.pages)
    races, cur, mode, expect_title = {}, None, "team", 0
    order = []
    for ln in text.splitlines():
        ln = undouble(ln.strip())
        if re.match(r"^Race #\d+", ln):
            expect_title = 2
            continue
        if expect_title:
            if re.match(r"^Final Results", ln) or re.sub(r"\s", "", ln).upper() == "FINALRESULTS":
                continue
            expect_title = 0
            title = ln
            sx = "F" if re.search(r"\bWOMEN\b|\bwomen\b|\bWomen\b|\bGirls?\b", title, re.I) else (
                "M" if re.search(r"\bMEN\b|\bMen\b|\bBoys?\b", title, re.I) else None)
            md = re.search(r"(\d+(?:\.\d+)?)\s*(?:k\b|K\b|Kilomet)", title)
            if title not in races:
                races[title] = race(title, sx, float(md.group(1)) if md else None, [],
                                    division=(re.search(r"\(([^)]*)\)", title) or [None, ""])[1])
                order.append(title)
            cur = races[title]
            mode = "team"
            continue
        if cur is None:
            continue
        if ln.upper().startswith("INDIVIDUAL RESULTS"):
            mode = "ind"
            continue
        if ln.upper().startswith("TEAM SCORING"):
            mode = "team"
            continue
        if mode != "ind":
            continue
        m = re.match(r"^(\d+)\s+(.+?)\s+(?:(R|GR|E\d|FR|SO|JR|SR|RS|\d)\s+)?(\d{1,4})\s+(.+?)\s+(?:(\(\d+\)|\d+|-+)\s+)?"
                     r"((?:\d{1,2}:)?\d{1,2}:\d{2}\.\d)\s", ln + " ")
        if m:
            cur["rows"].append(row(int(m.group(1)), m.group(2), m.group(5), ptime(m.group(7)), "FIN", m.group(4), m.group(3) or ""))
            continue
        m2 = re.match(r"^(DNF|DNS|DQ)\s+(.+?)\s+(?:(R|GR|E\d|FR|SO|JR|SR|RS|\d)\s+)?(\d{1,4})\s+(.+)$", ln)
        if m2:
            cur["rows"].append(row(None, m2.group(2), m2.group(5), None, m2.group(1), m2.group(4), m2.group(3) or ""))
    return [races[t] for t in order]


def fam_startline(path, sex, dist):
    """Startline Timing (2024 Nationals): Place Time Race# First LAST TEAM Class (fixed columns)."""
    rs = fam_columns(path, r"^Place Time Race# Name Team Class", "Name", "Team", dist=dist,
                     time_col="Time", bib_col="Race#", yr_col="Class") or []
    for r in rs:
        r["sex"] = sex
    return rs


def fam_hytek_html(path, dist_default=None):
    """Hy-Tek HTML/pre text (oceanathletics CanWest 2025): reuse the pdfB hytek parser on the <pre> text."""
    soup = BeautifulSoup(open(path, "rb").read(), "lxml")
    pres = soup.find_all("pre")
    text = "\n".join(p.get_text() for p in pres) if pres else soup.get_text("\n")
    return text


def fam_racepro_pdf(path):
    """RacePro (2024 CW): 'OA/Pl Name Bib# Time ... Team Yr', name 'LAST, First', 'nn/NN' overall place."""
    races, cur, sex, dist = [], None, None, None
    with pdfplumber.open(path) as pdf:
        text = "\n".join((p.extract_text() or "") for p in pdf.pages)
    for ln in text.splitlines():
        ln = ln.strip()
        mh = re.match(r"^(\d+(?:\.\d+)?)K\s*-\s*(Men|Women)", ln, re.I)
        if mh:
            sex = "M" if mh.group(2).lower() == "men" else "F"
            dist = float(mh.group(1))
            ex = [r for r in races if r["sex"] == sex]
            cur = ex[0] if ex else race(ln, sex, dist, [])
            if not ex:
                races.append(cur)
            continue
        m = re.match(r"^(\d+)/\d+\s+(.+?,\s*\S+(?:\s\S+)?)\s+(\d+)\s+((?:\d{1,2}:)?\d{1,2}:\d{2}\.\d+)\s+\S+\s+\S+\s+\+\S+\s+"
                     r"\S+\s+\S+\s+(.+?)\s+([A-Z]{2,6})\s+(R|E\d|GR|\S{1,3})$", ln)
        if m and cur is not None:
            cur["rows"].append(row(int(m.group(1)), m.group(2), m.group(5), ptime(m.group(4)), "FIN", m.group(3), m.group(7)))
            continue
        m = re.match(r"^(\d+)/\d+\s+(.+?),\s*(.+?)\s+((?:\d{1,2}:)?\d{1,2}:\d{2}\.\d+)\s+\S+\s+\S+\s+\+\S+\s+\S+\s+\S+\s+(.+?)\s+([A-Z]{2,6})\s+(\S{1,3})$", ln)
        if m and cur is not None:
            # bib glued to the name ('Sa4c6ha' = 'Sacha' + bib 46): recover the digits as the bib
            first = re.sub(r"\d", "", m.group(3))
            bib = re.sub(r"\D", "", m.group(3))
            r = row(int(m.group(1)), f"{m.group(2)}, {first}", m.group(5), ptime(m.group(4)), "FIN", bib, m.group(7))
            cur["rows"].append(r)
            cur["notes"].append(f"place {m.group(1)}: bib digits interleaved with the first name in the PDF text; repaired")
            continue
        m = re.match(r"^(DNF|DNS|DQ)\s+(.+?,\s*\S+(?:\s\S+)?)\s+(\d+)\s+.*?\s(.+?)\s+([A-Z]{2,6})\s+(\S{1,3})$", ln)
        if m and cur is not None:
            cur["rows"].append(row(None, m.group(2), m.group(4), None, m.group(1), m.group(3), m.group(6)))
    return races


def norm(s):
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def fam_rseq24(path, sex, dist):
    """Laval copy of the 2024 RSEQ university champs: 'Pos DossardNom Equipe Temps' (bib glued to the header)."""
    rs = fam_columns(path, r"^Pos Dossard", "Nom", "Équipe", dist=dist, time_col="Temps", bib_col="Dossard",
                     notime_status="DNS")
    for r in rs:
        r["sex"] = sex
        r["notes"].append("rows listed after the finishers without a time are written as DNS (source does not say DNF or DNS)")
        for x in r["rows"]:
            if "(HC)" in x["name"]:
                # hors concours: the leading number is the bib, there is no place
                x["bib"], x["place"] = str(x["place"]), None
                x["name"] = x["name"].replace("(HC)", "").strip()
                x["status"] = "HC"     # hors concours: runs outside the championship
                x["first"], x["last"] = split_name(x["name"])
                r["notes"].append("hors-concours (HC) runners have no place; place left blank, time kept, status HC")
                continue
            m = re.match(r"^(\d+)\s+(.*)$", x["name"])
            if m:
                x["bib"], x["name"] = m.group(1), m.group(2)
                x["first"], x["last"] = split_name(x["name"])
    return rs


def fam_rseq25(path, sex, dist):
    """2025 RSEQ provincial champs (McGill copy): 'Place Dossard Nom RSEQ CIVIL Temps'; one section per category."""
    rs = fam_columns(path, r"^Place Dossard Nom RSEQ CIVIL Temps", "Nom", "RSEQ", dist=dist, time_col="Temps",
                     bib_col="Dossard", fallback_team_col="CIVIL",
                     sex_rules=[(r"^(Universit|Coll|Sen|Junior|Juv|Cadet|Benj|Master|Ma[iî]tre|Open|Ouvert)", sex)],
                     title_rx=r".")
    for r in rs:
        r["sex"] = sex
    # the file lists the whole field first (university + senior/civil), then re-lists per category; keep the first
    return rs[:1]


def fam_wcc(path, dist):
    """Calgary-hosted results (2025 Western Canadian Challenge, 2026 CW champs): '<Sex> Heat Results' sections,
    columns 'Pos Pos Division Time No. Sta Name School Name Lap...'."""
    rs = fam_columns(path, r"^Pos Pos Division Time No\.", "Name", "School Name", merge=("School Name",), dist=dist,
                     bib_col="No.", time_col="Time",
                     sex_rules=[(r"Rookie|Team Results", None), (r"^Female Heat Results", "F"),
                                (r"^Male Heat Results", "M"), (r"Results", None)], title_rx=r"Results")
    out = {}
    for r in rs:
        if r["sex"] is None:
            continue
        if r["sex"] in out:
            out[r["sex"]]["rows"] += r["rows"]
        else:
            out[r["sex"]] = r
    return list(out.values())


def fam_hytek_pre(path):
    """Hy-Tek 'Individual Results' text pages (oceanathletics CanWest 2025):
    '  1,  1      25:25.2 Kuchar, Jaxon                  Victoria Vikes'; sections '<Men|Women> 8k Run CC ...'."""
    soup = BeautifulSoup(open(path, "rb").read(), "lxml")
    text = soup.get_text("\n")
    races, cur, mode = [], None, ""
    for ln in text.splitlines():
        mh = re.match(r"^\s*(Men|Women|Mixed)\s+(\d+(?:\.\d+)?)k\b(.*)$", ln)
        if mh:
            if mh.group(1) == "Mixed" or re.search(r"relay|4x", ln, re.I):
                cur = None
                continue
            cur = race(ln.strip(), "M" if mh.group(1) == "Men" else "F", float(mh.group(2)), [])
            races.append(cur)
            mode = ""
            continue
        if re.match(r"^\s*Individual Results", ln):
            mode = "ind"
            continue
        if re.match(r"^\s*Team Scores", ln):
            mode = "team"
            continue
        if cur is None or mode != "ind":
            continue
        m = re.match(r"^\s*(\d+|DNF|DNS|DQ),\s*\d*\s+(\S+)\s+(.+?)\s{2,}(.*?)\s*$", ln)
        if m:
            st = m.group(1) if m.group(1) in STATUS else "FIN"
            t = ptime(m.group(2))
            if m.group(2) in STATUS:
                st = STATUS[m.group(2)]
            cur["rows"].append(row(int(m.group(1)) if st == "FIN" else None, m.group(3), m.group(4),
                                   t if st == "FIN" else None, st))
    return races


def fam_aus24(path):
    """2024 AUS champs (Athletics NorthEAST): team pages, then 'Place Score Bib No Name Team Time Pace Rookie'."""
    rs = fam_gap(path, r"^Place Score Bib No Name Team Time Pace", dist=8.0,
                 reset_rx=r"^Team - |Final Team Results|^Team Score|Cumulative",
                 sex_rules=[(r"Women's Championship", "F"), (r"Men's Championship", "M")])
    for r in rs:          # 'Score Bib' -> nums = [score, bib]
        pass
    return rs


YR_RX = re.compile(r"^(R|RS|GR|E\d|FR|SO|JR|SR|[1-6]|I{1,3}|IV|V|Y\d)$")
PACE_RX = re.compile(r"^\d{1,2}:\d{2}(\.\d)?/(K|km|M|mi)$", re.I)


def fields(ws, gap=7.0):
    """Split a line's words into fields wherever the horizontal gap exceeds `gap` points."""
    out = []
    for w in ws:
        if out and w["x0"] - out[-1][-1]["x1"] <= gap:
            out[-1].append(w)
        else:
            out.append([w])
    return [" ".join(x["text"] for x in f) for f in out]


def fam_gap(path, header_rx, sex_rules=None, reset_rx=None, dist=None, sex=None, gap=7.0, title_rx=r".",
            place_rx=r"^\(?(\d+)[./)]?$", skip_rx=None, bib_idx=-1):
    """Row = place number first, then fields split on large x gaps. Text fields: 1st = name, 2nd = team.
    Numeric fields: place, (score), bib; first time-like field = time; YR-like fields = year."""
    races, cur, active, sx, title = [], None, False, sex, ""
    for pno, ws in word_lines(path):
        txt = text_of(ws)
        if re.search(header_rx, txt):
            active = True
            continue
        if reset_rx and re.search(reset_rx, txt):
            active = False
            cur = None
            continue
        fs = fields(ws, gap)
        m = re.match(place_rx, fs[0]) if fs else None
        stat = next((STATUS[f] for f in fs if f in STATUS), None)
        if active and (m or (fs and fs[0] in STATUS)) and (any(TIME_RX.match(f) for f in fs) or stat):
            if skip_rx and re.search(skip_rx, txt):
                continue
            texts, nums, t, yr = [], [], None, ""
            for f in fs[1:] if m else fs:
                if f in STATUS:
                    continue
                if TIME_RX.match(f):
                    t = t if t is not None else ptime(f)
                elif PACE_RX.match(f) or re.match(r"^\+", f):
                    continue
                elif re.fullmatch(r"\d+/\d+", f):
                    continue                      # division / sex place ('3/68')
                elif re.fullmatch(r"\(?\d+\)?", f):
                    nums.append(f.strip("()"))
                elif YR_RX.match(f):
                    yr = f
                elif re.search(r"[A-Za-zÀ-ÿ]", f):
                    # a field can carry a trailing class tag ('Huskies R')
                    texts.append(f)
            name = texts[0] if texts else ""
            team = texts[1] if len(texts) > 1 else ""
            st = stat or "FIN"
            place = int(m.group(1)) if m and st == "FIN" else None
            if st != "FIN":
                t = None
            bib = nums[bib_idx] if len(nums) > abs(bib_idx) - (1 if bib_idx < 0 else 0) else ""
            if cur is None:
                cur = race(title or "race", sx, dist, [])
                races.append(cur)
            cur["rows"].append(row(place, name, team, t, st, bib, yr))
            continue
        if sex_rules:
            for rx, s2 in sex_rules:
                if re.search(rx, txt):
                    sx, title, cur = s2, txt, None
                    break
    return races


def fam_sms_html(path):
    """SportMadeSimple static HTML (Don Mills 2024 copy): race title text '(MEN|WOMEN) • n Kilometers' then a table
    with columns Athlete(place) | Athlete(name) | Yr. | # | Team | Score | Time ..."""
    soup = BeautifulSoup(open(path, "rb").read(), "lxml")
    races, title = [], None
    for el in soup.find_all(string=True) + []:
        pass
    for el in soup.descendants:
        if getattr(el, "name", None) is None:
            s = str(el).strip()
            if re.search(r"^(MEN|WOMEN|Men|Women)\b.*(Kilomet|\dk\b)", s):
                title = s
            continue
        if el.name != "table" or title is None:
            continue
        heads = [th.get_text(" ", strip=True) for th in el.find_all("th")]
        if not heads or heads[0] != "Athlete":
            continue
        sx = "F" if re.match(r"(?i)women", title) else "M"
        md = re.search(r"([\d.]+)\s*Kilomet", title)
        r = race(title, sx, float(md.group(1)) if md else None, [])
        for tr in el.find_all("tr"):
            tds = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
            if len(tds) < 7:
                continue
            pl = re.match(r"^(\d+)", tds[0])
            st = "FIN"
            t = ptime(tds[6])
            if tds[0] in STATUS or tds[6] in STATUS:
                st = STATUS.get(tds[0]) or STATUS.get(tds[6])
            elif not pl and t is None:
                st = "DNF"          # listed after the finishers with no place or time; status not printed
            r["rows"].append(row(int(pl.group(1)) if pl and st == "FIN" else None, tds[1], tds[4],
                                 t if st == "FIN" else None, st, tds[3], tds[2]))
        races.append(r)
        title = None
    return races


def ocr_lines(jsonl_path, ybin=150):
    """Rebuild visual lines from xc_data/ocr/pdf_ocr JSONL (page, text, x, y, w, h)."""
    import json
    L = [json.loads(l) for l in open(jsonl_path) if l.strip()]
    rows = {}
    for l in L:
        rows.setdefault((l["page"], round((l["y"] + l["h"] / 2) * ybin)), []).append(l)
    out = []
    for k in sorted(rows):
        if out and out[-1][0][0] == k[0] and k[1] - out[-1][0][1] <= 1:
            out[-1][1].extend(rows[k])
            out[-1][0] = k
        else:
            out.append([k, list(rows[k])])
    return [(k[0], sorted(ws, key=lambda x: x["x"])) for k, ws in out]


def fam_sportchrono_ocr(jsonl_path, sex, dist):
    """Sportchrono web page printed to PDF with unextractable fonts (2024 Vert & Or invitational), read by OCR.
    Record starts with 'n / N' at x<0.14; name '(Team)' may wrap onto the next line; times hh:mm:ss in the
    chip (x~0.29) and official (x~0.34) columns; OCR noise in a time leaves it blank."""
    import json
    L = [json.loads(l) for l in open(jsonl_path) if l.strip()]
    L.sort(key=lambda w: (w["page"], w["y"]))
    starts = []
    for w in L:
        m = re.match(r"^(\d+)\s*/\s*\d+\s*(.*)$", w["text"].strip())
        if w["x"] < 0.14 and m:
            starts.append((w, int(m.group(1)), m.group(2)))
    rows, bad = [], 0
    for i, (w0, place, rest) in enumerate(starts):
        y0, pg = w0["y"], w0["page"]
        nxt = starts[i + 1][0] if i + 1 < len(starts) else None
        y1 = nxt["y"] if nxt is not None and nxt["page"] == pg else y0 + 0.03
        y1 = min(y1, y0 + 0.03)
        mine = [w for w in L if w["page"] == pg and y0 - 0.006 <= w["y"] < y1 - 0.004 and w is not w0]
        name_parts = ([(y0, 0.14, rest)] if rest else []) + [(w["y"], w["x"], w["text"].strip()) for w in mine
                                                            if 0.14 <= w["x"] < 0.28]
        name_parts.sort()
        full = " ".join(t for _, _, t in name_parts)
        times = [w["text"].strip() for w in sorted(mine, key=lambda w: w["x"]) if 0.28 <= w["x"] < 0.37]
        bibs = [w["text"].strip() for w in mine if 0.42 <= w["x"] < 0.50 and re.fullmatch(r"\d{1,4}", w["text"].strip())]
        mt = re.match(r"^([^(]*)\(([^)]*)", full)
        name, team = (mt.group(1).strip(), mt.group(2).strip()) if mt else (full, "")
        tv = next((ptime(t) for t in times if re.fullmatch(r"\d{2}:\d{2}:\d{2}", t)), None)
        if tv is None:
            bad += 1
        rows.append(row(place, name, team, tv, "FIN", bibs[0] if bibs else ""))
    rc = race(f"Vert & Or invitational ({sex})", sex, dist, rows,
              notes=[f"OCR of a browser print-out; {bad} times unreadable (blank)"])
    return [rc]


def fam_webscorer_tables(path):
    """Webscorer export pasted inline on a Trackie page (2024 Dakota Classic): one table per sex, preceded by
    "Men's" / "Women's"; columns Place, Bib, Name, First name, Last name, Team name, ..., Time, ..., Pace.
    Distance is derived from median time / pace."""
    import io as _io
    import pandas as pd
    t = open(path, encoding="utf-8", errors="replace").read()
    i, j = t.find("<main>"), t.find("</main>")
    main = t[i:j] if i >= 0 else t
    soup = BeautifulSoup(main, "lxml")
    races = []
    for tb in soup.find_all("table"):
        prev = tb.find_previous(string=re.compile(r"^\s*(Men's|Women's)\s*$"))
        sx = "F" if prev and "Women" in prev else "M"
        df = pd.read_html(_io.StringIO(str(tb)))[0]
        hdr = [str(x) for x in df.iloc[0]]
        df = df.iloc[1:]
        df.columns = hdr
        rows, dists = [], []
        for _, r in df.iterrows():
            pl = str(r["Place"]).strip()
            tm = str(r["Time"]).strip()
            st = STATUS.get(tm, "FIN")
            tv = ptime(tm) if st == "FIN" else None
            pace = ptime(str(r.get("Pace (time / km)", "")).strip())
            if tv and pace:
                dists.append(tv / pace)
            rows.append(row(int(pl) if pl.isdigit() and st == "FIN" else None, f"{r['First name']} {r['Last name']}",
                            str(r["Team name"]) if str(r["Team name"]) != "nan" else "", tv, st, str(r["Bib"]),
                            first=str(r["First name"]), last=str(r["Last name"])))
        dist = None
        if dists:
            dists.sort()
            dist = round(dists[len(dists) // 2] * 2) / 2
        races.append(race(f"{sx} race", sx, dist, rows, notes=["distance derived from time / pace"]))
    return races


def fam_gp_sheet(path, block_sex=None):
    """ACAC Running Room Grand Prix spreadsheet print-outs: 'Runner Team Bib# Time Place ...' blocks.
    Sex/distance from a "Men's 8km" / "Women's 6km" line; otherwise from block_sex (list, in block order)."""
    with pdfplumber.open(path) as pdf:
        text = "\n".join((p.extract_text() or "") for p in pdf.pages)
    races, cur, sx, dist, nblock = [], None, None, None, 0
    for ln in text.splitlines():
        ln = ln.strip()
        mh = re.match(r"^(Men|Women)'?s\s+(\d+)\s*km", ln, re.I)
        if mh:
            sx = "F" if mh.group(1).lower() == "women" else "M"
            dist = float(mh.group(2))
            continue
        md = re.match(r"^(\d+)\s*km results", ln, re.I)
        if md:
            dist = float(md.group(1))
            continue
        if ln.startswith("Runner Team Bib#"):
            s2 = sx or (block_sex[nblock] if block_sex and nblock < len(block_sex) else None)
            nblock += 1
            cur = race(f"block {nblock}", s2, dist, [])
            races.append(cur)
            sx = None
            continue
        if cur is None:
            continue
        m = re.match(r"^(.+?)\s+([A-Za-z]{2,6})\s+(\d{1,4})\s+((?:\d{1,2}:)?\d{1,2}:\d{2}(?:\.\d+)?)\s+(\d+)\b", ln)
        if m:
            cur["rows"].append(row(int(m.group(5)), m.group(1), m.group(2), ptime(m.group(4)), "FIN", m.group(3)))
    return races


def fam_gp_raceroster(path):
    """ACAC GP #4 2026 (CUE): '1 NATHAN WOYESSA (SAIT) M: 1 SO 381 00:26:33.79 ...' with "Men's 8k" / "Women's 6k" titles."""
    with pdfplumber.open(path) as pdf:
        text = "\n".join((p.extract_text() or "") for p in pdf.pages)
    races, cur = [], None
    for ln in text.splitlines():
        ln = ln.strip()
        mh = re.search(r"(Men|Women)'s\s+(\d+)k", ln)
        if mh and "Grand Prix" in ln:
            sx = "F" if mh.group(1) == "Women" else "M"
            ex = [r for r in races if r["sex"] == sx]
            cur = ex[0] if ex else race(ln, sx, float(mh.group(2)), [])
            if not ex:
                races.append(cur)
            continue
        mw = re.match(r"^(\d+|DNF|DNS)\s+([^()]*?)\s*[MF]:\s*\d*\s+(?:[A-Z]{2}\s+)?(\d{1,4})\s+((?:\d{1,2}:)?\d{1,2}:\d{2}(?:\.\d+)?)\s", ln + " ")
        if mw and cur is not None:
            # name (part) and team wrapped onto the next lines
            st = STATUS.get(mw.group(1), "FIN")
            cur["rows"].append(row(int(mw.group(1)) if st == "FIN" else None, mw.group(2), "", ptime(mw.group(4)) if st == "FIN" else None,
                                   st, mw.group(3)))
            cur["_wrap"] = True
            continue
        if cur is not None and cur.get("_wrap"):
            mt = re.match(r"^([A-ZÀ-Ý' .-]*?)\s*\(([^)]*)\)$", ln)
            if mt:
                x = cur["rows"][-1]
                nm = (x["name"] + mt.group(1)) if x["name"].endswith("-") else (x["name"] + " " + mt.group(1))
                cur["rows"][-1] = row(x["place"], nm.strip(), mt.group(2), x["time_s"], x["status"], x["bib"])
                cur["_wrap"] = False
                continue
            if re.fullmatch(r"[A-ZÀ-Ý' .-]+", ln):
                x = cur["rows"][-1]
                cur["rows"][-1] = row(x["place"], (x["name"] + " " + ln).strip(), x["team"], x["time_s"], x["status"], x["bib"])
                continue
            cur["_wrap"] = False
        m = re.match(r"^(\d+|DNF|DNS)\s+(.+?)\s+\(([^)]*)\)\s+.*?\b(\d{1,4})\s+((?:\d{1,2}:)?\d{1,2}:\d{2}(?:\.\d+)?)\s", ln + " ")
        if m and cur is not None:
            st = STATUS.get(m.group(1), "FIN")
            cur["rows"].append(row(int(m.group(1)) if st == "FIN" else None, m.group(2), m.group(3),
                                   ptime(m.group(5)) if st == "FIN" else None, st, m.group(4)))
    for r in races:
        r.pop("_wrap", None)
    return races


def half_texts(path, layout=False):
    """Text of the left and right half of every page (two-column result print-outs)."""
    out = []
    with pdfplumber.open(path) as pdf:
        for p in pdf.pages:
            w, h = p.width, p.height
            for bb in ((0, 0, w / 2, h), (w / 2, 0, w, h)):
                c = p.crop(bb)
                out.append(c.extract_text(layout=layout) or "")
    return out


def fam_two_col_hytek(path):
    """Hy-Tek two-column page (Chris McCubbins 2024): parse each half with the pdfB Hy-Tek parser."""
    from xc_data.parse.formats.pdf_layout import parse_hytek
    return parse_hytek(half_texts(path, layout=True))


def fam_two_col_rows(path, sex, dist, yr_rx=r"FR|SO|JR|SR|GR|RS"):
    """Two-column individual results 'Place Score Name Team Year Time' (St. Olaf 2024): each half page
    separately; the class token splits name from team only when the team is one known word sequence, so the
    name is taken as the first two tokens unless the team string maps ('U of Manitoba')."""
    rows = []
    for t in half_texts(path):
        for ln in t.splitlines():
            m = re.match(rf"^(\d+)\s+(?:\(?[<>\d ]+\)\s+|\d+\s+)?(.+?)\s+({yr_rx})\s+((?:\d{{1,2}}:)?\d{{1,2}}:\d{{2}}\.\d)$", ln.strip())
            if m:
                rows.append((int(m.group(1)), m.group(2), m.group(3), ptime(m.group(4))))
    rows = sorted(set(rows))
    out = []
    for pl, nt, yr, t in rows:
        toks = nt.split()
        name, team = " ".join(toks[:2]), " ".join(toks[2:])
        mt = re.search(r"\b(U of Manitoba|University of Manitoba|Manitoba|U of [A-Z][a-z]+)$", nt)
        if mt:
            team = mt.group(1)
            name = nt[:mt.start()].strip()
        out.append(row(pl, name, team, t, "FIN", "", yr))
    return [race("individual", sex, dist, out, notes=["two-column page read half by half; name = first two tokens "
                                                      "unless a Canadian team string is recognised"])]


def fam_joepiane26(path):
    """2026 Joe Piane results PDF: '#n <Women's|Men's> <Gold|Blue|Open> <dist>k' titles; rows
    'PL Name YR Team <splits...> TIME PTS' (final time = last time token)."""
    with pdfplumber.open(path) as pdf:
        text = "\n".join((p.extract_text() or "") for p in pdf.pages)
    races, cur = [], None
    for ln in text.splitlines():
        ln = ln.strip()
        mh = re.match(r"^#\d+\s+(Women's|Men's)\s+(.+?)\s+(\d+(?:\.\d+)?)k$", ln)
        if mh:
            sx = "F" if mh.group(1).startswith("Women") else "M"
            if any(r["title"] == ln for r in races):
                cur = None             # the title repeats over the team-score pages
                continue
            cur = race(ln, sx, float(mh.group(3)), [], division=mh.group(2))
            races.append(cur)
            continue
        if cur is None:
            continue
        m = re.match(r"^(\d+|DNF|DNS)\s+(.+?)\s+(FR|SO|JR|SR|GR|RS|R|E\d|\d|--)\s+(.+?)\s+(?:\d{1,2}:\d{2}\.\d\s.*\s)?"
                     r"((?:\d{1,2}:)?\d{1,2}:\d{2}\.\d)(?:\s+\d+)?$", ln)
        if m:
            st = STATUS.get(m.group(1), "FIN")
            team = re.split(r"\s+\d{1,2}:\d{2}\.\d", m.group(4))[0]
            cur["rows"].append(row(int(m.group(1)) if st == "FIN" else None, m.group(2), team,
                                   ptime(m.group(5)) if st == "FIN" else None, st, "", m.group(3)))
    return races


def fam_athleticlive_print(path, sex, dist):
    """AthleticLIVE event page saved from a browser as PDF (RSEQ 2026). Left column only
    (x < 340; the team-score grid sits to the right): '<place> <name> <time>' then the team on the next
    line ('HC' = hors concours, no team) then '#<bib>'. The page lists finishers 1-100 only."""
    recs = []
    for pno, ws in word_lines(path):
        ws = [w for w in ws if w["x0"] < 340]
        if not ws:
            continue
        txt = text_of(ws)
        m = re.match(r"^(\d+)\s+(.+?)\s+((?:\d{1,2}:)?\d{1,2}:\d{2}\.\d)$", txt)
        if m and ws[0]["x0"] < 60:
            recs.append(dict(place=int(m.group(1)), name=m.group(2), t=ptime(m.group(3)), team="", bib=""))
            continue
        if not recs:
            continue
        mb = re.match(r"^#(\d+)$", txt)
        if mb:
            recs[-1]["bib"] = mb.group(1)
        elif ws[0]["x0"] > 80 and not recs[-1]["bib"] and not re.search(r"\d:\d\d|live\.athletic|AthleticLIVE", txt):
            recs[-1]["team"] = (recs[-1]["team"] + " " + txt).strip()
    rows = [row(r["place"], r["name"], r["team"], r["t"], "FIN", r["bib"]) for r in recs]
    return [race(f"AthleticLIVE {sex} {dist} km", sex, dist, rows,
                 notes=["AthleticLIVE page saved as PDF by hand; the page shows finishers 1-100 only",
                        "team 'HC' = hors concours (no team), is_usports 0"])]
