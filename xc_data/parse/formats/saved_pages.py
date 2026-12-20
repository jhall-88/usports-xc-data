"""Family parsers for result pages saved by hand from a browser (as PDF or HTML).

Used by the 2021-23 and 2024-26 blocks. Same return shape as pdf_layout's families:
a list of race dicts {title, sex, dist_km, division, rows: [{place, name, first, last, team, time_s, status, bib, yr}], notes}.
Counts and structure only: nothing here summarises results.
"""
from __future__ import annotations

import re

import pdfplumber

from xc_data.parse.formats import word_layout as fam
from xc_data.parse.formats.word_layout import ptime, row, race, word_lines, text_of, split_name

TIME_ANY = r"(?:\d{1,2}:)?\d{1,2}:\d{2}(?:\.\d{1,3})?"


def _title_case_if_lower(s):
    s = (s or "").strip()
    return s.title() if s and s == s.lower() else s


# ------------------------------------------------------------------ RunnerSpace pages (StFX 2024, Lakefront 2026)
def fam_live_print(path, sex, dist, maxx=340):
    """live.<host>/meets/.../events/xc page printed to PDF. Left column: '<place|--> <name> <time|NT>' then the team
    line, then a detail line ('+3pts', '#127', 'Age: 24', 'Yr: E3'). The right-hand team-score grid (x >= maxx)
    is ignored. A '--' place with no time is a DNF."""
    recs = []
    for pno, ws in word_lines(path):
        ws = [w for w in ws if w["x0"] < maxx]
        if not ws:
            continue
        txt = text_of(ws)
        m = re.match(rf"^(\d+|--)\s+(.+?)(?:\s+({TIME_ANY}|NT|DNF|DNS|DQ))?$", txt)
        if m and ws[0]["x0"] < 60 and not re.match(r"^\d+\s*-\s*(\d+|--)\s*\|", txt) and not re.search(r"https?:|^\d+/\d+/\d+,", txt):
            nm = m.group(2)
            if re.search(r"\|", nm):
                continue
            tv = m.group(3)
            recs.append(dict(place=None if m.group(1) == "--" else int(m.group(1)), name=nm, t=ptime(tv) if tv and tv[0].isdigit() else None,
                             st=("FIN" if tv and tv[0].isdigit() else (fam.STATUS.get(tv or "NT", "DNF"))), team="", bib="", yr="", got_team=False))
            continue
        if not recs or recs[-1]["got_team"] is None:
            continue
        if re.search(r"Results last updated|Timed by|Results By|Email|©|Version|https?:|^\d+\s*-\s*(\d+|--)\s*\|", txt):
            continue
        r = recs[-1]
        if re.search(r"(?:^|\s)(#\d+|Yr:|Age:|\+?\d+pts)", txt) and ws[0]["x0"] < 85 and r["got_team"]:
            mb = re.search(r"#(\d+)", txt)
            if mb:
                r["bib"] = mb.group(1)
            my = re.search(r"Yr:\s*(\S+)", txt)
            if my:
                r["yr"] = my.group(1)
            r["got_team"] = None          # row complete
        elif not r["got_team"]:
            r["team"] = txt
            r["got_team"] = True
    rows = []
    for r in recs:
        first, last = split_name(r["name"])
        rows.append(row(r["place"], r["name"], r["team"], r["t"], r["st"], r["bib"], r["yr"] if re.fullmatch(r"E?[1-6R]|R|FR|SO|JR|SR", r["yr"] or "") else "",
                        first=first, last=last))
    return [race(f"live page {sex} {dist} km", sex, dist, rows, notes=["RunnerSpace/Athletic live page saved as PDF by hand; '--' place with no time = DNF"])]


