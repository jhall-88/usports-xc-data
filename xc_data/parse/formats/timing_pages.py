"""Timing-company result pages and printouts (MeetPro, Race Day Timing, Jordan Fish, SportStats queries, Griak,
grid OCR of scanned sheets, ...): readers for the gap-fill files that xc_data/parse/route.py does not cover.
Used by part `gapfill_cw`. Reads local files and OCR caches only (data/raw/gapfill_cw/ocr/).
"""
import re
import sys
from pathlib import Path

from xc_data.parse.paths import ROOT as _PROJ, RAW_GAPFILL_CW as _RAW


def _P():
    from xc_data.parse import route
    return route


def eng_text(path, meet, cfg):
    """Hy-Tek / fixed-width text inside <pre> (or the page text) of an HTML page, or a .txt file."""
    P = _P()
    C = P.C
    if path.suffix.lower() == ".txt":
        lines = path.read_text(errors="replace").split("\n")
    else:
        lines = P.inline_lines(path)
    C.MERGE_GAP[0] = cfg.get("merge_gap", 1.5)
    races = C.parse_tables(C.text_words(lines))
    C.MERGE_GAP[0] = 4.5
    return races


def eng_pdfB(path, meet, cfg):
    return _P().eng_pdfB(path, meet["meet_id"])


def eng_col(path, meet, cfg):
    P = _P()
    P.C.MERGE_GAP[0] = cfg.get("merge_gap", 4.5)
    r = P.C.parse_tables(P.C.pdf_words(path))
    P.C.MERGE_GAP[0] = 4.5
    return r


def eng_meetpro(path, meet, cfg):
    return _P().eng_meetpro(path)


# ----------------------------------------------------------------------------- generic line engine
TIME = r"\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d{1,3})?"
YR = re.compile(r"^(FR|SO|JR|SR|GR|RS|R|[1-6]|5Y|Y[1-6]|E[1-6]|NA)$", re.I)
SEC = re.compile(r"(?i)\b(men|women|boys|girls|male|female|hommes|femmes)('?s)?\b")


def pdf_lines(path, columns=1, gap=4.0, ytol=2.5, xcrop=None, pages=None):
    """PDF text lines rebuilt from word boxes; a horizontal gap > `gap` pt between words becomes a tab (cell break).
    columns=2 reads the left half of every page, then the right half. xcrop=(x0_frac, x1_frac) keeps one band."""
    import pdfplumber
    out = []
    with pdfplumber.open(path) as pdf:
        for pi, pg in enumerate(pdf.pages):
            if pages and pi not in pages:
                continue
            W = pg.width
            bands = [(0, W)] if columns == 1 else [(0, W / 2), (W / 2, W)]
            if xcrop:
                bands = [(xcrop[0] * W, xcrop[1] * W)]
            words = pg.extract_words(keep_blank_chars=False, use_text_flow=False, x_tolerance=1.5)
            for x0, x1 in bands:
                ws = sorted([w for w in words if w["x0"] >= x0 - 0.5 and w["x0"] < x1], key=lambda w: (round(w["top"]), w["x0"]))
                lines = []
                for w in sorted(ws, key=lambda w: w["top"]):
                    if lines and abs(lines[-1][0] - w["top"]) <= ytol:
                        lines[-1][1].append(w)
                    else:
                        lines.append([w["top"], [w]])
                for _, lw in lines:
                    lw.sort(key=lambda w: w["x0"])
                    txt = lw[0]["text"]
                    for a, b in zip(lw, lw[1:]):
                        txt += ("\t" if b["x0"] - a["x1"] > gap else " ") + b["text"]
                    out.append(txt)
    return out


