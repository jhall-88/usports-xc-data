"""Route one result file to its format reader, then finish each race: team mapping (with the block's proposed
aliases), place/time checks, and the results file. Written for the 2021-23 block and shared by three parts:
`test_2021_2023` (xc_data/parse/parts/test_2021_2023.py, which holds the per-meet config), `gapfill_cw` and
`manual_r2` (they point RES at their own folders).

Readers used: pdf_columns (header-column PDFs, fixed-width text), pdf_layout (Time Score & More 'rbd' printouts and
the RSEQ/Athletisme Quebec 'Position Equipe Dossard' sheets), html tables, word_layout / saved_pages (pages
saved by hand in a browser), and the strip-OCR Atlantic Chip / Hy-Tek line parsers for scanned PDFs. Reads only the raw cache.
"""
from __future__ import annotations

import csv, io, json, re, shutil
from collections import Counter, defaultdict
from pathlib import Path

import pandas as pd
from bs4 import BeautifulSoup

from xc_data.parse.paths import ROOT as PROJ, RAW_2021_2023 as RAW, OUT_2021_2023 as OUT, OCR_BIN
from xc_data.parse.formats import pdf_columns as C
from xc_data.parse.formats import pdf_layout as FAM
from xc_data.parse.formats.pdf_layout_common import split_name, YOUTH_RE, parse_time, dist_from
from xc_data.teams import resolve_team, normalise_team
from xc_data.parse.formats.ocr_strips import strip_lines, is_scanned

RES = OUT / "results_parts"
ATL_PROV = re.compile(r",\s*(NS|NB|PE|PEI|NL|Nova Scotia|New Brunswick|Newfoundland.*|Prince Edward.*)$", re.I)


def _fam_modules():
    from xc_data.parse.formats import word_layout, saved_pages
    return word_layout, saved_pages


def eng_manual(f):
    fam, fm = _fam_modules()
    path = str(PROJ / f["local_path"])
    key, kw = f["fam"]
    if key == "sms":
        races = fam.fam_sms_report(path)
    elif key == "webscorer_pdf":
        races = fm.fam_webscorer_pdf(path, kw["sex"], kw["dist"])
    elif key == "tfrrs":
        races = fm.fam_tfrrs(path)
    elif key == "startline_event":
        races = fm.fam_startline_event(path, kw["dist"])
    else:
        raise ValueError(key)
    for r in races:
        if r.get("dist_km") is None:
            m = re.search(r"(\d+(?:\.\d+)?)\s*km\b", r.get("title") or "", re.I)
            m2 = re.search(r"\b(\d{4,5})\s*m\b", r.get("title") or "")
            if m:
                r["dist_km"] = float(m.group(1))
                r.setdefault("notes", []).append("distance read from the race title")
            elif m2:
                r["dist_km"] = int(m2.group(1)) / 1000
                r.setdefault("notes", []).append("distance read from the race title")
        for x in r["rows"]:
            if kw.get("team_fix") and x.get("team") in kw["team_fix"]:
                x["team"] = kw["team_fix"][x["team"]]
        if key == "sms":
            for x in r["rows"]:
                m = re.match(r"^(.*?)\s+(NA|R\d?|E\d)$", x.get("first") or "")
                if m:                       # class tag printed after the first name ('Jenna NA', 'Ella R2')
                    x["first"], x["yr"] = m.group(1), x.get("yr") or m.group(2)
        r["family"] = "manual_" + key
    return races


# ----------------------------------------------------------------------------- engines


def eng_col_pdf(path):
    C.MERGE_GAP[0] = 4.5
    return C.parse_tables(C.pdf_words(path))


def eng_pdfB(path, meet_id):
    plain, lay = [], []
    import pdfplumber
    with pdfplumber.open(path) as pdf:
        for i, pg in enumerate(pdf.pages):
            if i > 40:
                break             # the 2022 RSEQ women's file has 18,080 pages, all blank after page 3
            plain.append(pg.extract_text() or "")
            lay.append(pg.extract_text(layout=True) or "")
    fam, races, skipped = FAM.parse_file(meet_id, path.name, plain, lay)
    for r in races:
        r["family"] = fam
    return races


def inline_lines(path):
    s = BeautifulSoup(path.read_text(errors="replace"), "lxml")
    m = s.find("main") or s
    pres = m.find_all("pre")
    if pres:
        return "\n".join(p.get_text() for p in pres).split("\n")
    return m.get_text("\n").split("\n")


def eng_text(path):
    C.MERGE_GAP[0] = 1.5
    races = C.parse_tables(C.text_words(inline_lines(path)))
    C.MERGE_GAP[0] = 4.5
    return races


def _cells(tr):
    return [c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]