# ------------------------------------------------------------------ TFRRS meet-results pages
def fam_tfrrs(path):
    """TFRRS meet page printed to PDF: 'PL NAME YEAR TEAM Avg. Mile TIME SCORE' with names and team names wrapped over
    2-3 lines above/below the row. Rows are anchored by the place number (PL column) and a time in the TIME column;
    wrapped words go to the nearest anchor in y. DNF rows have place 0."""
    races = []
    cur = None
    last_zone = ("ind", "")
    with pdfplumber.open(path) as pdf:
        for pi, page in enumerate(pdf.pages):
            ws = page.extract_words(keep_blank_chars=False, x_tolerance=1.5)
            ws.sort(key=lambda w: (w["top"], w["x0"]))
            # section markers on this page
            lines = []
            for w in ws:
                if lines and abs(lines[-1][0] - w["top"]) <= 2.5:
                    lines[-1][1].append(w)
                else:
                    lines.append([w["top"], [w]])
            events = []                    # (top, kind, title)
            hdrs = []
            for top, l in lines:
                l.sort(key=lambda w: w["x0"])
                t = text_of(l)
                if "Individual Results" in t:
                    events.append((top, "ind", t))
                elif "Team Results" in t:
                    events.append((top, "team", t))
                if re.match(r"^PL NAME YEAR TEAM", t):
                    hdrs.append((top, {w["text"]: w["x0"] for w in l}))
            if not hdrs:
                continue
            anchors = []
            for top, l in lines:
                hd = None
                for ht, h in hdrs:
                    if ht < top:
                        hd = h
                if hd is None:
                    continue
                px, nx, timex, scx = hd["PL"], hd["NAME"], hd["TIME"], hd.get("SCORE", 9999)
                pl = [w for w in l if px - 6 <= w["x0"] < nx - 8 and re.fullmatch(r"\d+", w["text"])]
                tm = [w for w in l if timex - 8 <= w["x0"] < scx - 4 and (re.fullmatch(TIME_ANY, w["text"]) or w["text"] in ("DNF", "DNS", "DQ"))]
                if pl and tm:
                    anchors.append(dict(top=top, place=int(pl[0]["text"]), tm=tm[0]["text"], words=[], page=pi, hd=hd))
            if not anchors:
                continue
            for w in ws:
                a = min(anchors, key=lambda a: abs(a["top"] - w["top"]))
                if abs(a["top"] - w["top"]) > 24:
                    continue
                hd = a["hd"]
                if w["x0"] < hd["NAME"] - 6 or w["x0"] >= hd.get("Avg.", 9999) - 4:
                    continue
                a["words"].append(w)
            # which zone does each anchor belong to
            for a in anchors:
                zone = last_zone
                for top, kind, t in events:
                    if top < a["top"]:
                        zone = (kind, t)
                last_zone = zone
                a["zone"] = zone
                if zone[0] != "ind":
                    continue
                if cur is None or cur["t"] != zone[1]:
                    cur = dict(kind="ind", t=zone[1], rows=[])
                    races.append(cur)
                ws2 = sorted(a["words"], key=lambda w: (round(w["top"]), w["x0"]))
                yx, tx = a["hd"]["YEAR"], a["hd"]["TEAM"]
                name = " ".join(w["text"] for w in sorted([w for w in ws2 if w["x0"] < yx - 6], key=lambda w: (round(w["top"] / 3), w["x0"])))
                yr = " ".join(w["text"] for w in ws2 if yx - 6 <= w["x0"] < tx - 6)
                team = " ".join(w["text"] for w in sorted([w for w in ws2 if w["x0"] >= tx - 6], key=lambda w: (round(w["top"] / 3), w["x0"])))
                st = "FIN"
                t = None
                if a["tm"] in ("DNF", "DNS", "DQ"):
                    st = a["tm"]
                else:
                    t = ptime(a["tm"])
                cur["rows"].append(dict(place=a["place"] if st == "FIN" and a["place"] > 0 else None, name=name, yr=yr, team=team, t=t, st=st))
            if events:
                last_zone = (events[-1][1], events[-1][2])
    out = []
    for c in races:
        title = c["t"]
        sex = "F" if re.search(r"Women", title) else ("M" if re.search(r"\bMen", title) else None)
        md = re.search(r"\((\d+)k\)", title, re.I)
        dist = float(md.group(1)) if md else None
        rows = []
        for r in c["rows"]:
            yr = re.match(r"^([A-Z]{2})-\d", r["yr"] or "")
            nm = re.sub(r"\s*\b(?:20\d\d|\?|[A-Z]{2}-\d)\b\s*", " ", r["name"]).strip()
            nm = re.sub(r"\s+\?$", "", nm)
            rows.append(row(r["place"], nm, r["team"], r["t"], r["st"], "", yr.group(1) if yr else ""))
        out.append(race(title, sex, dist, rows, notes=["TFRRS meet page saved as PDF by hand; place 0 = DNF"]))
    return out