def page_lines(path, cfg=None):
    """Text lines of an html (table rows tab-joined, <pre> kept as is), txt or pdf file."""
    cfg = cfg or {}
    suf = path.suffix.lower()
    if suf == ".pdf":
        return pdf_lines(path, columns=cfg.get("columns", 1), gap=cfg.get("gap", 4.0), xcrop=cfg.get("xcrop"))
    raw = path.read_text(errors="replace")
    if suf == ".txt" or "<" not in raw[:2000]:
        return re.split(r"\r\n|\r|\n", raw)
    from bs4 import BeautifulSoup, NavigableString
    s = BeautifulSoup(raw, "lxml")
    for t in s(["script", "style", "noscript"]):
        t.decompose()
    for tr in s.find_all("tr"):
        if tr.find("tr") is not None:          # outer layout row: keep its inner rows as rows
            continue
        cells = [c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"])]
        tr.replace_with(NavigableString("\n" + "\t".join(cells) + "\n"))
    for br in s.find_all(["br", "p", "div", "h1", "h2", "h3", "h4", "li"]):
        br.insert_before(NavigableString("\n"))
    return re.split(r"\r\n|\r|\n", s.get_text())


def _ts(t):
    P = _P()
    return P.parse_time(P.C.norm_time(t.replace(",", ".")))


DOT_TIME = r"(?<![\d.:])\d{1,2}\.\d{2}(?![\d.:])"


def split_row(line, comma_first_words=1, dot_times=False, team_hint=None, order="last_first"):
    """-> dict(place, bib, name, team, yr, time) or None. dot_times: '25.44' means 25:44 (Hy-Tek mm.ss printouts).
    team_hint: regex of team names; when a single-space chunk holds name + team, the team is cut at the hint."""
    line = line.replace("\xa0", " ").rstrip()
    m = re.match(r"^\s*(\d{1,4})\.?\s+(.*)$", line)
    if not m:
        return None
    place, rest = int(m.group(1)), m.group(2)
    tm = list(re.finditer(TIME, rest))
    if not tm and dot_times:
        tm = list(re.finditer(DOT_TIME, rest))
        if tm:
            mm_, ss_ = tm[0].group(0).split(".")
            class _T:            # minimal match-like object
                def __init__(s, m, v): s._m, s._v = m, v
                def start(s): return s._m.start()
                def group(s, i=0): return s._v
            tm = [_T(tm[0], f"{int(mm_)}:{ss_}")]
    status = None
    if not tm:
        sm = re.search(r"\b(DNF|DNS|DQ|DSQ)\b", rest)
        if not sm:
            return None
        status, cut = sm.group(1).replace("DSQ", "DQ"), sm.start()
        time_s = None
    else:
        t0 = tm[0]
        cut, time_s = t0.start(), _ts(t0.group(0))
    body = rest[:cut].rstrip(" \t-")
    cells = [c.strip() for c in re.split(r"\t+|\s{2,}", body) if c.strip()]
    bib = yr = ""
    # drop numeric cells (team place / bib) and year cells
    keep = []
    for c in cells:
        if re.fullmatch(r"[-–]{1,2}|\d{1,5}", c):
            if not bib and re.fullmatch(r"\d{2,5}", c):
                bib = c
            continue
        if YR.match(c) and not yr:
            yr = c
            continue
        keep.append(c)
    if not keep:
        return None
    first = last = None
    if len(keep) >= 3 and not re.search(r",", keep[0]):          # Last | First | Team
        if order == "first_last":
            first, last = keep[0], keep[1]
        else:
            last, first = keep[0], keep[1]
        name, team = f"{first} {last}", " ".join(keep[2:])
    elif len(keep) >= 2:
        name, team = keep[0], " ".join(keep[1:])
    else:
        one = keep[0]
        hm = team_hint and re.search(team_hint, one)
        mm = None if hm else re.match(r"^([^,]+),\s*((?:\S+\s){%d}?\S+)\s+(.*)$" % (comma_first_words - 1), one)
        if hm and hm.start() > 0:
            name, team = one[:hm.start()].strip(), one[hm.start():].strip()
        elif mm:
            name, team = f"{mm.group(1)}, {mm.group(2)}", mm.group(3)
        else:
            name, team = one, ""
    # yr glued to end of name / start of team ('Smith, John SR')
    mm = re.match(r"^(.*?)\s+(FR|SO|JR|SR|GR)$", name)
    if mm and not yr:
        name, yr = mm.group(1), mm.group(2)
    mm = re.match(r"^(FR|SO|JR|SR|GR|[1-6])\s+(.*)$", team)
    if mm and not yr:
        yr, team = mm.group(1), mm.group(2)
    team = re.sub(r"^\d{1,2}\s+", "", team)                       # age column
    if not re.search(r"[A-Za-z]", name):
        return None
    d = dict(place=place, name=name.strip(), team=team.strip(), bib=bib, yr=yr, time_s=time_s,
             status=status or ("FIN" if time_s is not None else "DNF"))
    if first is not None:
        d["first"], d["last"] = first, last
    return d


def eng_lines(path, meet, cfg):
    """Sectioned text: a section title line (Men/Women ... no time) starts a race; rows = place ... time.
    cfg: section (regex a title must match), stop (regex ending a section, e.g. team scores),
    comma_first_words (words after 'Last,' that belong to the first name, default 1)."""
    P = _P()
    races, cur = [], None
    sec_re = re.compile(cfg.get("section", r"(?i)\b(men|women|boys|girls)('?s)?\b"))
    stop_re = re.compile(cfg.get("stop", r"(?i)team (scores|results|scoring)|^\s*place\s+team\b|top\s+\d+\s+(places|times)"))
    for line in page_lines(path, cfg):
        s = line.replace("\xa0", " ").strip()
        if not s:
            continue
        hdr = cfg.get("hdr") and re.search(cfg["hdr"], s)
        if hdr or (not re.search(TIME, s) and len(s) < 120 and sec_re.search(s) and not re.match(r"^\d", s)):
            cur = dict(title=s, sex=P.C.sex_from(s), dist_km=P.C.dist_km(s), rows=[], family="lines")
            races.append(cur)
            continue
        if stop_re.search(s) and not re.search(r"(?i)\bname\b", s):
            cur = None
            continue
        if cur is None:
            continue
        r = split_row(line, cfg.get("comma_first_words", 1), cfg.get("dot_times", False), cfg.get("team_hint"),
                      cfg.get("order", "last_first"))
        if r:
            cur["rows"].append(r)
    # continuation sections ('Results - Women ...' on the next page): merge when places carry on
    merged = []
    for r in races:
        if not r["rows"]:
            continue
        prev = merged[-1] if merged else None
        if (prev and prev["sex"] == r["sex"] and prev["rows"] and r["rows"][0]["place"] == prev["rows"][-1]["place"] + 1
                and (re.search(r"\.\.\.|cont", r["title"], re.I) or r["title"] == prev["title"] or not r.get("dist_km")
                     or r.get("dist_km") == prev.get("dist_km"))):
            prev["rows"] += r["rows"]
            prev["dist_km"] = prev["dist_km"] or r["dist_km"]
            continue
        merged.append(r)
    for r in merged:
        for x in r["rows"]:
            mm = re.match(r"^(\d{1,5})\s+(\D.*)$", x["name"])
            if mm:
                x["bib"], x["name"] = x["bib"] or mm.group(1), mm.group(2)
    return [r for r in merged if len(r["rows"]) >= cfg.get("min_rows", 3)]


MP_ROW = re.compile(r"(?:^|\t)(\d{1,4})[\t ]([^\t\d][^\t]*,[^\t]*)\t(?:(FR|SO|JR|SR|GR|RS|--|[1-6])\t)?([^\t]+)\t(\(?\d*\)?|-)\t?(" + TIME + r"|DNF|DNS|DQ)")
MP_SEC = re.compile(r"^(?:(?:Race|Event)\s*#?\d+\s*)?((?:MEN|WOMEN|Men|Women)[^\t]*?(?:•|Kilometers|\d\s?[kK]\b|\d,\d{3}|Meters)[^\t]*)")


def undouble(s):
    """'WWOOMMEENN' -> 'WOMEN' (MeetPro page headers printed 2-4 times over)."""
    out = []
    for tok in s.split(" "):
        for k in (4, 3, 2):
            if len(tok) >= k and len(tok) % k == 0 and all(tok[i] == tok[i + j] for i in range(0, len(tok), k) for j in range(k)):
                tok = tok[::k]
                break
        out.append(tok)
    return " ".join(out)


def eng_meetpro2(path, meet, cfg):
    """MeetPro 'OFFICIAL MEET REPORT' printouts (team scoring and individual columns side by side)."""
    P = _P()
    races, cur, raceno = [], None, None
    for line in pdf_lines(path, gap=cfg.get("gap", 4.0)):
        rm = re.match(r"^\s*Race\s*#\s*(\d+)", undouble(line.strip()))
        if rm:
            raceno = rm.group(1)
        m = MP_SEC.match(undouble(line.strip()))
        if m and not MP_ROW.search(line):
            t = m.group(1).strip()
            if cur is None or t != cur["title"]:
                cur = dict(title=t, sex=P.C.sex_from(t), dist_km=P.C.dist_km(t), rows=[], family="meetpro2",
                           label=f"race{raceno}" if raceno else None)
                races.append(cur)
            continue
        if cur is None:
            continue
        for mm in MP_ROW.finditer(line):
            pl, name, yr, team, _sc, tt = mm.groups()
            st = tt if tt in ("DNF", "DNS", "DQ") else None
            ts = None if st else _ts(tt)
            cur["rows"].append(dict(place=int(pl), name=name.strip(), team=team.strip(), yr=yr or "", bib="",
                                    time_s=ts, status=st or "FIN"))
    for r in races:
        seen = {}
        for x in r["rows"]:
            seen.setdefault((x["place"], x["name"]), x)
        r["rows"] = sorted(seen.values(), key=lambda x: x["place"])
    return [r for r in races if r["rows"]]


def _pdf_text_lines(path, meet_id=None):
    """Text lines of a PDF; image-only PDFs go through the shared macOS Vision OCR (one strip per line, cached)."""
    import pdfplumber
    with pdfplumber.open(path) as pdf:
        lines = [l for pg in pdf.pages for l in (pg.extract_text() or "").split("\n")]
    if sum(len(l) for l in lines) < 100 and meet_id:
        from xc_data.parse.formats import ocr_strips as O
        proj = Path(_PROJ)
        lines = [d["text"] for d in O.strip_lines(meet_id, str(path.relative_to(proj)))]
    return lines


def eng_paren(path, meet, cfg):
    """'First Last (TEAM) – 25:33' lists under section headings (Sask provincials 2014). Place = order in list."""
    P = _P()
    races, cur = [], None
    row = re.compile(r"^(.+?)\s*\(([^)]*)\)\s*[–—-]+\s*(" + TIME + r")\b")
    src = page_lines(path) if path.suffix.lower() in (".html", ".htm") else _pdf_text_lines(path, meet["meet_id"])
    for l in src:
        s = l.strip()
        m = row.match(s)
        if m and cur is not None:
            cur["rows"].append(dict(place=len(cur["rows"]) + 1, name=m.group(1).strip(), team=m.group(2).strip(),
                                    time_s=_ts(m.group(3)), status="FIN", bib="", yr=""))
        elif s and not re.search(TIME, s) and len(s) < 60:
            cur = dict(title=s, sex=P.C.sex_from(s), dist_km=None, rows=[], family="paren",
                       notes=["source lists names in finish order without place numbers; place = list order"])
            races.append(cur)
    return [r for r in races if r["rows"]]


def eng_sportstats_q(path, meet, cfg):
    """Sportstats Quebec printout: 'place time pace bib Last, First  cat/tot  sex/tot  category  club'."""
    P = _P()
    races, cur = [], None
    row = re.compile(r"^(\d+)\s+(" + TIME + r")\s+\S+\s+(\d+)\s+(.+?)\s+(\d+/\d+)\s+(\d+/\d+)\s+(\S+)\s*(.*)$")
    for l in _pdf_text_lines(path):
        s = l.strip()
        if re.search(r"(?i)\d+\s*KM\s+UNIVERSITAIRE", s) and "quipe" not in s:
            t = s
            if cur is None or cur["title"] != t:
                cur = dict(title=t, sex=None, dist_km=P.C.dist_km(t), rows=[], family="sportstats_q")
                races.append(cur)
            continue
        if re.search(r"(?i)par [ée]quipe|team|classement des [ée]quipes", s):
            cur = None
            continue
        m = row.match(s)
        if m and cur is not None:
            pl, tt, bib, name, _c, _s, cat, club = m.groups()
            cur["rows"].append(dict(place=int(pl), name=name.strip(), team=club.strip(), time_s=_ts(tt), status="FIN",
                                    bib=bib, yr=""))
            sx = cat[:1].upper()
            cur["sex"] = cur["sex"] or ({"F": "F", "M": "M", "H": "M"}.get(sx))
    out = []
    for r in races:
        seen = {}
        for x in r["rows"]:
            seen.setdefault(x["place"], x)
        r["rows"] = sorted(seen.values(), key=lambda x: x["place"])
        if r["rows"]:
            out.append(r)
    return out


def eng_jordanfish(path, meet, cfg):
    """Jordan Fish XC Open 2015 (ACAC Grand Prix #4): 'First LAST TEAM bib time place ...' under 'N km results'.
    Sex from distance (5 km = women, 8 km = men; per Running Room GP format, cfg sex_by_km)."""
    races, cur = [], None
    row = re.compile(r"^(.+?)\s+(\S+)\s+(\d+)\s+(\d{1,2}:\d{2})\s+(\d+)\b")
    sbk = cfg.get("sex_by_km", {})
    for l in _pdf_text_lines(path):
        s = l.strip()
        m = re.match(r"^(\d+)\s*km results", s, re.I)
        if m:
            km = float(m.group(1))
            cur = dict(title=s, sex=sbk.get(str(int(km))), dist_km=km, rows=[], family="jordanfish",
                       notes=[cfg.get("sex_note", "")]) if str(int(km)) in sbk else None
            if cur:
                races.append(cur)
            continue
        m = row.match(s)
        if m and cur is not None:
            name, team, bib, tt, pl = m.groups()
            cur["rows"].append(dict(place=int(pl), name=name, team=team, bib=bib, time_s=_ts(tt), status="FIN", yr=""))
    return [r for r in races if r["rows"]]


def eng_rdt(path, meet, cfg):
    """racedaytiming / Startline event pages: cells [race, place/total, time, bib, name (+city), division, '', div place].
    Sex from the division (SR-F, FEMALE, M-U20 ...). One race per sex; place = order within sex (overall place kept)."""
    P = _P()
    from bs4 import BeautifulSoup
    s = BeautifulSoup(path.read_text(errors="replace"), "lxml")
    by = {}
    title = ""
    n_home = 0
    for tr in s.find_all("tr"):
        cells = tr.find_all(["td", "th"])
        c = [x.get_text(" ", strip=True) for x in cells]
        if len(c) < 6 or not re.match(r"^\d+/\d+$", c[1]):
            continue
        # the name cell is '<a>Name</a> <i map-marker/> Hometown': the hometown is not part of the name
        # ('Declan White Langley Bc', 2016 BC champs). Keep the link text only; the hometown is dropped.
        a = cells[4].find("a")
        if a is not None and a.get_text(" ", strip=True):
            nm = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
            if nm != c[4]:
                n_home += 1
            c[4] = nm
        title = title or c[0]
        div = c[5].upper()
        sx = "F" if re.search(r"(^F|-F$|FEMALE|WOMEN|^W)", div) else ("M" if re.search(r"(^M|-M$|MALE|MEN)", div) else "")
        if not sx:
            sx = P.C.sex_from(c[0]) or P.C.sex_from(path.stem.replace("_20", " ")) or ""
        if not sx:
            continue
        tt = c[2]
        ts = _ts(tt) if re.search(TIME, tt) else None
        by.setdefault(sx, []).append(dict(place_overall=int(c[1].split("/")[0]), name=c[4], team="", bib=c[3],
                                          yr="", time_s=ts, status="FIN" if ts else "DNF"))
    races = []
    for sx, rows in by.items():
        rows.sort(key=lambda x: x["place_overall"])
        for i, x in enumerate(rows, 1):
            x["place"] = i
        dk = P.C.dist_km(title) or cfg.get("dist", {}).get(sx)
        races.append(dict(title=f"{title} [{sx}]", sex=sx, dist_km=dk, label=(f"{dk:g}k" if dk else None),
                          rows=rows, family="racedaytiming",
                          notes=["names only (no team column); place = order within sex (sex from the division column)"]
                          + ([f"hometown printed after the name dropped ({n_home} rows on this page, both sexes)"] if n_home else [])))
    return races


def full_page_ocr(path, meet_id):
    """Whole-page OCR word boxes (macOS Vision via xc_data/ocr/pdf_ocr), cached in RAW/ocr/<meet>__<file>.page.jsonl."""
    import json, subprocess, tempfile
    from xc_data.parse.formats import ocr_strips as O
    out = _RAW / "ocr" / f"{meet_id}__{path.stem}.page.jsonl"
    if not (out.exists() and out.stat().st_size > 0):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td) / "p.pdf"
            O.prep(path, tmp)
            res = subprocess.run([str(O.OCR_BIN), str(tmp), "1"], capture_output=True, text=True)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(res.stdout)
    return [json.loads(l) for l in out.read_text().splitlines() if l.strip()]