def eng_html_tables(path):
    """Every <table> whose header names place + name + time; title = nearest title-like text before the table.
    A 'Sexe' / 'Gender' column splits a mixed table into one race per sex."""
    s = BeautifulSoup(path.read_text(errors="replace"), "lxml")
    races = []
    for tb in s.find_all("table"):
        trs = tb.find_all("tr")
        hdr_i, cols = None, None
        thead = tb.find("thead")
        cand = [(i, _cells(tr)) for i, tr in enumerate(trs[:4])]
        if thead is not None and not thead.find("tr"):
            cand.insert(0, (-1, [c.get_text(" ", strip=True) for c in thead.find_all(["th", "td"])]))
        for i, cells in cand:
            f = [C.field_of(c) if c else None for c in cells]
            f = ["name" if c.lower() in ("racer name", "athlete name") else x for c, x in zip(cells, f)]
            f = ["sex" if c.lower() in ("sexe", "gender", "sex") else x for c, x in zip(cells, f)]
            f = ["event" if c.lower() == "event" else ("division" if c.lower() == "division" else x) for c, x in zip(cells, f)]
            if "first" in f and "name" in f and "last" not in f:
                f = ["last" if x == "name" else x for x in f]           # Prenom | Nom
            if cells[:1] == ["Athlete"]:                               # Swan Racing: 'Athlete' spans place + name
                f = ["place", "name"] + f[1:]
            if "place" in f and ("name" in f or "last" in f) and "time" in f:
                hdr_i, cols = i, f
                break
        if cols is None:
            continue
        title = ""
        prev = tb
        for _ in range(600):
            prev = prev.find_previous(string=True)
            if prev is None:
                break
            t = prev.strip()
            if t and len(t) < 120 and C.looks_like_title(t) and not re.search(r"\d:\d\d", t):
                title = t
                break
        by_sex = {}
        for tr in trs[hdr_i + 1:]:
            cells = _cells(tr)
            if len(cells) < len(cols) - 2:
                continue
            rec = {}
            for f, v in zip(cols, cells):
                if f and v and f not in rec:
                    rec[f] = v
            pl = re.sub(r"[^\d/]", "", rec.get("place", "")).split("/")[0]
            tm = rec.get("time", "")
            tt = re.findall(r"\d{1,2}(?::\d{2}){1,2}(?::\d{3}|\.\d+)?", tm)
            st = next((C.STATUS_WORDS[t.upper()] for t in (tm + " " + rec.get("place", "")).split()
                       if t.upper() in C.STATUS_WORDS), None)
            name = rec.get("name") or (rec.get("first", "") + " " + rec.get("last", "")).strip()
            if not name or not (pl.isdigit() or st):
                continue
            ts = parse_time(C.norm_time(tt[0])) if tt else None
            row = dict(place=int(pl) if pl.isdigit() else None, name=name, team=rec.get("team", ""),
                       bib=rec.get("bib", ""), yr=rec.get("year", ""), time_s=ts,
                       status="FIN" if ts is not None and not st else (st or "DNF"))
            if rec.get("first") or rec.get("last"):
                row["first"], row["last"] = rec.get("first", ""), rec.get("last", "")
            sx = (rec.get("sex") or "").strip().upper()[:1]
            if not sx and re.match(r"^[MFW]-", rec.get("division", "")):
                sx = rec["division"][0]                      # racedaytiming 'M-SEN' / 'F-U20'
            if rec.get("event") and not title.startswith(rec["event"]):
                title = rec["event"]
            sx = {"F": "F", "M": "M", "H": "M", "W": "F"}.get(sx, "")
            by_sex.setdefault(sx, []).append(row)
        for sx, rows in by_sex.items():
            r = dict(title=title, sex=sx or C.sex_from(title), dist_km=C.dist_km(title), rows=rows)
            if sx:
                r["title"] = f"{title} [{sx} rows of a mixed table; place = order within sex]"
                for i, x in enumerate(rows, 1):
                    x["place_overall"], x["place"] = x["place"], i
            races.append(r)
    return races


def eng_twu2021(path):
    """TWU Spartan Open 2021 (Trackie page): one table, section rows 'Women's HS 4km | BIB # | Placing | Time',
    data rows 'school | name | bib | place | time'."""
    s = BeautifulSoup(path.read_text(errors="replace"), "lxml")
    races, cur = [], None
    for tr in s.find_all("tr"):
        c = _cells(tr)
        if any(x.lower() == "placing" for x in c):
            cur = dict(title=c[0], sex=C.sex_from(c[0]), dist_km=C.dist_km(c[0]), rows=[], family="html_twu")
            races.append(cur)
            continue
        if cur is None or len(c) < 5 or not (c[1] or re.fullmatch(r"\d+", c[3])):
            continue                     # rows with a place but a blank name are kept (one in the men's 8 km)
        pl = re.sub(r"\D", "", c[3])
        tt = C.norm_time(c[4]) if re.search(r"\d", c[4]) else ""
        ts = parse_time(tt) if tt else None
        stw = (c[3] if not pl else c[4]).strip().upper()
        cur["rows"].append(dict(place=int(pl) if pl and ts is not None else None, name=c[1], team=c[0], bib=c[2], yr="",
                                time_s=ts, status="FIN" if ts is not None else C.STATUS_WORDS.get(stw, "DNF")))
    return races


MP_ROW = re.compile(r"^(?:.*\s)?(?P<pl>\d{1,4})\s+(?P<name>[^\d()]+?)\s+(?P<yr>E\d|R|FR|SO|JR|SR|GR|[1-6])\s+(?P<bib>\d{1,5})\s+"
                    r"(?P<team>[^:]+?)\s+(?P<score>\(?\d{1,4}\)?|-{1,3})\s+(?P<time>\d{1,2}:\d{2}(?::\d{2})?\.\d)(?:\s+(?:[\d:.]+|-{2,3}))*(?:\s+[A-Z][A-Z' -]+,.*)?\s*$")
MP_ROW_NOYR = re.compile(r"^(?:.*\s)?(?P<pl>\d{1,4})\s+(?P<name>[^\d()]+?)\s+(?P<bib>\d{1,5})\s+"
                         r"(?P<team>[^:]+?)\s+(?P<score>\(?\d{1,4}\)?|-{1,3})\s+(?P<time>\d{1,2}:\d{2}(?::\d{2})?\.\d)(?:\s+(?:[\d:.]+|-{2,3}))*(?:\s+[A-Z][A-Z' -]+,.*)?\s*$")
MP_TITLE = re.compile(r"^\s*(?P<t>(Women|Men|WOMEN|MEN|Girls|Boys|Open|Mixed)\b.*?(\d+(?:\.\d+)?\s?(?:km|k|K|KM|Kilometers|Miles?|M)\b.*)?)\s*$")