# ------------------------------------------------------------------ Leone Timing two-column page (Hoffmann 2024)
def fam_leone_2col(path, sex, dist):
    """Leone Timing results page printed in two columns: 'place name time [pts]' then 'Team[YR] - bib [+gap]'."""
    recs = []
    for half in (0, 1):
        cur = None
        for pno, ws in word_lines(path):
            w2 = [w for w in ws if (w["x0"] < 300) == (half == 0)]
            if not w2:
                continue
            txt = text_of(w2)
            m = re.match(rf"^(\d+)\s+(.+?)\s+({TIME_ANY}|DNF|DNS|DQ)(?:\s+\d+)?$", txt)
            if m and abs(w2[0]["x0"] - (38 if half == 0 else 316)) < 20:
                cur = dict(place=int(m.group(1)), name=m.group(2), t=m.group(3), team="", bib="", yr="", page=pno, half=half)
                recs.append(cur)
                continue
            mb = re.match(r"^(?P<team>.+?)\s*(?:\[(?P<yr>[A-Za-z]{2})\])?\s*-\s*(?P<bib>\d+)\s*(?:[-+]\S*)?$", txt)
            if mb and cur is not None and not cur["team"]:
                cur["team"], cur["yr"], cur["bib"] = mb.group("team").strip(" -"), mb.group("yr") or "", mb.group("bib")
    rows = []
    for r in sorted(recs, key=lambda r: r["place"]):
        st = "FIN" if re.match(r"\d", r["t"]) else r["t"]
        rows.append(row(r["place"] if st == "FIN" else None, r["name"], r["team"], ptime(r["t"]) if st == "FIN" else None, st, r["bib"], r["yr"].upper()))
    return [race(f"Leone {sex}", sex, dist, rows, notes=["Leone Timing page saved as PDF by hand; two-column page read half by half"])]


# ------------------------------------------------------------------ PNTFO (live.pntfo.com)
def fam_pntfo(path, sex, dist):
    """Name line, then '<place> <team> <time> [pts]', then '#<bib>' (Bill Roe 2026)."""
    lines = []
    for pno, ws in word_lines(path):
        lines.append(text_of(ws))
    rows = []
    orphans = []
    prev = None
    i = 0
    while i < len(lines):
        m = re.match(rf"^(\d+)\s+(.+?)\s+({TIME_ANY}|DNF|DNS|DQ)(?:\s+\d+)?$", lines[i])
        if m and prev is not None:
            bib = ""
            if i + 1 < len(lines) and re.match(r"^#\d+$", lines[i + 1]):
                bib = lines[i + 1][1:]
            st = "FIN" if m.group(3)[0].isdigit() else m.group(3)
            rows.append(row(int(m.group(1)) if st == "FIN" else None, prev, m.group(2), ptime(m.group(3)) if st == "FIN" else None, st, bib))
            prev = None
        elif re.match(rf"^(\d+)\s+({TIME_ANY})(?:\s+\d+)?$", lines[i]):
            # row split by a page break: place + time here, 'Name Team' on the first lines of the next page
            orphan = (int(lines[i].split()[0]), ptime(lines[i].split()[1]))
            j = i + 1
            while j < len(lines) and re.search(r"Event List|^11/29/26|^https?:|PLACE NAME", lines[j]):
                j += 1
            if j < len(lines):
                orphans.append((orphan, lines[j]))
            i = j
        elif re.match(r"^[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ .'’()-]+$", lines[i]) and not re.search(r"Event List|Results|Scores|PLACE|Race \d", lines[i]):
            prev = lines[i]
        i += 1
    teams = sorted({r["team"] for r in rows if r["team"]}, key=len, reverse=True)
    for (pl, t), nt in orphans:
        for tm in teams:
            if nt.endswith(" " + tm):
                rows.append(row(pl, nt[:-len(tm)].strip(), tm, t, "FIN", ""))
                break
        else:
            rows.append(row(pl, nt, "", t, "FIN", ""))
    rows.sort(key=lambda r: (r["place"] is None, r["place"] or 0))
    return [race(f"PNTFO {sex} {dist} km", sex, dist, rows, notes=["live.pntfo.com page saved as PDF by hand"])]