def eng_grid_ocr(path, meet, cfg):
    """Scanned ruled tables (Sask 2014 provincials): rows rebuilt from OCR word boxes by y; name = 'Last, First'
    fragment, club = fragment in the club band, time = time-like fragment. Place = row order (OCR'd place digits
    are unreliable). Section = an upper-case MALE/FEMALE/WOMEN/MEN heading."""
    P = _P()
    frs = full_page_ocr(path, meet["meet_id"])
    club_band = cfg.get("club_band", (0.38, 0.52))
    races, cur = [], None
    for page in sorted({f["page"] for f in frs}):
        fs = sorted([f for f in frs if f["page"] == page], key=lambda f: f["y"])
        rows = []
        for f in fs:
            if rows and abs(rows[-1][0] - f["y"]) < cfg.get("ytol", 0.008):
                rows[-1][1].append(f)
            else:
                rows.append([f["y"], [f]])
        for _, r in rows:
            r.sort(key=lambda f: f["x"])
            txt = " ".join(f["text"] for f in r)
            if re.fullmatch(r"[A-Z' ]*\b(MALE|FEMALE|WOMEN|MEN)\b[A-ZÙ ]*", txt.strip()):
                t = re.sub(r"[^A-Z ]", "", txt).strip()
                cur = dict(title=t, sex="F" if re.search(r"FEMALE|WOMEN", t) else "M", dist_km=None, rows=[],
                           family="grid_ocr", notes=["OCR of a scanned table; place = row order (printed place digits "
                                                     "OCR unreliably); times and names checked by eye on 3 rows"])
                races.append(cur)
                continue
            if cur is None:
                continue
            name = next((re.sub(r"^[\d|~\s\W]*", "", f["text"]) for f in r if "," in f["text"] and f["x"] < 0.3), None)
            tm = next((re.search(r"\d{1,2}[:.]\d{2}", f["text"]) for f in r if re.search(r"\d{1,2}[:.]\d{2}", f["text"])
                       and f["x"] > 0.5), None)
            club = " ".join(f["text"] for f in r if club_band[0] <= f["x"] <= club_band[1] and not re.search(r"\d", f["text"]))
            if not name or not tm:
                continue
            name = re.sub(r"\s*\d{4}.*$", "", name).strip(" |")
            cur["rows"].append(dict(place=len(cur["rows"]) + 1, name=name, team=club.strip(" |"),
                                    time_s=_ts(tm.group(0).replace(".", ":")), status="FIN", bib="", yr=""))
    return [r for r in races if r["rows"]]


