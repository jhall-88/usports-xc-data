"""Generic header-column table parser for result PDFs and OCR output.

Words come from pdfplumber (x0, x1, top, text) or the Vision OCR jsonl (page fractions scaled to points).
A header line (place + name + time keywords) sets the columns; data lines below it are cut into those
columns by word centre. Titles between tables (Men / Women / 8 km ...) set sex and distance.
"""
from __future__ import annotations

import json, re
import pdfplumber
from xc_data.parse.formats.pdf_layout_common import parse_time, sex_from as _sex_from, dist_from, STATUS_WORDS


def sex_from(t):
    s = _sex_from(t)
    if s:
        return s
    if re.search(r"\b(female|girls?|ladies|filles?|dames|f[ée]minin\w*|femmes?)\b", t, re.I):
        return "F"
    if re.search(r"\b(male|boys?|gar[cç]ons?|masculin\w*|hommes?)\b", t, re.I):
        return "M"
    return None

FIELD_WORDS = [
    ("place", r"^(place|pl|plc|rank|rang|rang\s*\(o\)|rang\(o\)|pos|position|overall|ovr|finish|cl)\.?$"),
    ("bib", r"^(bib|bib#|no\.?|num|dossard|#|bib\s*no\.?|no)$"),
    ("first", r"^(first|first\s*name|pr[ée]nom)$"),
    ("last", r"^(last|last\s*name|nom\s*de\s*famille)$"),
    ("name", r"^(name|nom|athlete|athl[èe]te|runner|participant|athlete\s*name|full\s*name|name\s*\(.*\))$"),
    ("team", r"^(team|school|university|universit[ée]|ecole|[ée]cole|[ée]quipe|club|affiliation|team\s*name|institution|organization|team/club|club/team)$"),
    ("time", r"^(time|temps|finals?|gun|gun\s*time|gun\s*tim|gun\s*tim\w*|chip|chip\s*time|net\s*time|finish\s*time|officiel|result|temps\s*total|total\s*time|final\s*time|official)$"),
    ("year", r"^(year|yr|grade|gr|class|eligibility|elig\.?|eligibilit[ée]|ann[ée]e|yos)$"),
]
TIME_TOK = re.compile(r"^\d{1,2}(:\d{2}){1,3}([.,]\d{1,3})?$|^\d{1,2}'\d{2}([.,\"]\d{0,3})?$")


def field_of(label):
    l = label.strip().lower().rstrip(":")
    for f, rx in FIELD_WORDS:
        if re.match(rx, l):
            return f
    return None


def pdf_words(path):
    pages = []
    with pdfplumber.open(path) as pdf:
        for pg in pdf.pages:
            ws = pg.extract_words(x_tolerance=1.5, y_tolerance=2.5, keep_blank_chars=False)
            pages.append([dict(x0=w["x0"], x1=w["x1"], top=w["top"], text=w["text"]) for w in ws])
    return pages


def ocr_words(jsonl, width=612.0, height=792.0):
    """Vision OCR lines -> pseudo words (split each OCR line on whitespace, spreading x evenly)."""
    pages = {}
    for line in open(jsonl):
        d = json.loads(line)
        txt = d["text"].strip()
        if not txt:
            continue
        x0, w = d["x"] * width, d["w"] * width
        top = d["y"] * height
        toks = txt.split()
        n = sum(len(t) for t in toks) + len(toks) - 1
        pos = 0
        for t in toks:
            a = x0 + w * pos / max(n, 1)
            b = x0 + w * (pos + len(t)) / max(n, 1)
            pages.setdefault(d["page"], []).append(dict(x0=a, x1=b, top=top, text=t))
            pos += len(t) + 1
    return [pages[k] for k in sorted(pages)]


def text_words(lines):
    """Fixed-width text (Hy-Tek / Leone printouts) -> one pseudo page of words; x = character column."""
    words = []
    for i, ln in enumerate(lines):
        for m in re.finditer(r"\S+", ln.expandtabs(8)):
            words.append(dict(x0=float(m.start()), x1=float(m.end()), top=i * 10.0, text=m.group(0)))
    return [words]


def lines_of(words, ytol=2.6):
    ws = sorted(words, key=lambda w: (w["top"], w["x0"]))
    lines, cur, ctop = [], [], None
    for w in ws:
        if ctop is None or abs(w["top"] - ctop) <= ytol:
            cur.append(w)
            ctop = w["top"] if ctop is None else ctop
        else:
            lines.append(sorted(cur, key=lambda x: x["x0"]))
            cur, ctop = [w], w["top"]
    if cur:
        lines.append(sorted(cur, key=lambda x: x["x0"]))
    return lines