# ------------------------------------------------------------------ Webscorer overall results printed to PDF
def fam_webscorer_pdf(path, sex, dist):
    lines = [text_of(ws) for _, ws in word_lines(path)]
    rows = []
    for i, ln in enumerate(lines):
        m = re.match(rf"^(\d+|-)\s+(\d+)\s+(.+?)\s+(?:\d{{1,2}}\s+[MF]\s+Show\s+)?({TIME_ANY}|DNF|DNS|DQ)\s+(?:[-+]\S*)$", ln)
        if m:
            j = i + 1
            while j < len(lines) and re.match(r"^(https?:|\d+/\d+/\d+,|Place Bib|Affiliation$|Show all$)", lines[j]):
                j += 1                      # page break between the row and its affiliation line
            team = lines[j] if j < len(lines) else ""
            team = re.sub(r"\s+-\s+[A-Z]{2,6}$", "", team).strip()      # '... - UOFR' club code
            st = "FIN" if m.group(4)[0].isdigit() else m.group(4)
            rows.append(row(int(m.group(1)) if st == "FIN" and m.group(1) != "-" else None, m.group(3), team,
                            ptime(m.group(4)) if st == "FIN" else None, st, m.group(2)))
    return [race(f"Webscorer {sex} {dist} km", sex, dist, rows, notes=["Webscorer results page saved as PDF by hand"])]


# ------------------------------------------------------------------ Startline Timing event pages (Vancouver Spirit Run)
def fam_startline_event(path, dist):
    """Startline event page: Event | Place (n/N) | Time | # | Name | Team | Division | Place/Gender | Place/Division.
    Name and team wrap over 2-3 lines, so words go to the nearest row anchor. Sex from the Division prefix (M-/F-);
    the place used is the gender place. Rows are keyed by bib so a men + women + all-runner set of copies can overlap."""
    recs = {}
    with pdfplumber.open(path) as pdf:
        for pi, page in enumerate(pdf.pages):
            ws = page.extract_words(keep_blank_chars=False, x_tolerance=1.5)
            ws.sort(key=lambda w: (w["top"], w["x0"]))
            hdr = None
            for w in ws:
                if w["text"] == "Place" and w["x0"] < 200:
                    same = [x for x in ws if abs(x["top"] - w["top"]) < 3]
                    names = {x["text"]: x["x0"] for x in same}
                    if "Team" in names and "Division" in names and "Name" in names:
                        hdr = names
                        hy = w["top"]
                        break
            if not hdr:
                continue
            nx, tx, dx = hdr["Name"], hdr["Team"], hdr["Division"]
            pgx = hdr.get("Place/Gender", dx + 45)
            anchors = []
            for w in ws:
                if w["top"] > hy + 5 and abs(w["x0"] - hdr["Place"]) < 10 and re.fullmatch(r"\d+/\d+", w["text"]):
                    same = [x for x in ws if abs(x["top"] - w["top"]) < 3]
                    tm = [x for x in same if re.fullmatch(r"\d:\d\d:\d\d(\.\d+)?", x["text"])]
                    bib = [x for x in same if hdr["#"] - 12 <= x["x0"] < nx - 2 and re.fullmatch(r"\d+", x["text"])]
                    anchors.append(dict(top=w["top"], place=w["text"], tm=tm[0]["text"] if tm else None, bib=bib[0]["text"] if bib else "", words=[]))
            if not anchors:
                continue
            for w in ws:
                if w["top"] <= hy + 5 or not (nx - 3 <= w["x0"] < pgx - 3):
                    continue
                a = min(anchors, key=lambda a: abs(a["top"] - w["top"]))
                if abs(a["top"] - w["top"]) <= 20:
                    a["words"].append(w)
            for a in anchors:
                nm = " ".join(w["text"] for w in sorted([w for w in a["words"] if w["x0"] < tx - 3], key=lambda w: (round(w["top"] / 3), w["x0"])))
                tm = " ".join(w["text"] for w in sorted([w for w in a["words"] if tx - 3 <= w["x0"] < dx - 3], key=lambda w: (round(w["top"] / 3), w["x0"])))
                dv = " ".join(w["text"] for w in a["words"] if dx - 3 <= w["x0"] < pgx - 3)
                # gender place sits in the Place/Gender column
                gp = None
                for w in ws:
                    if abs(w["top"] - a["top"]) < 3 and pgx - 6 <= w["x0"] < pgx + 40 and re.fullmatch(r"\d+/\d+", w["text"]):
                        gp = int(w["text"].split("/")[0])
                key = (a["bib"], nm)
                recs[key] = dict(overall=int(a["place"].split("/")[0]), gp=gp, tm=a["tm"], name=nm, team=tm, div=dv, bib=a["bib"])
    out = {}
    for r in recs.values():
        sx = "M" if r["div"].startswith("M") else ("F" if r["div"].startswith("F") else None)
        out.setdefault(sx, []).append(r)
    if None in out and len(out) > 1:
        main = max((k for k in out if k), key=lambda k: len(out[k]))
        out[main] += out.pop(None)          # division missing in the source row: file's majority sex (single-sex event page)
    races = []
    for sx, rs in out.items():
        rows = []
        for r in sorted(rs, key=lambda r: (r["gp"] or 9999)):
            rows.append(row(r["gp"], r["name"], r["team"], ptime(r["tm"]) if r["tm"] else None, "FIN" if r["tm"] else "DNF", r["bib"], ""))
        races.append(race(f"Startline {sx} {dist} km", sx, dist, rows, division="Open",
                          notes=["Startline Timing event page saved as PDF by hand; place = gender place; all ages in the open race"]))
    return races