def eng_griak(path, meet, cfg):
    """Roy Griak printouts (Hy-Tek-to-HTML-to-PDF): team-score blocks first, then the individual list headed
    'Place Tea No. Name Grade Team Rank 1k ... Time Pace'. Rows are tab-celled; when the name wraps onto the
    lines around the row (2012-14 files), the alphabetic lines before and after the row are joined as the name."""
    P = _P()
    L = pdf_lines(path)
    start = next((k for k, l in enumerate(L) if re.search(r"Place\tTea\tNo\.\tName", l)), None)
    if start is None:
        return []
    head = " ".join(L[:start])
    title = next((l for l in L[:start] if re.search(r"(?i)(men|women).*(division|maroon|gold)", l)), "")
    rows, pend, need_after = [], [], None
    for l in L[start + 1:]:
        c = [x.strip() for x in l.split("\t") if x.strip()]
        if re.match(r"^\d+$", c[0] if c else "") and len(c) >= 6 and re.search(r"\d+:\d{2}\.\d", l):
            pl = int(c[0])
            tt = [x for x in c if re.fullmatch(r"\d{1,2}:\d{2}\.\d", x)]
            i = 1
            if i < len(c) and re.fullmatch(r"\d+|-+", c[i]) and i + 1 < len(c) and re.fullmatch(r"\d{3,5}", c[i + 1]):
                i += 1                                     # team place
            bib = c[i] if re.fullmatch(r"\d{3,5}", c[i]) else ""
            i += 1 if bib else 0
            rest = c[i:]
            name = ""
            if rest and not YR.match(rest[0]) and re.search(r"[a-z]", rest[0]) and " " in rest[0]:
                name, rest = rest[0], rest[1:]
            yr = rest[0] if rest and YR.match(rest[0]) else ""
            if yr:
                rest = rest[1:]
            team = rest[0] if rest and not re.match(r"^\d", rest[0]) else ""
            x = dict(place=pl, name=name, team=team, bib=bib, yr=yr, time_s=_ts(tt[-1]) if tt else None, status="FIN")
            if not name:
                x["name"] = " ".join(pend)
                need_after = x
            rows.append(x)
            pend = []
            continue
        s = l.strip()
        if re.fullmatch(r"[A-Za-z'\-\. ]{2,40}", s) and not re.search(r"Griak|Invitational|Place", s):
            if need_after is not None:
                need_after["name"] = (need_after["name"] + " " + s).strip()
                need_after = None
            else:
                pend.append(s)
        else:
            need_after = None if need_after is not None and "file:" not in s else need_after
    return [dict(title=title, sex=P.C.sex_from(title), dist_km=P.C.dist_km(title) or P.C.dist_km(head), rows=rows,
                 family="griak")]