def eng_meetpro(path):
    """DirectAthletics MeetPro 'OFFICIAL MEET REPORT' (SportMadeSimple / Vigars timing): Race #n blocks,
    'place NAME, First YR # Team Score Time ...' rows (YR may be absent). Team-score columns to the left are ignored."""
    import pdfplumber
    races, cur, race_no = [], None, None
    with pdfplumber.open(path) as pdf:
        for pg in pdf.pages:
            pg = pg.dedupe_chars()
            full = (pg.extract_text() or "").split("\n")
            # two-column first pages (team summary left, individual results right): rows come from the right column
            ws = pg.extract_words()
            ind = [w for i, w in enumerate(ws[:-1]) if w["text"] == "INDIVIDUAL" and ws[i + 1]["text"].startswith("RESULTS")]
            lines = full
            if ind and ind[0]["x0"] > pg.width * 0.3:
                right = pg.crop((ind[0]["x0"] - 3, ind[0]["top"] - 2, pg.width, pg.height))
                head = [l for l in full if not re.search(r"\d:\d\d\.\d", l)]
                lines = head + (right.extract_text() or "").split("\n")
            segs = []
            for ln in lines:
                # two-column continuation pages: 'row ... 30:54.6 100Chloe Vincent ... 32:13.9' -> two rows
                for sg in re.split(r"(?<=\d:\d\d\.\d)\s*(?=\d{1,4}\s*[A-Za-zÀ-ÿ'])", ln):
                    segs.append(re.sub(r"^(\s*\d{1,4})(?=[A-Za-zÀ-ÿ'])", r"\1 ", sg))
            for ln in segs:
                t = ln.strip()
                m = re.match(r"^Race #(\d+)", t)
                if m:
                    race_no = m.group(1)
                    continue
                if race_no and re.match(r"^(Women|Men|WOMEN|MEN|Girls|Boys|Open|Mixed|MEN &|Masters)", t) and not re.search(r"\d:\d\d\.\d", t):
                    if re.search(r"\)\s+-\s+\S|Final Results$", t) and "•" in t:
                        cur = None          # per-team result sheets at the end of a meet report: skip
                        continue
                    key = (race_no, t)
                    if cur is None or cur["key"] != key:
                        if not (cur is not None and cur["key"][0] == race_no and cur["title"] == t):
                            cur = dict(key=key, title=t, sex=C.sex_from(t), dist_km=C.dist_km(t), rows=[], family="meetpro")
                            races.append(cur)
                    continue
                if cur is None or re.search(r"TEAM SCORING|Final Standings", t) and not re.search(r"\d:\d\d\.\d", t):
                    continue
                m = MP_ROW.match(t) or MP_ROW_NOYR.match(t)
                if m:
                    pl = int(m.group("pl"))
                    if any(x["place"] == pl for x in cur["rows"]):
                        continue
                    cur["rows"].append(dict(place=pl, name=m.group("name").strip(), team=m.group("team").strip(),
                                            bib=m.group("bib"), yr=(m.groupdict().get("yr") or ""),
                                            time_s=parse_time(m.group("time")), status="FIN"))
                else:
                    m2 = re.match(r"^(DNF|DNS|DQ)\s+(?P<name>[^\d]+?)\s+(?:(E\d|R|FR|SO|JR|SR)\s+)?(?P<bib>\d{1,5})\s+(?P<team>.+?)\s*$", t)
                    if m2:
                        cur["rows"].append(dict(place=None, name=m2.group("name"), team=m2.group("team"), bib=m2.group("bib"),
                                                yr="", time_s=None, status=m2.group(1)))
    # one race can be printed in several blocks (page continuations): merge same title
    out = {}
    for r in races:
        k = r["title"]
        if k in out:
            seen = {x["place"] for x in out[k]["rows"]}
            out[k]["rows"] += [x for x in r["rows"] if x["place"] not in seen or x["place"] is None]
        else:
            out[k] = r
    res = list(out.values())
    for r in res:
        r["rows"].sort(key=lambda x: (x["place"] is None, x["place"] or 0))
    return [r for r in res if r["rows"]]


# ---- one-off line formats: (row regex, title regex) per meet; name before / team after the time
REGEX_FMT = {
    "2021-invitation-vert-et-or": (r"^(?P<pl>\d+)\s+(?P<bib>\d+)\s+(?P<name>.+?)\s+(?P<time>\d\d:\d\d:\d\d:\d{2,3})\s*(?P<team>.*)$",
                                   r"Invitation Vert.*\d+\s*km"),
    "2023-invitation-rouge-et-or-xc": (r"^(?P<pl>\d+)\s+(?P<time>\d\d:\d\d:\d\d\.\d)\s+\d\d:\d\d\s+(?P<bib>\d+)\s+(?P<name>.+?)\s+"
                                       r"\d+/\d+\s+\d+/\d+\s+(?P<team>\S+)\s*$", r"^\d+\s?km (f[ée]minin|masculin)"),
    "2023-bc-cross-country-championships": (r"^(?P<pl>\d+),\s*(?P<time>\d{1,2}:\d{2}(?::\d{2})?\.\d)\s+(?P<last>[^,]+),\s*(?P<rest>.+?)(?:\s+(?P<yr>\d{1,2}))?\s*$",
                                            r"^(Senior|U\d\d|Masters|Boys|Girls).*\d{3,5}\s?m$|^(Boys|Girls)$"),
}


def eng_regex(path, mid, meet):
    import pdfplumber
    row_re, title_re = (re.compile(x) for x in REGEX_FMT[mid])
    races, cur = [], None
    region = "ATL" if ATL_PROV.search(meet["location"] or "") else ""
    with pdfplumber.open(path) as pdf:
        for pg in pdf.pages:
            for ln in (pg.extract_text() or "").split("\n"):
                t = ln.strip()
                if title_re.search(t) and not row_re.match(t):
                    if re.fullmatch(r"(Boys|Girls)", t) and cur is not None:
                        base = cur["title"].split(" / ")[0]
                        t = f"{base} / {t}"
                    cur = dict(title=t, sex=C.sex_from(t), dist_km=C.dist_km(t), rows=[], family="regex")
                    races.append(cur)
                    continue
                m = row_re.match(t)
                if not m or cur is None:
                    continue
                g = m.groupdict()
                if g.get("last") is not None:
                    first, team = split_name_team(g["rest"], mid[5:], meet["meet_type"], region)
                    if first == g["rest"]:
                        first, team = g["rest"].split(" ", 1) if " " in g["rest"] else (g["rest"], "")
                    name = f"{g['last']}, {first}"
                else:
                    name, team = g["name"], g.get("team") or ""
                tm = C.norm_time(g["time"])
                cur["rows"].append(dict(place=int(g["pl"]), name=name.strip(), team=team.strip(), bib=g.get("bib") or "",
                                        yr=g.get("yr") or "", time_s=parse_time(tm), status="FIN"))
    out = {}
    for r in races:                     # same title on several pages
        if r["title"] in out:
            out[r["title"]]["rows"] += r["rows"]
        else:
            out[r["title"]] = r
    return [r for r in out.values() if r["rows"]]