MERGE_GAP = [4.5]


def header_columns(line, merge_gap=None):
    merge_gap = MERGE_GAP[0] if merge_gap is None else merge_gap
    """Merge header words into labels; return [(field, x0, x1, label)] or None if not a header."""
    groups = []
    for w in line:
        if groups and w["x0"] - groups[-1]["x1"] < merge_gap and (
                field_of(groups[-1]["text"]) is None or field_of(groups[-1]["text"] + " " + w["text"])):
            groups[-1] = dict(x0=groups[-1]["x0"], x1=w["x1"], text=groups[-1]["text"] + " " + w["text"])
        else:
            groups.append(dict(w))
    # second pass: split merged labels back when the merge made them unrecognisable but parts are fields
    cols = []
    for g in groups:
        f = field_of(g["text"])
        if f is None and " " in g["text"]:
            parts = g["text"].split()
            fs = [field_of(p) for p in parts]
            if any(fs):
                # spread the group over its words proportionally
                n = len(g["text"])
                pos = 0
                for p, f2 in zip(parts, fs):
                    a = g["x0"] + (g["x1"] - g["x0"]) * pos / n
                    b = g["x0"] + (g["x1"] - g["x0"]) * (pos + len(p)) / n
                    cols.append((f2, a, b, p))
                    pos += len(p) + 1
                continue
        cols.append((f, g["x0"], g["x1"], g["text"]))
    fields = [c[0] for c in cols]
    if "place" not in fields and ("name" in fields or "last" in fields) and "time" in fields and cols[0][0] in ("name", "last", "first", "bib"):
        # Hy-Tek style: the place column has no label; numbers sit left of the first label
        cols.insert(0, ("place", cols[0][1] - 2, cols[0][1] - 1, "(place)"))
        fields = [c[0] for c in cols]
    if "team" in fields and "name" in fields and fields.index("team") < fields.index("name") and "bib" not in fields:
        return None          # team-scoring table (Team ... Name ...), not individual results
    has_name = "name" in fields or ("first" in fields and "last" in fields) or "last" in fields
    if "place" in fields and has_name and ("time" in fields):
        return cols
    return None


def assign(line, cols):
    """Cut a data line into columns by word centre; boundaries are midpoints between header labels."""
    bounds = []
    for i, c in enumerate(cols):
        lo = -1e9 if i == 0 else (cols[i - 1][2] + c[1]) / 2
        hi = 1e9 if i == len(cols) - 1 else (c[2] + cols[i + 1][1]) / 2
        bounds.append((lo, hi))
    cells = [[] for _ in cols]
    for w in line:
        xc = (w["x0"] + w["x1"]) / 2
        for i, (lo, hi) in enumerate(bounds):
            if lo <= xc < hi:
                cells[i].append(w["text"])
                break
    return [" ".join(c) for c in cells]


def norm_time(s):
    s = s.strip()
    m = re.fullmatch(r"(\d{1,2}):(\d{2}):(\d{2}):(\d{2,3})", s)      # hh:mm:ss:mmm (chrono printouts)
    if m:
        s = f"{m.group(1)}:{m.group(2)}:{m.group(3)}.{m.group(4)}"
    m = re.fullmatch(r"(\d{1,2})\.(\d{2})\.(\d{2})", s)                 # '27.21.57' typo for 27'21.57
    if m:
        s = f"{m.group(1)}:{m.group(2)}.{m.group(3)}"
    s = s.replace(",", ".").replace("'", ":").replace('"', ".")
    s = re.sub(r"^00:", "", s) if re.match(r"^00:\d{2}:\d{2}", s) else s
    return s