def eng_griak2(path, meet, cfg):
    """Roy Griak individual list read by column x-ranges from the header 'Place Tea No. Name Grade Team Rank ...'.
    Each row is anchored on its place number; words between the midpoints to the neighbouring rows are bucketed into
    the Name / Grade / Team columns, so names and teams that wrap onto 2-3 lines are joined."""
    import pdfplumber
    P = _P()
    rows, title, head = [], "", ""
    with pdfplumber.open(path) as pdf:
        cols = None
        for pg in pdf.pages:
            ws = pg.extract_words(x_tolerance=1.5)
            txt = pg.extract_text() or ""
            if not title:
                title = next((l for l in txt.split("\n") if re.search(r"(?i)(men|women).*(division|maroon|gold)", l)), "")
                head += txt[:400]
            hdr = [w for w in ws if w["text"] in ("Name", "Grade", "Team", "Rank", "Time", "Pace", "No.", "Place")]
            byname = {}
            for w in hdr:
                byname.setdefault(w["text"], w)
            if all(k in byname for k in ("Name", "Team", "Rank", "Place")):
                y_h = byname["Name"]["top"]
                cols = dict(place=(0, byname["Name"]["x0"] - 40), name=(byname["Name"]["x0"] - 2, (byname.get("Grade") or byname["Team"])["x0"] - 2),
                            grade=((byname.get("Grade") or byname["Team"])["x0"] - 2, byname["Team"]["x0"] - 2),
                            team=(byname["Team"]["x0"] - 2, byname["Rank"]["x0"] - 2), no=byname.get("No."))
                ws = [w for w in ws if w["top"] > y_h + 3]
            elif cols is None:
                continue
            # anchors: place numbers at the left edge whose line also carries a finish time
            lines = {}
            for w in ws:
                lines.setdefault(round(w["top"]), []).append(w)
            anchors = []
            for y, lw in sorted(lines.items()):
                lw.sort(key=lambda w: w["x0"])
                if re.fullmatch(r"\d{1,4}", lw[0]["text"]) and lw[0]["x0"] < cols["name"][0] - 30 and \
                        any(re.fullmatch(r"\d{1,2}:\d{2}\.\d", w["text"]) for w in lw):
                    anchors.append((y, lw))
            for k, (y, lw) in enumerate(anchors):
                lo = (anchors[k - 1][0] + y) / 2 if k else y - 12
                hi = (anchors[k + 1][0] + y) / 2 if k + 1 < len(anchors) else y + 12
                near = sorted([w for w in ws if lo < w["top"] <= hi], key=lambda w: (round(w["top"]), w["x0"]))
                pick = lambda c: " ".join(w["text"] for w in near if cols[c][0] <= w["x0"] < cols[c][1])
                times = [w["text"] for w in lw if re.fullmatch(r"\d{1,2}:\d{2}\.\d", w["text"])]
                bib = next((w["text"] for w in lw if re.fullmatch(r"\d{3,5}", w["text"]) and w["x0"] < cols["name"][0]), "")
                team = re.sub(r"\s*\b\d[\d:.]*\b", "", pick("team")).strip()
                rows.append(dict(place=int(lw[0]["text"]), name=pick("name"), team=team, yr=pick("grade"),
                                 bib=bib, time_s=_ts(times[-1]), status="FIN"))
    return [dict(title=title, sex=P.C.sex_from(title), dist_km=P.C.dist_km(title) or P.C.dist_km(head), rows=rows,
                 family="griak_columns")] if rows else []