def eng_webscorer(path):
    """Webscorer PDF (Sled Dog 2021): 'place bib First Last age sex Show time diff' with the affiliation on the next line.
    Only the main 'Race results' tables (with lap times) are read; the per-team points tables are skipped."""
    import pdfplumber
    races, cur, last = [], None, None
    with pdfplumber.open(path) as pdf:
        lines = [l.strip() for pg in pdf.pages for l in (pg.extract_text() or "").split("\n")]
    title = ""
    for t in lines:
        if re.match(r"^\d{4} .*- (Women|Men)\b", t):
            title = t
            continue
        if t.startswith("Distance:"):
            dk = C.dist_km(t)
        if t.startswith("Place Bib Racer name Age"):
            cur = dict(title=title, sex=C.sex_from(title), dist_km=dk, rows=[], family="webscorer")
            races.append(cur)
            continue
        if t.startswith("Place Bib Racer name Points") or t.startswith("Place Team name"):
            cur = None
            continue
        if cur is None:
            continue
        m = re.match(r"^(?P<pl>\d+|DNF|DNS|DQ)\s+(?P<bib>\d+)\s+(?P<name>.+?)\s+(?P<age>\d{1,2})?\s*(?P<sx>[MF])\s+Show\s+(?P<time>[\d:.]+|DNF|DNS|-)", t)
        if m:
            st = "FIN" if m.group("pl").isdigit() else m.group("pl")
            last = dict(place=int(m.group("pl")) if st == "FIN" else None, name=m.group("name"), team="",
                        bib=m.group("bib"), yr="", time_s=parse_time(m.group("time")) if st == "FIN" else None, status=st)
            cur["rows"].append(last)
            continue
        if last is not None and not last["team"] and not re.search(r"Show all|Affiliation|Page|webscorer", t, re.I):
            last["team"] = t
    return [r for r in races if r["rows"]]


def eng_docx_tt(path):
    """Bisons time-trial .docx (2022-23): 'WOMEN (4.2km)' headings, then 'NameTeamTime' paragraphs (runs not separated);
    team is one of the words used on these sheets. Place = order listed (sheets are in time order)."""
    import zipfile
    xml = zipfile.ZipFile(path).read("word/document.xml").decode("utf-8", "replace")
    paras = [re.sub(r"<[^>]+>", "", p).strip() for p in re.split(r"</w:p>", xml)]
    races, cur = [], None
    for t in paras:
        if not t:
            continue
        if re.match(r"^(WOMEN|MEN)\b", t):
            cur = dict(title=t, sex="F" if t.startswith("WOMEN") else "M", dist_km=C.dist_km(t), rows=[], family="docx")
            races.append(cur)
            continue
        m = re.match(r"^(?P<name>.+?)(?P<team>U of M|Friend|Alumni|Unattached)?\s*(?P<time>\d{1,2}:\d{2}(?:\.\d+)?)$", t)
        if cur is None or not m:
            continue
        cur["rows"].append(dict(place=len(cur["rows"]) + 1, name=m.group("name").strip(), team=m.group("team") or "",
                                bib="", yr="", time_s=parse_time(m.group("time")), status="FIN"))
    for r in races:
        r["notes"] = ["place = order listed in the .docx (time order)"]
    return races


# ---- column-by-column OCR (curled / skewed scans where text lines are not straight across the page)
COLUMN_OCR = {
    # meet_id: column x-ranges as page fractions, y range, and the row pattern of each column
    "2023-stfx-invitational-8k": dict(cols={"name": (0.06, 0.36), "team": (0.36, 0.55), "time": (0.53, 0.66)}, y=(0.17, 0.97),
        teams=["St. F X", "St. Mary's", "Dalhousie Tigers", "UPEI Panthers", "Moncton Aigles Bleu", "UNB Reds", "Acadia",
               "Citadel High", "Athletics East", "Memorial Sea-Hawks", "Mount Allison", "Cape Breton", "Unattached"]),
    # phone photo: column bands come from the header words found by a full-page OCR of the original file
    "2023-emu-fall-classic": dict(header_mode=True, teams=None),
}


def _ocr_column(src, pi, box, out, binarize=True):
    """Render one page column at 5x, threshold, OCR it (cache-first). Returns fragments sorted by y."""
    import subprocess, tempfile, pypdfium2
    if not (out.exists() and out.stat().st_size > 0):
        d = pypdfium2.PdfDocument(str(src))
        im = d[pi].render(scale=5).to_pil().convert("L")
        w, h = im.size
        c = im.crop((int(box[0] * w), int(box[1] * h), int(box[2] * w), int(box[3] * h)))
        c = (c.point(lambda v: 255 if v > 150 else 0) if binarize else c).convert("RGB")
        with tempfile.TemporaryDirectory() as td:
            tp = Path(td) / "col.pdf"
            c.save(tp, resolution=300)
            res = subprocess.run([str(OCR_BIN), str(tp), "1"], capture_output=True, text=True)
        out.write_text(res.stdout)
    fr = [json.loads(l) for l in out.read_text().splitlines() if l.strip()]
    return sorted(fr, key=lambda d: d["y"] + d["h"] / 2)


def _rows_by_y(fr, gap):
    rows = []
    for d in fr:
        yc = d["y"] + d["h"] / 2
        if rows and yc - rows[-1]["yc"] < gap:
            rows[-1]["f"].append(d)
        else:
            rows.append(dict(yc=yc, f=[d]))
    return [" ".join(x["text"] for x in sorted(r["f"], key=lambda d: d["x"])) for r in rows]