# ------------------------------------------------------------------ plain-text regex families (RSEQ rentrée 2026, Vert & Or 2026)
def _lines(path):
    with pdfplumber.open(path) as pdf:
        return [ln for pg in pdf.pages for ln in (pg.extract_text() or "").splitlines()]


def fam_rseq_rentree(path, sex, dist):
    """Hy-Tek-style 'Résultats' print: '<place> <Last>, <First> (<birth year>) <CODE>-RSEQ <time> <pts>'; DNS rows '--- ...'."""
    rows = []
    for ln in _lines(path):
        m = re.match(rf"^(\d+|---)\s+(.+?),\s+(.+?)\s+\((\d{{4}})\)\s+(.+?)\s*-(?:RSEQ|AQ|[A-Z]{{2,5}})\s+(?:({TIME_ANY})|(DNS|DNF|DQ|NT))(?:\s+\(\S+\))?(?:\s+\d+)?$", ln.strip())
        if m:
            st = "FIN" if m.group(6) else m.group(7).replace("NT", "DNF")
            rows.append(row(int(m.group(1)) if st == "FIN" and m.group(1) != "---" else None, f"{m.group(2)}, {m.group(3)}", m.group(5).strip(),
                            ptime(m.group(6)) if m.group(6) else None, st, "", "", first=m.group(3), last=m.group(2)))
    return [race(f"RSEQ rentree {sex}", sex, dist, rows, notes=["Hy-Tek print from the RSEQ site, saved by hand; club code '<CODE>-RSEQ' kept as the team; birth year dropped; '---' rows = DNS"])]


def fam_vert_or_2026(path, sex, dist):
    """'<rank> <bib><first> <last> <hh:mm:ss> <team>' (the bib is glued to the first name)."""
    rows = []
    for ln in _lines(path):
        m = re.match(r"^(\d+)\s+(\d{3,4})(\D.*?)\s*(\d\d:\d\d:\d\d)\s+(.+)$", ln.strip())
        if m:
            nm = _title_case_if_lower(re.sub(r"\s+", " ", m.group(3)).strip())
            nm = " ".join(w if not w.islower() else w.capitalize() for w in nm.split())
            rows.append(row(int(m.group(1)), nm, m.group(5).strip(), ptime(m.group(4)), "FIN", m.group(2)))
    return [race(f"Vert & Or {sex}", sex, dist, rows, notes=["results sheet saved as PDF by hand; bib glued to the first name in the source, split back out"])]


# ------------------------------------------------------------------ saved HTML pages
def _html_lines(path):
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(open(path, encoding="utf-8", errors="replace").read(), "lxml")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    for t in soup(["script", "style"]):
        t.decompose()
    return title, [ln.strip() for ln in soup.get_text("\n").split("\n") if ln.strip()]