def ocr_page_binarized(path, page_index, meet_id, scale=6, thresh=150, box=(0, 0, 1, 1)):
    """Render one page at high scale, binarize (the 2011 Plaines PDF has grey anti-aliased text Vision misreads),
    OCR with xc_data/ocr/pdf_ocr. Cached in RAW/ocr/<meet>__<file>.p<N>.bin.jsonl. Coordinates are page fractions."""
    import json, subprocess, tempfile
    import pypdfium2
    from xc_data.parse.formats import ocr_strips as O
    tag = "" if tuple(box) == (0, 0, 1, 1) else "_" + "_".join(f"{b:g}" for b in box)
    out = _RAW / "ocr" / f"{meet_id}__{path.stem}.p{page_index + 1}{tag}.bin.jsonl"
    if not (out.exists() and out.stat().st_size > 0):
        im = pypdfium2.PdfDocument(str(path))[page_index].render(scale=scale).to_pil().convert("L")
        W, H = im.size
        im = im.crop((int(box[0] * W), int(box[1] * H), int(box[2] * W), int(box[3] * H)))
        im = im.point(lambda v: 255 if v > thresh else 0).resize((im.width * 2, im.height * 2))
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td) / "p.pdf"
            im.convert("RGB").save(tmp, resolution=300)
            res = subprocess.run([str(O.OCR_BIN), str(tmp), "1"], capture_output=True, text=True)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(res.stdout)
    recs = [json.loads(l) for l in out.read_text().splitlines() if l.strip()]
    for r in recs:                                   # back to page fractions
        r["x"] = box[0] + r["x"] * (box[2] - box[0])
        r["y"] = box[1] + r["y"] * (box[3] - box[1])
        r["h"] = r["h"] * (box[3] - box[1])
        r["w"] = r["w"] * (box[2] - box[0])
    return recs