def eng_column_ocr(mid, local_path):
    """Each column is OCR'd on its own and rows are paired by order. A race is kept only when the name, team and
    time columns hold the same number of rows and the printed places run 1..N."""
    from statistics import median
    cfg = COLUMN_OCR[mid]
    src = PROJ / local_path
    page_ocr = [json.loads(l) for l in (RAW / "ocr" / f"{mid}__{Path(local_path).stem}.jsonl").read_text().splitlines() if l.strip()]
    races = []
    import pypdfium2
    if cfg.get("header_mode"):
        orig = RAW / "ocr" / f"{mid}__orig.jsonl"
        if not (orig.exists() and orig.stat().st_size > 0):
            import subprocess
            orig.write_text(subprocess.run([str(OCR_BIN), str(src), "3"], capture_output=True, text=True).stdout)
        page_ocr = [json.loads(l) for l in orig.read_text().splitlines() if l.strip()]
    hdr = {}
    prev_race = None
    for pi in range(len(pypdfium2.PdfDocument(str(src)))):
        head = " ".join(d["text"] for d in page_ocr if d["page"] == pi + 1 and d["y"] < 0.2)
        if cfg.get("header_mode"):
            m = re.search(r"(Men|Women)'s ([\d,]+)", head)
            ev = None
            if m:
                ev = re.match(r"(.*)", f"Event 0 {m.group(1)} {int(m.group(2).replace(',', '')) // 1000}k")
                ev = re.search(r"Event \d+ (Men|Women) (\d+)k", ev.group(1))
            for d in page_ocr:
                if d["page"] == pi + 1 and d["y"] < 0.25 and d["text"] in ("Name", "Team", "Year", "Time", "Pace"):
                    hdr[d["text"]] = (d["x"], d["y"] + d["h"])
            ytop = min(v[1] for v in hdr.values()) + 0.001
            boxes = {"name": (hdr["Name"][0] - 0.035, hdr["Team"][0] - 0.01), "team": (hdr["Team"][0] - 0.01, hdr["Year"][0] - 0.005),
                     "time": (hdr["Time"][0] - 0.02, hdr["Pace"][0] - 0.005)}
            yr = (ytop, 0.955)
        else:
            ev = re.search(r"Event \d+ (Men|Women) (\d+)k", head)
            boxes, yr = cfg["cols"], cfg["y"]
        if not ev or "Team Scores" in head:
            continue
        cols = {}
        for k, (x0, x1) in boxes.items():
            fr = _ocr_column(src, pi, (x0, yr[0], x1, yr[1]), RAW / "ocr" / f"{mid}__col_p{pi}_{k}.jsonl",
                             binarize=not cfg.get("header_mode"))
            cols[k] = fr
        tys = [d["y"] + d["h"] / 2 for d in cols["time"] if re.search(r"\d{2}\s?[:.\s]\s?\d{2}", d["text"])]
        gap = 0.45 * median([b - a for a, b in zip(tys, tys[1:])]) if len(tys) > 2 else 0.008
        def rows_y(fr):
            out = []
            for d in fr:
                yc = d["y"] + d["h"] / 2
                if out and yc - out[-1][0] < gap:
                    out[-1][1].append(d)
                else:
                    out.append([yc, [d]])
            return [(sum(x["y"] + x["h"] / 2 for x in g) / len(g), " ".join(x["text"] for x in sorted(g, key=lambda d: d["x"])))
                    for _, g in out]
        names = [t for _, t in rows_y(cols["name"]) if (re.match(r"^\s*\d{1,3}\b", t) or "," in t or cfg.get("header_mode"))
                 and not re.search(r"Results|Name", t) and re.search(r"[A-Za-z]{2}", t)]
        times = []
        for y, t in rows_y(cols["time"]):
            m_ = re.search(r"^\s*(\d{1,2})\s?[:.\s]\s?(\d{2})(?:\s?[.,:\s]\s?(\d))?", t)
            if m_ and not re.search(r"Time|Finals", t):
                times.append((y, f"{m_.group(1)}:{m_.group(2)}" + (f".{m_.group(3)}" if m_.group(3) else "")))
        teams = {}
        for y, t in rows_y(cols["team"]):
            if not t.strip() or t.strip() == "Team":
                continue
            k = min(range(len(times)), key=lambda i: abs(times[i][0] - y)) if times else None
            if k is not None and abs(times[k][0] - y) < 2 * gap:
                teams[k] = t
        sx = "M" if ev.group(1) == "Men" else "F"
        r = dict(title=ev.group(0), sex=sx, dist_km=float(ev.group(2)), rows=[], family="column_ocr", notes=[
            "scanned, curled page: name, team and time columns OCR'd separately; names paired with times by order "
            "(place = order, checked against the printed place numbers), teams by vertical position; OCR name spellings unverified"])
        pls = [int(m.group(1)) if (m := re.match(r"^\s*(\d{1,3})\s", t)) else None for t in names]
        agree = sum(1 for i, p_ in enumerate(pls, 1) if p_ == i)
        if cfg.get("header_mode"):
            agree = len(names)          # names column has no place numbers here; order is checked by the times
            tv = [parse_time(t[1]) for t in times]
            mono = all(v is not None for v in tv) and all(a <= b for a, b in zip(tv, tv[1:]))
            if not mono:
                agree = 0
        if len(names) != len(times) or agree < 0.85 * len(names):
            r["notes"].append(f"column rows disagree (names {len(names)}, times {len(times)}, printed places matching order "
                              f"{agree}): race not written")
            races.append(r)
            continue
        r["notes"].append(f"{len(names) - agree} printed place numbers misread by OCR (order used); {len(times) - len(teams)} rows without a team")
        for i, (nm, (y, ti)) in enumerate(zip(names, times), 1):
            nm = re.sub(r"^\s*(\d{1,3}|[A-Z])\s+(?=[A-Z])", "", nm).replace(".", ",", 1) if "," not in nm else \
                re.sub(r"^\s*(\d{1,3}|[A-Z])\s+(?=[A-Z])", "", nm)
            tm = teams.get(i - 1, "")
            if tm:
                import difflib
                hit = difflib.get_close_matches(re.sub(r"\s+", " ", tm.replace(" .", ".")), cfg["teams"], n=1, cutoff=0.7) \
                    if cfg.get("teams") else None
                tm = hit[0] if hit else tm
            r["rows"].append(dict(place=i, name=nm.strip(), team=tm, bib="", yr="",
                                  time_s=parse_time(ti.replace(",", ".")), status="FIN"))
        races.append(r)
    merged = []                       # a race continued on the next page
    for r in races:
        if merged and merged[-1]["title"] == r["title"]:
            p_ = merged[-1]
            if not r["rows"] or not p_["rows"]:
                p_["rows"], p_["notes"] = [], list(dict.fromkeys(p_["notes"] + r["notes"] + ["a page of this race failed: race not written"]))
                p_["failed_page"] = True
                continue
            if p_.get("failed_page"):
                continue
            n0 = len(p_["rows"])
            for x in r["rows"]:
                x["place"] += n0
            p_["rows"] += r["rows"]
            p_["notes"] = list(dict.fromkeys(p_["notes"] + r["notes"]))
        else:
            merged.append(r)
    return merged


# ---- scanned PDFs: one OCR line per row (ocr_prep.strip_lines)
ATL_ROW = re.compile(r"^[|$\s]*(?:(?P<pl>\d{1,3})\s+)?(?:(?P<bib>\d{1,4}|\$)\s+)?(?P<mid>.+?)\s+(?P<dt>\d{1,3}\s?/\s?\d{0,3}\S{0,3})\s+"
                     r"(?P<div>\S{5,8})(?:\s+(?P<gun>\d{1,2}\s?:\s?\d{2}(?::\d{2})?))?(?:\s+(?P<pace>\S{1,5}))?(?:\s+R)?\s*$")
TAIL = re.compile(r"^\s*(?P<gun>\d{1,2}\s?:\s?\d{2})\s+(?P<pace>\d{1,2}\s?:\s?\d{1,2}\S{0,4})\s*R?\s*$")