def fam_iat_html(path, sex, dist):
    """'It's About Time' Timing (AthleticLIVE) results page saved as HTML: after 'Photo Finish', records of
    '<place>' '<name>' '<team>' '<time|DNF|DNS>' ['+Npts • #bib • Age: N' | '#bib • Age: N']; the team-score grid
    follows the last record. The page's own title must name the expected race (a page saved before the event tab
    switched shows the other race)."""
    title, L = _html_lines(path)
    want = "Women" if sex == "F" else "Men"
    if not re.match(rf"^{want}\b", title):
        raise ValueError(f"{path}: page title {title[:40]!r} is not the {want}'s race (saved before the tab switched?)")
    i = L.index("Photo Finish") + 1
    rows = []
    while i + 3 < len(L):
        p, nm, tm, t = L[i], L[i + 1], L[i + 2], L[i + 3]
        if not re.fullmatch(r"\d{1,3}", p) and p not in ("DNF", "DNS", "-"):
            break
        tv = ptime(t)
        st = "FIN" if tv is not None else t.upper() if t.upper() in ("DNF", "DNS", "DQ") else None
        if st is None:
            break
        bib = ""
        j = i + 4
        if j < len(L) and "Age:" in L[j] or j < len(L) and re.match(r"^(\+\d+pts\s*•\s*)?#\d+", L[j]):
            mb = re.search(r"#(\d+)", L[j])
            bib = mb.group(1) if mb else ""
            j += 1
        rows.append(row(int(p) if p.isdigit() and st == "FIN" else None, nm, tm, tv, st, bib))
        i = j
    return [race(title.split(" - ")[1] if " - " in title else title, sex, dist, rows,
                 notes=["'It's About Time' Timing page saved as HTML by hand"])]


def fam_sportchrono_html(path, sex, dist):
    """Sportchrono results page saved as HTML (2024 Vert & Or): records 'n / N', name, '(Team)', chip time, official
    time, pace, bib, age group, gender rank, overall rank, gap; non-finishers '-', name, '(Team)', 'Abandon', ..."""
    title, L = _html_lines(path)
    rows = []
    hms = re.compile(r"\d\d:\d\d:\d\d")
    for i, x in enumerate(L):
        m = re.fullmatch(r"(\d+)\s*/\s*\d+", x)
        if m and i + 2 < len(L) and hms.fullmatch(L[i + 2]):
            # a runner with no team: name, chip, official, pace, bib (the '(Team)' line is absent)
            rows.append(row(int(m.group(1)), L[i + 1], "", ptime(L[i + 2]), "FIN",
                            L[i + 5] if re.fullmatch(r"\d+", L[i + 5]) else ""))
            continue
        dnf = x == "-" and i + 3 < len(L) and L[i + 2].startswith("(") and L[i + 3] == "Abandon"
        if not (m or dnf) or i + 6 >= len(L) or not L[i + 2].startswith("("):
            continue
        if m and not hms.fullmatch(L[i + 3]):
            continue
        team = L[i + 2].strip("()")
        if dnf:
            rows.append(row(None, L[i + 1], team, None, "DNF", L[i + 6] if re.fullmatch(r"\d+", L[i + 6]) else ""))
        else:
            rows.append(row(int(m.group(1)), L[i + 1], team, ptime(L[i + 3]), "FIN",
                            L[i + 6] if re.fullmatch(r"\d+", L[i + 6]) else ""))
    return [race(f"Vert & Or ({sex})", sex, dist, rows,
                 notes=["Sportchrono page saved as HTML by hand; chip time"])]


# ------------------------------------------------------------------ more saved HTML pages
def _soup(path):
    from bs4 import BeautifulSoup
    return BeautifulSoup(open(path, encoding="utf-8", errors="replace").read(), "lxml")


def _cells(tr):
    return [re.sub(r"\s+", " ", c.get_text(" ", strip=True)) for c in tr.find_all(["td", "th"])]


def _sex_word(s):
    if re.search(r"(?i)\bwomen|\bfemale|\bgirls?\b", s):
        return "F"
    if re.search(r"(?i)\bmen|\bmale|\bboys?\b", s):
        return "M"
    return None