def eng_plaines2011w(path, meet, cfg):
    """2011 Cross-country des Plaines, page 2: UNIVERSITAIRE 4KM (women). Columns by the header cells
    Rang / Nom (first, last) / Ville (university) / No / Sexe / Temps officiel."""
    P = _P()
    pg = cfg.get("page", 2) - 1
    # names only OCR well from a crop of the left half; times/bibs from the whole page
    recs = []
    for (x0_, x1_) in ((0, 0.45), (0.45, 1.0)):
        side = []
        for (y0_, y1_) in cfg.get("bands", [(0.18, 0.6), (0.58, 1.0)]):
            part = ocr_page_binarized(path, pg, meet["meet_id"], box=(x0_, y0_, x1_, y1_))
            lo = side and max(r["y"] for r in side)
            side += [r for r in part if not lo or r["y"] > lo + 0.004]
        recs += side
    hdr = {}
    for r in recs:
        t = r["text"].strip().lower()
        if t in ("rang", "nom", "ville", "no", "sexe") and t not in hdr and 0.18 < r["y"] < 0.3:
            hdr[t] = r
    if "nom" not in hdr or "ville" not in hdr:
        return []
    y0 = hdr["nom"]["y"] + 0.005
    rows = []
    for r in sorted([r for r in recs if r["y"] > y0], key=lambda r: r["y"] + r["h"] / 2):
        yc = r["y"] + r["h"] / 2
        if rows and abs(rows[-1][0] - yc) < 0.0045:
            rows[-1][1].append(r)
        else:
            rows.append([yc, [r]])
    nom, ville = hdr["nom"]["x"], hdr["ville"]["x"]
    no_x = hdr.get("no", {}).get("x", ville + 0.25)
    out = []
    for _, cs in rows:
        cs.sort(key=lambda r: r["x"])
        rang = [c["text"] for c in cs if c["x"] < nom - 0.03 and re.fullmatch(r"\d{1,3}", c["text"].strip())]
        names = [c["text"] for c in cs if nom - 0.03 <= c["x"] < ville - 0.02]
        club = [c["text"] for c in cs if ville - 0.02 <= c["x"] < no_x - 0.02]
        tt = [m.group(0) for c in cs if c["x"] > 0.55 for m in [re.search(r"\d{1,2}:\d{2}", c["text"].replace(" ", ""))] if m]
        if not names or not tt:
            continue
        first = names[0]
        last = " ".join(names[1:])
        out.append(dict(place=int(rang[0]) if rang else None, name=f"{first} {last}".strip(), first=first, last=last,
                        team=" ".join(club), time_s=_ts(tt[0]), status="FIN", bib="", yr=""))
    prev = 0
    inferred = 0
    for x in out:
        if x["place"] is None or x["place"] <= prev:
            x["place"], inferred = prev + 1, inferred + 1
        prev = x["place"]
    notes = ["OCR (macOS Vision) of page 2 rendered at 6x and binarized; the PDF text layer is unreadable glyphs; "
             "header: CROSS COUNTRY DES PLAINES - ROUGE ET OR INVITATION - UNIVERSITAIRE 4KM, 8 OCTOBRE 2011"]
    if inferred:
        notes.append(f"{inferred} rows had no readable rank cell; place = previous + 1 (list is in finish order)")
    return [dict(title="UNIVERSITAIRE 4KM (page 2)", sex="F", dist_km=4.0, rows=out, family="plaines2011w_ocr", notes=notes)]