def split_name_team(mid, meet_slug, meet_type, region):
    """'Emily Doucet UNB Reds' -> ('Emily Doucet', 'UNB Reds') using the alias table; longest team that resolves."""
    toks = mid.split()
    for k in range(1, len(toks)):
        team = " ".join(toks[k:])
        if NO_TEAM_TOKEN.match(toks[k]):       # 'Mitch Unattached British Columbia': the team starts at 'Unattached'
            return " ".join(toks[:k]), team
        code, isu, how = resolve_team(team, meet_slug, meet_type, region)
        if how not in ("none", "blank"):
            return " ".join(toks[:k]), team
    m = C_TEAMKW.search(mid)
    if m and m.start() > 0:
        return mid[:m.start()].strip(), mid[m.start():].strip()
    return mid, ""


C_TEAMKW = re.compile(r"\b(St\.? Francis|St\.? Mary|UNB|UPEI|Dalhousie|Acadia|Memorial|Moncton|Mount Allison|St\.? Thomas|"
                      r"Cape Breton|Unattached|Chebucto|Halifax|Saint John|Fredericton|Running Room)\b", re.I)


def eng_atl_ocr(meet_id, local_path, meet_slug, meet_type, region):
    lines = strip_lines(meet_id, local_path)
    races, cur, pending = [], None, None
    for ln in lines:
        t = ln["text"].strip()
        t = re.sub(r"\s+", " ", t)
        t = re.sub(r"(\d{1,2}\s?:\s?\d{2})(\d{1,2}\s?:\s?\d{2})", r"\1 \2", t)     # glued 'gun pace'
        cut = re.match(r"^(.*?\d{1,2}\s?:\s?\d{2}\s+\S{1,5})(?:\s+R)?(?:\s|$)", t)            # OCR repeated the row
        if cut and re.search(r"\d+/\d+", cut.group(1)):
            t = cut.group(1)
        t = re.sub(r"\s*[|]\s*$", "", t)
        up = t.upper()
        if re.search(r"TEAMS\b|TEAM SCOR|Points Team Name", t, re.I):
            cur = None
            continue
        if re.fullmatch(r"(FE)?MALE", up) or re.search(r"(FEMALE|MALE) \d+K|UNIVERSITY (FEMALE|MALE)", up):
            sx = "F" if "FEMALE" in up else "M"
            if cur is None or cur["sex"] != sx:
                cur = dict(title=t, sex=sx, dist_km=None, rows=[], family="atl_ocr")
                races.append(cur)
            dk = re.search(r"(\d+(?:\.\d+)?)\s*K\b", up)
            if dk:
                cur["dist_km"] = float(dk.group(1))
            continue
        if cur is None and re.search(r"INDIVIDUAL RESULTS", up):
            # the one-word FEMALE / MALE heading can be lost by OCR: sex comes from the Div codes (F20-29 / M20-29)
            cur = dict(title=t, sex=None, dist_km=None, rows=[], family="atl_ocr")
            races.append(cur)
        if cur is not None and re.search(r"INDIVIDUAL RESULTS", up):
            dk = re.search(r"(\d+(?:\.\d+)?)\s*K\b", up)
            if dk:
                cur["dist_km"] = float(dk.group(1))
            cur["title"] += " | " + t
            continue
        if cur is None:
            continue
        m = TAIL.match(t)
        if m and pending is not None:
            pending["time_s"] = parse_time(m.group("gun").replace(" ", ""))
            pending = None
            continue
        m = ATL_ROW.match(t)
        if not m:
            if re.search(r"\d{1,2}:\d{2}", t) and re.search(r"[A-Za-z]{3}", t):
                cur.setdefault("orphans", []).append(t)
            continue
        mid_txt = m.group("mid")
        rookie = bool(re.search(r"\s-\s?R\b", mid_txt))
        mid_txt = re.sub(r"\s-\s?R\b", " ", mid_txt)            # Atlantic Chip rookie flag 'Name - R'
        mid_txt = re.sub(r"\s-(\s|$)", " ", mid_txt).strip()      # truncation dash 'Sierra Rodrigues -'
        name, team = split_name_team(mid_txt, meet_slug, meet_type, region)
        gun = m.group("gun")
        row = dict(place=None, place_ocr=int(m.group("pl")) if m.group("pl") else None, name=name, team=team,
                   bib=(m.group("bib") or "").replace("$", ""), yr="R" if rookie else "", divtot=m.group("dt").replace(" ", ""), div=m.group("div"),
                   time_s=parse_time(gun.replace(" ", "")) if gun else None, status="FIN")
        if not m.group("bib") and row["place_ocr"] is not None:
            row["bib"], row["place_ocr"] = str(row["place_ocr"]), None     # single leading number = bib
        cur["rows"].append(row)
        pending = row if not gun else None
    for r in races:
        if r["sex"] is None:
            c = Counter(x.get("div", "")[:1] for x in r["rows"])
            r["sex"] = "F" if c["F"] > c["M"] else ("M" if c["M"] > c["F"] else None)
            r.setdefault("notes_pre", []).append("sex from Div codes (OCR lost the FEMALE/MALE heading)")
    for r in races:
        mism, i = 0, 0
        for x in r["rows"]:
            if x["time_s"] is None:
                # no place and no time printed (last row of the 2022 AUS women's sheet): not a finisher
                x["place"], x["status"] = None, "DNF"
                r.setdefault("notes_pre", []).append("row with no place and no time in the source kept as DNF")
                continue
            i += 1
            x["place"] = i
            if x["place_ocr"] is not None and x["place_ocr"] != i:
                mism += 1
        r["notes"] = r.get("notes_pre", []) + [f"scanned PDF read by OCR (one Vision pass per text line); place = row order "
                      f"({mism} OCR'd place digits disagree)"]
        if r.get("orphans"):
            r["notes"].append(f"{len(r['orphans'])} OCR lines with a time could not be parsed")
        # Div/Tot completeness: largest total per division vs rows seen
        divs = defaultdict(set)
        for x in r["rows"]:
            a, b = x["divtot"].split("/")[:2]
            if b.isdigit():
                divs[b].add(a)
        exp = sum(int(b) for b in divs)
        r["expected_rows"] = exp
    return races