def fam_startline_html(path, dist, sex=None):
    """Startline Timing event page saved as HTML: one table Event | Place (n/N) | Time | Race # | Name ('LAST, First')
    | Team | Division | Place/Gender | Place/Division. Sex from the Division ('M-SENIOR', 'F-OPEN', 'FEMALE ...'),
    else the page's sex; place = the gender place (the Place column of a mixed event counts both sexes). A row with
    no place and no time is a DNS; 'DNF' in the Place column is a DNF."""
    s = _soup(path)
    tb = next(t for t in s.find_all("table") if "Place/Gender" in t.get_text())
    out = {}
    for tr in tb.find_all("tr")[1:]:
        c = _cells(tr)
        if len(c) < 9:
            continue
        ev, pl, tm, bib, nm, team, div, pg = c[:8]
        sx = "M" if re.match(r"(?i)^(M-|MALE)", div) else "F" if re.match(r"(?i)^(F-|FEMALE)", div) else sex
        t = ptime(tm) if tm else None
        if re.fullmatch(r"\d+/\d+", pl) and t is not None:
            gp = int(pg.split("/")[0]) if re.fullmatch(r"\d+/\d+", pg) else int(pl.split("/")[0])
            r = row(gp, nm, team, t, "FIN", bib)
        else:
            r = row(None, nm, team, None, "DNF" if pl.upper() == "DNF" else "DNS", bib)
        out.setdefault(sx, []).append(r)
    races = []
    for sx, rows in out.items():
        rows.sort(key=lambda r: (r["place"] is None, r["place"] or 0))
        races.append(race(f"Startline {sx}" + (f" {dist:g} km" if dist else ""), sx, dist, rows, division="Open",
                          notes=["Startline Timing event page saved as HTML by hand; place = gender place"]))
    return races


def fam_tfrrs_html(path):
    """TFRRS meet page saved as HTML: the saved_html.eng_tfrrs reader, rows in this module's shape.
    TFRRS prints DNS entries in the results table; they are kept as status DNS (no place, no time)."""
    from pathlib import Path
    from xc_data.parse.formats.saved_html import eng_tfrrs
    races = []
    for r in eng_tfrrs(Path(path), None):
        rows = [row(x["place"] if x["status"] == "FIN" else None, x["name"], x["team"], x["time_s"], x["status"],
                    x.get("bib", ""), x.get("yr", "")) for x in r["rows"]]
        races.append(race(r["title"], r["sex"], r["dist_km"], rows,
                          notes=["TFRRS meet page saved as HTML by hand; sex from the TFRRS team links"]))
    return races


def fam_pntfo_html(path, sex, dist):
    """live.pntfo.com event page saved as HTML: the 'Individual Results' table Place | Name (name, '#bib', team) |
    Team | Time | Points | splits. Place 'DNF' / 'DNS' rows have no time."""
    s = _soup(path)
    tb = next(t for t in s.find_all("table") if re.search(r"\bName\b", _cells(t.find("tr"))[1] if len(_cells(t.find("tr"))) > 1 else ""))
    hdr = _cells(tb.find("tr"))
    ip, iname, iteam, itime = (hdr.index(k) for k in ("Place", "Name", "Team", "Time"))
    rows = []
    for tr in tb.find_all("tr")[1:]:
        c = _cells(tr)
        if len(c) <= itime:
            continue
        parts = [p.strip() for p in tr.find_all(["td", "th"])[iname].get_text("|", strip=True).split("|") if p.strip()]
        nm = parts[0] if parts else ""
        bib = next((p[1:] for p in parts if re.fullmatch(r"#\d+", p)), "")
        pl, t = c[ip], ptime(c[itime]) if c[itime] else None
        if pl.isdigit() and t is not None:
            rows.append(row(int(pl), nm, c[iteam], t, "FIN", bib))
        else:
            rows.append(row(None, nm, c[iteam], None, pl.upper() if pl.upper() in ("DNF", "DNS", "DQ") else "DNF", bib))
    return [race(f"PNTFO {sex} {dist} km", sex, dist, rows, notes=["live.pntfo.com page saved as HTML by hand"])]


def fam_watchathletics_html(path):
    """watchathletics.com results page saved as HTML: per race a heading "MEN'S COLLEGIATE 8000M OFFICIAL RESULTS" (or
    WOMEN'S ... 6000M) then a table Place | Athlete | School / Team | Year | Time; team-score tables are skipped.
    A row whose Place is 'DNF' has no time."""
    s = _soup(path)
    races = []
    for tb in s.find_all("table"):
        hdr = _cells(tb.find("tr"))
        if "Athlete" not in hdr:
            continue
        head = tb.find_previous(string=re.compile(r"(?i)OFFICIAL RESULTS"))
        title = re.sub(r"\s+", " ", head).strip() if head else ""
        sx = _sex_word(title)
        md = re.search(r"(\d+)\s*(000M|KM)", title, re.I)
        dist = (float(md.group(1)) if md.group(2).upper() == "KM" else float(md.group(1))) if md else None
        ip, ia, it, iy, itm = (hdr.index(k) for k in ("Place", "Athlete", "School / Team", "Year", "Time"))
        rows = []
        for tr in tb.find_all("tr")[1:]:
            c = _cells(tr)
            if len(c) <= itm:
                continue
            t = ptime(c[itm])
            if c[ip].isdigit() and t is not None:
                rows.append(row(int(c[ip]), c[ia], c[it], t, "FIN", "", c[iy]))
            else:
                st = next((k for k in ("DNF", "DNS", "DQ") if k in (c[ip] + " " + c[itm]).upper()), "DNF")
                rows.append(row(None, c[ia], c[it], None, st, "", c[iy]))
        races.append(race(title, sx, dist, rows, notes=["Watch Athletics results page saved as HTML by hand"]))
    return races