def parse_tables(pages, title_hint=""):
    """Return list of races: dict(title, sex, dist_km, rows=[dict(place,name,first,last,team,time_s,status,bib,yr)])."""
    races = []
    cur = None
    titles = []          # non-data lines since the last data row / header
    cols = None

    def start(title_lines, h):
        title = " | ".join(t for t in title_lines if looks_like_title(t))[-300:] or " | ".join(title_lines[-3:])
        r = dict(title=(title or title_hint)[:300], sex=None, dist_km=None, rows=[], header=[c[3] for c in h])
        for t in title_lines[::-1]:
            if SPLIT_HDR.search(t):
                continue
            ev = re.search(r"\bEvent\s*#?\s*(\d+)\b", t)
            if ev and "event" not in r:
                r["event"] = ev.group(1)
            if EVT.match(t) and "etitle" not in r:
                r["etitle"] = t
            if RT.search(t) and "rtitle" not in r:
                r["rtitle"] = t
            if r["sex"] is None and sex_from(t):
                r["sex"] = sex_from(t)
            if r["dist_km"] is None and dist_km(t):
                r["dist_km"] = dist_km(t)
        races.append(r)
        return r

    for pi, words in enumerate(pages):
        for ln in lines_of(words):
            text = " ".join(w["text"] for w in ln)
            h = header_columns(ln)
            if h:
                if cur is None or titles_changed(cur, titles) or [c[3] for c in h] != cur["header"]:
                    cur = start(titles, h)
                cols = h
                titles = []
                continue
            if cols is None:
                titles.append(text)
                continue
            cells = assign(ln, cols)
            rec = {}
            for (f, *_), v in zip(cols, cells):
                if f and v:
                    if f in rec:
                        pass             # duplicate column label (e.g. 'Ecole' twice): keep the first
                    else:
                        rec[f] = v
            y = rec.get("year", "")
            if y and re.search(r"[A-Za-zÀ-ÿ]{2,}", y) and not re.fullmatch(r"(FR|SO|JR|SR|GR|R|E\d|Y\d)", y.strip(), re.I):
                # a long first name spilled into the Year column ('Grimshaw-Surette, | Harmon')
                key = "name" if "name" in rec else ("first" if "first" in rec else None)
                if key:
                    rec[key] = rec[key] + " " + y
                    rec["year"] = ""
            pl = rec.get("place", "").split()
            pl = pl[0].rstrip(".") if pl else ""
            tt = [t for t in rec.get("time", "").split() if TIME_TOK.match(t.replace(",", "."))]
            st_tok = [t for t in (rec.get("time", "") + " " + rec.get("place", "")).split() if t.upper() in STATUS_WORDS]
            has_name = bool(rec.get("name") or rec.get("last"))
            is_row = has_name and ((re.fullmatch(r"\d{1,4}", pl) and (tt or st_tok)) or (not pl and st_tok))
            if not is_row:
                titles.append(text)
                continue
            if titles_changed(cur, titles):
                cur = start(titles, cols)
            titles = []
            tsec = parse_time(norm_time(tt[0])) if tt else None
            row = dict(place=int(pl) if pl else None, team=rec.get("team", ""), bib=rec.get("bib", ""),
                       yr=rec.get("year", ""), time_s=tsec,
                       status="FIN" if tsec is not None else STATUS_WORDS[st_tok[0].upper()])
            if rec.get("name"):
                row["name"] = rec["name"]
            else:
                row["first"], row["last"] = rec.get("first", ""), rec.get("last", "")
                row["name"] = (row["first"] + " " + row["last"]).strip()
            if not pl:
                row["place"] = None
            cur["rows"].append(row)
    return [r for r in races if r["rows"]]


EVT = re.compile(r"^(Event\s+\d+\s+)?(Girls|Boys|Women|Men|Female|Male)\b.*\b(Run|Meter|Metre)s?\b")   # Hy-Tek event lines
RT = re.compile(r"\bRESULTS\b|\bRACE\b(?!.*\bSCORES?\b)")      # upper-case race headings (Loyola, Leone)


def dist_km(text):
    """Distance in km; an explicit km figure wins over a miles conversion ('8 Kilometers (4.97 Miles)')."""
    t = text.replace(",", ".")
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:km|k|kilom\w*)(?![A-Za-z])", t, re.I)
    if m:
        return float(m.group(1))
    return dist_from(text)


SPLIT_HDR = re.compile(r"\bSPLIT\b|1MILE|\b\d+(\.\d)?K\s+\d+(\.\d)?K\b", re.I)


def looks_like_title(t):
    return bool(re.search(r"\b(men|women|male|female|homme|femme|masculin|f[ée]minin|\d+\s*k?m|\d+k)\b", t, re.I))


def titles_changed(cur, titles):
    """True if the lines since the last header announce a new race (sex or distance words, or a new Event #)."""
    for t in titles:
        ev = re.search(r"\bEvent\s*#?\s*(\d+)\b", t)
        if ev and cur is not None and cur.get("event") and ev.group(1) != cur["event"]:
            return True
        if cur is not None and cur.get("rtitle") and RT.search(t) and t != cur["rtitle"]:
            return True
        if cur is not None and cur.get("rows") and EVT.match(t) and t != cur.get("etitle"):
            return True
        if SPLIT_HDR.search(t):
            continue
        if looks_like_title(t) and not re.search(r"page \d|printed|\bteam\b.*\bscor|licensed", t, re.I):
            s = sex_from(t)
            if s and cur.get("sex") and s != cur["sex"]:
                return True
            d = dist_km(t)
            if d and cur.get("dist_km") and abs(d - cur["dist_km"]) > 0.3:
                return True
            if s and not cur.get("sex"):
                return True
    return False