HYTEK_OCR = re.compile(r"^[|$\s]*(?P<pl>\d{1,3})\s+(?P<name>[A-Za-zÀ-ÿ' .-]+,\s*[A-Za-zÀ-ÿ' .-]+?)\s+(?:(?P<yr>\d{1,2}|FR|SO|JR|SR)\s+)?"
                       r"(?P<team>.+?)\s+(?P<time>\d{1,2}:\d{2}(?:[.,]\d{1,2})?)(?:\s+\d{1,3})?\s*$")


def eng_hytek_ocr(meet_id, local_path):
    lines = strip_lines(meet_id, local_path)
    races, cur = [], None
    for ln in lines:
        t = re.sub(r"\s+", " ", ln["text"].strip())
        m = re.search(r"Event \d+ (Men|Women) (\d+)k", t)
        if m:
            sx = "M" if m.group(1) == "Men" else "F"
            if cur is None or cur["sex"] != sx:
                cur = dict(title=t, sex=sx, dist_km=float(m.group(2)), rows=[], family="hytek_ocr", notes=[])
                races.append(cur)
            continue
        if re.search(r"Team Scores", t):
            cur = None
            continue
        if cur is None:
            continue
        m = HYTEK_OCR.match(t)
        if m:
            cur["rows"].append(dict(place=int(m.group("pl")), name=m.group("name"), team=m.group("team"),
                                    bib="", yr=m.group("yr") or "", time_s=parse_time(m.group("time").replace(",", ".")),
                                    status="FIN"))
        elif re.search(r"\d{1,2}:\d{2}\.\d", t):
            cur.setdefault("orphans", []).append(t)
    for r in races:
        r["notes"] = ["scanned PDF read by OCR (one Vision pass per text line)"]
        if r.get("orphans"):
            r["notes"].append(f"{len(r['orphans'])} OCR lines with a time could not be parsed")
    return races


# ----------------------------------------------------------------------------- routing
def races_for_file(f, meet, cfg):
    path = PROJ / f["local_path"]
    mid = meet["meet_id"]
    slug = mid[5:]
    region = "ATL" if ATL_PROV.search(meet["location"] or "") else ""
    eng = cfg.get("engine")
    if f.get("fam"):
        return "manual_" + f["fam"][0], eng_manual(f)
    if f["format"] == "pdf":
        if is_scanned(path) and mid in COLUMN_OCR:
            return "column_ocr", eng_column_ocr(mid, f["local_path"])
        if is_scanned(path):
            lines = strip_lines(mid, f["local_path"])
            txt = " ".join(l["text"] for l in lines[:40])
            if "Hy-Tek" in txt or "HY-TEK" in txt or "MEET MANAGER" in txt:
                return "hytek_ocr", eng_hytek_ocr(mid, f["local_path"])
            if "Div/Tot" in txt or "Atlantic Chip" in txt or "INDIVIDUAL RESULTS" in txt:
                return "atl_ocr", eng_atl_ocr(mid, f["local_path"], slug, meet["meet_type"], region)
            return "ocr_unhandled", []
        if eng == "pdfB":
            return "pdfB", eng_pdfB(path, mid)
        if eng == "meetpro":
            return "meetpro", eng_meetpro(path)
        if mid in REGEX_FMT:
            return "regex", eng_regex(path, mid, meet)
        if eng == "webscorer":
            return "webscorer", eng_webscorer(path)
        import pdfplumber
        with pdfplumber.open(path) as pdf:
            head = " ".join((pg.extract_text() or "") for pg in pdf.pages[:2])
        if "OFFICIAL MEET REPORT" in head or "MeetPro" in head:
            return "meetpro", eng_meetpro(path)
        return "colparse", eng_col_pdf(path)
    if f["format"] == "html":
        if eng == "twu2021":
            return "html_twu", eng_twu2021(path)
        if path.name == "trackie_inline.html" and "<pre" in path.read_text(errors="replace"):
            return "text", eng_text(path)
        return "html_table", eng_html_tables(path)
    if f["format"] in ("xlsx", "docx") and ".docx" in path.name:
        return "docx", eng_docx_tt(path)
    return f"unsupported:{f['format']}", []


def keep_race(r, cfg):
    t = (r.get("title") or "") + " " + (r.get("division") or "")
    if cfg.get("keep"):
        return bool(re.search(cfg["keep"], t, re.I)), "not selected by meet config"
    if YOUTH_RE.search(t) or re.search(r"\bjunior\b|\bU1\d\b|\bmasters?\b|coll[ée]gial", t, re.I):
        return False, "youth/junior/masters/collegial race"
    return True, ""


# ----------------------------------------------------------------------------- finalise
COLS = ["race_id", "place", "name_raw", "first", "last", "team_raw", "team_code", "time_s", "status", "bib",
        "year_of_eligibility", "is_usports"]
RACE_COLS = ["race_id", "meet_id", "season", "date", "sex", "distance_km", "race_type", "source_url", "source_format",
             "n_rows", "n_finishers", "parse_status", "parse_notes"]


def clean_year(y):
    y = (y or "").strip().upper()
    return y if re.fullmatch(r"[1-6]|R|FR|SO|JR|SR|GR|5Y|Y[1-6]|E[1-6]", y) else ""


PROPOSED = []


def load_proposed():
    PROPOSED.clear()
    for row in csv.DictReader(open(PROJ / "data/ref/team_aliases_proposed_2021_2023.csv", encoding="utf-8")):
        PROPOSED.append(dict(row, key=normalise_team(row["team_raw"])))


def proposed_hit(team, slug):
    key = normalise_team(team)
    for p in PROPOSED:
        if p["apply"] == "1" and p["key"] == key and (not p["meet_regex"] or re.search(p["meet_regex"], slug)):
            return p["team_code"], int(p["is_usports"] or 0)
    return None


def map_one(team, slug, meet_type, region):
    """(code, is_usports, how): meet-scoped proposed aliases first, then xc_data/teams.py, then global proposed aliases."""
    key = normalise_team(team)
    for p in PROPOSED:
        if p["apply"] == "1" and p["meet_regex"] and p["key"] == key and re.search(p["meet_regex"], slug):
            return p["team_code"], int(p["is_usports"] or 0), "proposed"
    code, isu, how = resolve_team(team, slug, meet_type, region)
    if isu == 1:
        return code, 1, how
    hit = proposed_hit(team, slug)
    if hit:
        return hit[0], hit[1], "proposed"
    return code, isu, how


NO_TEAM_TOKEN = re.compile(r"(?i)^(?:unatt\w*|unat\.?|independ\w*|ind[eé]pendant\w*|ind\.?)$")