def fam_racepro_html(path):
    """RacePro results page saved as HTML: table LAST NAME | FIRST NAME | BIB | TIME | DIST/CAT ('8K-M', '6K-F') |
    OA PL ('n/N' within the distance) | ... | TEAM. The site pages 30 records at a time ('Records 1 - 30 of N Total'):
    the page only holds the records shown; the note says how many."""
    s = _soup(path)
    tb = next(t for t in s.find_all("table") if "LAST NAME" in _cells(t.find("tr")))
    hdr = _cells(tb.find("tr"))
    ix = {k: hdr.index(k) for k in ("LAST NAME", "FIRST NAME", "BIB", "TIME", "DIST/CAT", "OA PL", "TEAM")}
    by = {}
    for tr in tb.find_all("tr")[1:]:
        c = _cells(tr)
        if len(c) < len(hdr):
            continue
        m = re.fullmatch(r"(\d+(?:\.\d+)?)K-([MF])", c[ix["DIST/CAT"]])
        if not m:
            continue
        pl = re.fullmatch(r"(\d+)/(\d+)", c[ix["OA PL"]])
        t = ptime(re.sub(r"^00:", "", c[ix["TIME"]]))
        nm = f"{c[ix['LAST NAME']].title()}, {c[ix['FIRST NAME']].title()}"
        r = row(int(pl.group(1)) if pl and t else None, nm, c[ix["TEAM"]], t, "FIN" if pl and t else "DNF", c[ix["BIB"]])
        by.setdefault((m.group(2), float(m.group(1))), []).append((r, int(pl.group(2)) if pl else None))
    shown = re.search(r"Records\s+(\d+)\s*-\s*(\d+)\s+of\s+(\d+)\s+Total", s.get_text(" "))
    races = []
    for (sx, dist), rs in by.items():
        n_tot = max((n for _, n in rs if n), default=None)
        notes = ["RacePro results page saved as HTML by hand; place = place within the distance ('OA PL')"]
        if n_tot and len(rs) < n_tot:
            notes.append(f"the saved page holds {len(rs)} of the {n_tot} finishers of this race (the site shows 30 "
                         f"records per page{'; page header: ' + re.sub(r'\s+', ' ', shown.group(0)) if shown else ''}); later finishers missing")
        races.append(race(f"RacePro {dist:g}K-{sx}", sx, dist, [r for r, _ in rs], notes=notes) | {"n_total": n_tot})
    return races


def fam_athleticnet_html(path, sex, dist):
    """athletic.net event page saved as HTML (reader saved_html.eng_athletic). The page's own title must name
    the expected race: a page saved before the event tab switched shows the other race (Warrior 2026)."""
    from pathlib import Path
    from xc_data.parse.formats.saved_html import eng_athletic
    want = "Womens" if sex == "F" else "Mens"
    r = eng_athletic(Path(path), {"sex": sex, "dist": dist})[0]
    if not re.search(rf"\b{want}\b", r["title"]):
        raise ValueError(f"{path}: page title {r['title'][:60]!r} is not the {want} race")
    rows = [row(x["place"], x["name"], x["team"], x["time_s"], x["status"] if x["time_s"] is not None else "DNF", "", x["yr"])
            for x in r["rows"]]
    notes = ["athletic.net results page saved as HTML by hand"] + [n for n in r["notes"] if not n.startswith("athletic.net results page")]
    return [race(r["title"].split(" - ")[1] if " - " in r["title"] else r["title"], sex, dist, rows, notes=notes)]