def eng_ocr_meetpro(path, meet, cfg):
    """Image-only MeetPro 'OFFICIAL MEET REPORT' (BC XC 2022 Senior/Masters 8 km): whole-page OCR, rows rebuilt by y,
    'place Last, First | bib Team | score | time' parsed by regex; race = the 'WOMEN/MEN • N Kilometers' heading."""
    P = _P()
    frs = full_page_ocr(path, meet["meet_id"])
    races, cur = [], None
    rx = re.compile(r"^(\d{1,4})\s+([^|]+?,[^|]+?)\s*\|\s*(\d{1,5})\s+([^|]*?)\s*(?:\|[^|]*)*?\|?\s*(\d{1,2}:\d{2}[.:]\d{1,2})\s*$")
    for page in sorted({f["page"] for f in frs}):
        fs = sorted([f for f in frs if f["page"] == page], key=lambda f: f["y"])
        rows = []
        for f in fs:
            if rows and abs(rows[-1][0] - f["y"]) < 0.005:
                rows[-1][1].append(f)
            else:
                rows.append([f["y"], [f]])
        for _, r in rows:
            txt = " | ".join(x["text"] for x in sorted(r, key=lambda f: f["x"]))
            m = re.search(r"\b(WOMEN|MEN)\b\s*•?\s*(\d+)\s*Kilomet", txt)
            if m:
                t = f"{m.group(1)} {m.group(2)} km"
                if cur is None or cur["title"] != t:
                    cur = dict(title=t, sex="F" if m.group(1) == "WOMEN" else "M", dist_km=float(m.group(2)), rows=[],
                               family="ocr_meetpro", notes=["OCR (macOS Vision) of an image-only MeetPro printout"])
                    races.append(cur)
                continue
            mm = re.match(r"^(\d{1,4})\s+([^|]+?,[^|]+?)\s*\|(.*)$", txt)
            if mm and cur is not None:
                pl, name, rest = mm.groups()
                tts = re.findall(r"\d{1,2}:\d{2}[.:]\d{1,2}", rest)
                if not tts:
                    continue
                segs = [x.strip() for x in rest.split("|")]
                bib = ""
                team = ""
                for sg in segs:
                    b = re.match(r"^(\d{1,5})\s*(.*)$", sg)
                    if b and not bib and not re.search(r":", sg):
                        bib, sg = b.group(1), b.group(2)
                    if re.search(r"[A-Za-z]{2}", sg) and not re.search(r"\d:\d", sg):
                        team = sg
                        break
                tt = tts[-1]
                tt = tt[:-3] + "." + tt[-2:] if tt.count(":") == 2 else tt
                cur["rows"].append(dict(place=int(pl), name=name.strip(), team=team, bib=bib,
                                        time_s=_ts(tt), status="FIN", yr=""))
    for r in races:
        seen = {}
        for x in r["rows"]:
            seen.setdefault(x["place"], x)
        r["rows"] = sorted(seen.values(), key=lambda x: x["place"])
    return [r for r in races if r["rows"]]