def finalize(r, meet, f, gaps):
    notes = list(r.get("notes", []))
    slug = meet["meet_id"][5:]
    region = "ATL" if ATL_PROV.search(meet["location"] or "") else ""
    out = []
    for x in r["rows"]:
        team = (x.get("team") or "").strip()
        code, isu, how = map_one(team, slug, meet["meet_type"], region) if team else ("", 0, "blank")
        if team and isu != 1 and how not in ("proposed",) and len(team.split()) >= 2:
            # name words that spilled into the team column ('Brassard Montréal Carabins', 'Philippe Laval')
            toks = team.split()
            for k in (1, 2):
                if any(NO_TEAM_TOKEN.match(t) for t in toks[:k]):
                    # 'Unattached British Columbia' is an unattached runner from BC, not 'Name Unattached' of UBC
                    # (2010 BC champs, 2022 TWU Open, 2023 BC champs: unattached = not U SPORTS)
                    break
                if len(toks) > k:
                    c2, i2, h2 = map_one(" ".join(toks[k:]), slug, meet["meet_type"], region)
                    if i2 == 1:
                        spill = " ".join(toks[:k])
                        x["name"] = (x["name"].rstrip() + " " + spill).strip()
                        if x.get("first") is not None or x.get("last") is not None:
                            if (x.get("last") or "").endswith(",") or not x.get("first"):
                                x["first"] = ((x.get("first") or "") + " " + spill).strip()
                            else:
                                x["last"] = ((x.get("last") or "") + " " + spill).strip()
                        team, code, isu, how = " ".join(toks[k:]), c2, i2, h2 + "+name_spill"
                        notes.append("name words moved out of the team column for some rows")
                        break
        if how == "proposed":
            gaps[(team, "proposed")] += 1
        elif team and isu != 1:
            gaps[(team, how)] += 1
        first, last = x.get("first"), x.get("last")
        if not first and not last:
            first, last = split_name(x["name"])
        t = x.get("time_s")
        if t is not None and (t < 600 or t > 4000):
            notes.append(f"time {t:.1f}s blanked (outside 600-4000 s)")
            t = None
        out.append(dict(race_id=r["race_id"], place=x.get("place"), name_raw=x["name"], first=first or "",
                        last=last or "", team_raw=team, team_code=code if isu == 1 else "", time_s=t,
                        status=x.get("status") or "FIN", bib=x.get("bib") or "", year_of_eligibility=clean_year(x.get("yr")),
                        is_usports=1 if isu == 1 else 0))
    out.sort(key=lambda d: (d["place"] is None, d["place"] or 0))
    fin = [d for d in out if d["status"] == "FIN"]
    status = "ok"
    places = [d["place"] for d in fin if d["place"] is not None]
    if not fin:
        status = "failed"
        notes.append("no finishers parsed")
    else:
        cnt = Counter(places)
        missing, ahead = [], 0
        for p in sorted(cnt):
            if p != ahead + 1:
                missing.append(p)
            ahead += cnt[p]
        if missing:
            status = "partial"
            notes.append(f"place sequence breaks at {len(missing)} places (e.g. {missing[:6]}); "
                         f"{len(places)} placed finishers, last place printed {max(places)}")
        bad = sum(1 for a, b in zip(fin, fin[1:]) if a["time_s"] and b["time_s"] and b["time_s"] < a["time_s"] - 0.05)
        if bad:
            status = "partial"
            notes.append(f"times decrease with place at {bad} rows")
        if r.get("expected_rows") and r["expected_rows"] != len(out):
            status = "partial"
            notes.append(f"COMPLETENESS: Div/Tot counts imply {r['expected_rows']} finishers, parsed {len(out)}")
        dups = [k for k, v in Counter((d["name_raw"].lower(), d["team_raw"].lower()) for d in out).items() if v > 1]
        if dups:
            status = "partial"
            notes.append(f"{len(dups)} duplicate name+team rows")
        if all(d["time_s"] is None for d in fin):
            status = "partial"
            notes.append("no finish times")
        w = fin[0]["time_s"] if fin else None
        if w and r.get("dist_km"):
            pace = w / r["dist_km"]
            if not 150 <= pace <= 330:
                notes.append(f"CHECK: winner pace {pace:.0f} s/km for {r['dist_km']} km")
                status = "partial"
    if r.get("dist_km") is None:
        notes.append("distance not stated in source")
    n_us = sum(d["is_usports"] for d in out)
    n_code = sum(1 for d in out if d["team_code"])
    notes.append(f"is_usports {n_us}/{len(out)}")
    if out and n_us == 0:
        notes.append("no U SPORTS team resolved")
    if not any(d["team_raw"] for d in out) and out:
        notes.append("source has no team column")
    if out and n_us == 0 and meet["meet_type"] == "us_meet":
        status = "skipped"
        notes.append("US meet race with no U SPORTS athlete: results not written")
    df = pd.DataFrame(out, columns=COLS)
    if len(df) and status != "skipped":
        df["place"] = df["place"].astype("Int64")
        df.to_csv(RES / f"{r['race_id']}.csv", index=False)
    dk = r.get("dist_km")
    return dict(race_id=r["race_id"], meet_id=meet["meet_id"], season=meet["season"], date=meet["date"], sex=r["sex"] or "",
                distance_km=(round(dk, 3) if dk else ""), race_type=meet["meet_type"], source_url=f["url"],
                source_format=f["format"] if f["format"] in ("pdf", "html", "txt", "xlsx") else f["format"],
                n_rows=len(out), n_finishers=len(fin), parse_status=status,
                parse_notes="; ".join(dict.fromkeys(notes + [f"engine={r.get('family', '')}"])))


def division_label(r):
    src = r.get("rtitle") or r.get("title") or ""
    t = re.sub(r"(?i)\b(event|[ée]preuve)\s*#?\s*\d+|results?|r[ée]sultats|individual|overall|run|cc|race|"
               r"men'?s?|women'?s?|female|male|hommes?|femmes?|masculin|f[ée]minin|university/collegiate", " ", src)
    t = re.sub(r"(?i)\b\d+(\.\d+)?\s*(km|k|m)\b", " ", t)
    s = re.sub(r"[^a-z0-9]+", "-", t.lower()).strip("-")[:30].strip("-")
    return s or (f"{r['dist_km']:g}k" if r.get("dist_km") else "race")
