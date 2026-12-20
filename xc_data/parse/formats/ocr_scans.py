"""Scanned (image-only) result PDFs read through macOS Vision OCR caches: cells, rows, times, table layouts.

Used by part `ocr` (xc_data/parse/parts/ocr.py, which holds the per-file registry). Part 1: strip OCR cache builder.

Vision drops whole text cells when a page has many columns, so each page is cut into
vertical strips at blank columns and every strip is OCR'd on its own (data/raw/ocr/<pdf>.strips.jsonl).
"""
from __future__ import annotations
import csv, json, subprocess, sys, tempfile
from pathlib import Path
import numpy as np
import pypdfium2 as pdfium

from xc_data.parse.paths import ROOT
OCR_DIR = ROOT / "data" / "raw" / "ocr"
SCALES = (3.0, 2.0, 4.0)   # union of passes: Vision randomly drops cells at any single scale



def find_strips(gray: np.ndarray, min_gap=0.010, thr=0.012):
    H, W = gray.shape
    dark = (gray < 170).sum(axis=0) / H
    empty = dark < thr
    cuts, i = [], 0
    while i < W:
        if empty[i]:
            j = i
            while j < W and empty[j]:
                j += 1
            if (j - i) / W >= min_gap and i > 0 and j < W:
                cuts.append((i + j) // 2)
            i = j
        else:
            i += 1
    edges = [0] + cuts + [W]
    return [(a / W, b / W) for a, b in zip(edges[:-1], edges[1:]) if (b - a) / W > 0.012]


def build_strips(pdf_path: Path, out_path: Path, scale: float = 3.0):
    pdf = pdfium.PdfDocument(str(pdf_path))
    tmp = Path(tempfile.mkdtemp(prefix="strips_"))
    man = []
    for pi in range(len(pdf)):
        im = pdf.get_page(pi).render(scale=scale).to_pil().convert("L")
        a = np.asarray(im)
        W, H = im.size
        pad = 0.004
        for si, (x0, x1) in enumerate(find_strips(a)):
            x0p, x1p = max(0, x0 - pad), min(1, x1 + pad)
            # y-bands: Vision drops cells in tall full-height strips but reads short crops reliably
            for bi, (y0, y1) in enumerate([(0.0, 0.34), (0.30, 0.64), (0.60, 1.0)]):
                crop = im.crop((int(x0p * W), int(y0 * H), int(x1p * W), int(y1 * H)))
                p = tmp / f"p{pi+1}_s{si}_b{bi}.png"
                crop.save(p)
                man.append(f"{p}\t{pi+1}\t{x0p}\t{x1p}\t{y0}\t{y1}")
    mf = tmp / "manifest.tsv"
    mf.write_text("\n".join(man) + "\n")
    res = subprocess.run([str(OCR_DIR / "strip_ocr"), str(mf)], capture_output=True, text=True, check=True)
    recs, seen = [], []
    for ln in res.stdout.splitlines():
        r = json.loads(ln)
        if (r["by0"] > 0 and r["y"] < r["by0"] + 0.005) or (r["by1"] < 1 and r["y"] + r["h"] > r["by1"] - 0.005):
            continue  # clipped by the band edge; the overlapping band has the full line
        if any(q["page"] == r["page"] and q["text"] == r["text"] and abs(q["y"] - r["y"]) < 0.004 and abs(q["x"] - r["x"]) < 0.01 for q in seen):
            continue  # band-overlap duplicate
        seen.append(r)
        r.pop("by0"); r.pop("by1")
        recs.append(json.dumps(r))
    out_path.write_text("\n".join(recs) + "\n")
    for p in tmp.glob("*"):
        p.unlink()
    tmp.rmdir()



# ----------------------------------------------------------------------------------------------
# Part 2: cells, rows, time parsing, race assembly
# ----------------------------------------------------------------------------------------------
import re
from collections import defaultdict, Counter
from xc_data.teams import map_team, normalise_team  # noqa: E402


class Cell:
    __slots__ = ("page", "x", "y", "w", "h", "cands")

    def __init__(self, page, x, y, w, h, text, conf):
        self.page, self.x, self.y, self.w, self.h = page, x, y, w, h
        self.cands = [(text, conf)]

    @property
    def yc(self):
        return self.y + self.h / 2

    @property
    def text(self):
        return max(self.cands, key=lambda c: c[1])[0]

    @property
    def conf(self):
        """mean Vision confidence over the passes that read this cell (a cell one pass garbled scores lower)"""
        return sum(c[1] for c in self.cands) / len(self.cands)


def load_full(stem: str) -> dict[int, list[Cell]]:
    """The plain full-page Vision pass (data/raw/ocr/<pdf>.jsonl); used for the odd page the strip pass garbles."""
    by_page: dict[int, list[Cell]] = defaultdict(list)
    fp = OCR_DIR / (stem + ".jsonl")
    for ln in fp.read_text().splitlines():
        r = json.loads(ln)
        by_page[r["page"]].append(Cell(r["page"], r["x"], r["y"], r["w"], r["h"], r["text"], r["conf"]))
    return by_page


def load_cells(stem: str) -> dict[int, list[Cell]]:
    """Merge the three strip-OCR passes: same page / same place on the page = one cell with several candidate readings."""
    by_page: dict[int, list[Cell]] = defaultdict(list)
    for suffix in (".strips.jsonl", ".strips2.jsonl", ".strips4.jsonl"):
        fp = OCR_DIR / (stem + suffix)
        if not fp.exists():
            continue
        for ln in fp.read_text().splitlines():
            r = json.loads(ln)
            cells = by_page[r["page"]]
            yc = r["y"] + r["h"] / 2
            for c in cells:
                if abs(c.yc - yc) < 0.004 and abs(c.x - r["x"]) < 0.012 and not any(t == r["text"] and False for t, _ in c.cands):
                    c.cands.append((r["text"], r["conf"]))
                    break
            else:
                cells.append(Cell(r["page"], r["x"], r["y"], r["w"], r["h"], r["text"], r["conf"]))
    return by_page


class Row:
    def __init__(self, cells):
        self.cells = sorted(cells, key=lambda c: c.x)
        self.page = cells[0].page
        self.y = sum(c.yc for c in cells) / len(cells)

    @property
    def text(self):
        return " | ".join(c.text for c in self.cells)

    def in_x(self, x0, x1):
        return [c for c in self.cells if x0 <= c.x < x1]


def page_rows(cells: list[Cell], gap=0.006) -> list[Row]:
    rows, cur = [], []
    for c in sorted(cells, key=lambda c: c.yc):
        if cur and c.yc - (sum(k.yc for k in cur) / len(cur)) > gap:
            rows.append(Row(cur)); cur = []
        cur.append(c)
    if cur:
        rows.append(Row(cur))
    return rows


# ---- time parsing ----
_FIX = str.maketrans({"O": "0", "o": "0", "D": "0", "Q": "0", "l": "1", "I": "1", "|": "1", "i": "1", "S": "5", "s": "5", "B": "8", "Z": "2", "z": "2"})


def parse_time(text: str, fd: int = 2, hms: bool = False):
    """Return (seconds | None, quality). quality: 'ok', 'dec_lost' (whole seconds only), or None.
    fd = expected number of fraction digits. hms = hh:mm:ss format (else mm:ss)."""
    t = text.strip().lstrip(".,•*·:;- ")
    t = re.sub(r"(?<=\d)-(?=\d)", ".", t)         # 23:47-00 -> 23:47.00
    t = re.sub(r"(?<=\d{2}):(?=\d{1,3}$)", ".", t) if hms and re.match(r"^\d{2}:\d{2}:\d{2}:\d+", t) else t  # 00:27:43:48 -> .48
    t = t.translate(_FIX) if re.search(r"\d", t) else t
    m = re.match(r"^\s*(?:(\d{1,2}):)?(\d{1,2}):(\d{2})(?:([.,])(\d+))?(.*)$", t) if hms else re.match(r"^\s*(\d{1,2}):(\d{2})(?:([.,])(\d+))?(.*)$", t)
    if not m:
        return None, None
    if hms:
        h, mi, sec, _, frac, rest = m.groups()
        h = int(h) if h else 0
        total = h * 3600 + int(mi) * 60 + int(sec)
    else:
        mi, sec, _, frac, rest = m.groups()
        total = int(mi) * 60 + int(sec)
    rest = rest.strip()
    if frac is not None and len(frac) == fd and not rest.strip(" /K0123456789:.k"):
        return total + (float("0." + frac) if fd else 0.0), "ok"
    if fd == 0 and frac is None and not rest.strip(" /K0123456789:.kA-Za-z"):
        return float(total), "ok"
    if fd == 0 and frac is None:
        return float(total), "ok"
    return float(total), "dec_lost"


def best_time(cell: Cell, fd: int, hms: bool):
    """Pick the best reading across OCR candidates. Returns (seconds, quality, n_distinct_ok)."""
    oks, lost = Counter(), []
    for t, conf in cell.cands:
        sec, q = parse_time(t, fd, hms)
        if q == "ok":
            oks[sec] += 1 + conf
        elif q == "dec_lost":
            lost.append(sec)
    if oks:
        sec, _ = oks.most_common(1)[0]
        return sec, "ok", len(oks)
    if lost:
        sec = Counter(lost).most_common(1)[0][0]
        return sec, "dec_lost", 1
    return None, None, 0


# ----------------------------------------------------------------------------------------------
# Part 3: records, validation, output
# ----------------------------------------------------------------------------------------------
class Rec:
    def __init__(self, page, y):
        self.page, self.y = page, y
        self.place = None          # place as read from the page (may be None)
        self.name = ""
        self.team_raw = ""
        self.time_s = None
        self.time_q = None         # ok / dec_lost / None
        self.time_alts = []
        self.conf = 1.0
        self.status = "FIN"
        self.bib = ""
        self.yr = ""
        self.notes = []
        self.is_us_override = None


class Race:
    def __init__(self, key, sex, label="", distance=None, collegial=False, skip_reason=None):
        self.key, self.sex, self.label, self.distance = key, sex, label, distance
        self.collegial, self.skip_reason = collegial, skip_reason
        self.recs: list[Rec] = []
        self.notes: list[str] = []
        self.team_resolver = None


def split_name(name: str):
    n = re.sub(r"\s+", " ", name).strip()
    if "," in n:
        last, first = [x.strip() for x in n.split(",", 1)]
        first = re.sub(r"\s*\((?:r|R|x|X)\)\s*$", "", first).strip()
    else:
        parts = n.split(" ")
        first, last = parts[0], " ".join(parts[1:])
    if n.isupper():
        first, last = first.title(), last.title()
    return first, last


_CYR = str.maketrans({"Х": "X", "С": "C", "О": "O", "Н": "H", "А": "A", "Е": "E", "К": "K", "М": "M", "Р": "P", "Т": "T", "В": "B", "х": "x"})
_TEAM_STRIP = [
    (r"[•·]", " "), (r"[,.]\s*Canada$", ""), (r"\bX-?Women\b", ""), (r"\bX-?Men\b", ""), (r"\b(Women|Men|Womens|Mens|Womien)\b$", ""),
    (r"\s+", " "),
]
LOCAL_TEAMS = {   # canonical-ising of mascot / abbreviated strings -> a string teams.py knows
    "ST FRANCIS XAVIER": "STFX", "ST FRANCIS": "STFX", "ST FRANCIS X": "STFX", "ST FRANCIS XAVIER UNIVERSITY": "STFX",
    "ST FRANCIS XAVIER UNIVERS": "STFX", "ST FX": "STFX", "STFX": "STFX",
    "DALHOUSIE TIGERS": "DALHOUSIE", "DALHOUSIE UN": "DALHOUSIE", "DALHOUSIE UNIVERSITY": "DALHOUSIE", "DATHOUSIE TIGERS": "DALHOUSIE",
    "ACADIA AXEWOMEN": "ACADIA", "ACADIA AXEMEN": "ACADIA", "ACADIA UNIVERSITY": "ACADIA",
    "MONCTON AIGLES BLEU": "MONCTON", "MONCTON AIGLES BLEUS": "MONCTON", "UNIVERSITE DE MONCTON": "MONCTON", "UNIVERSITY DE MONCTON": "MONCTON",
    "UNIVERSITY D": "MONCTON",
    "UNB VARSITY REDS": "UNB", "UNB REDS": "UNB", "UNIVERSITY OF NEW BRUNSWICK": "UNB", "UNIVERSITY OF NEW BRUNSWI": "UNB",
    "UPEI PANTHERS": "UPEI", "ST MARY S HUSKIES": "SAINT MARYS", "ST MARY S UNIVERSITY": "SAINT MARYS", "SAINT MARY S UNIVERSITY": "SAINT MARYS",
    "SAINT MARYS UNIVERSITY": "SAINT MARYS", "SAINT MARY S": "SAINT MARYS", "ST MARYS": "SAINT MARYS",
    "ST THOMAS TOMMIES": "ST THOMAS", "ST THOMAS U": "ST THOMAS", "ST THOMAS UNIVERSITY": "ST THOMAS", "ST THOMAS UNIV": "ST THOMAS",
    "MEMORIAL SEA HAWKS": "MEMORIAL", "MEMORIAL UNI": "MEMORIAL", "MEMORIAL UNIVERSITY OF NE": "MEMORIAL", "MEMORIAL UNIVERSITY": "MEMORIAL",
    "UNIVERSITY OF GUELPH": "GUELPH", "UNIVERSITE LAVAL": "LAVAL", "UNIVERSITY OF VICTORIA": "VICTORIA", "UNIVERSITY OF WINDSOR": "WINDSOR",
    "QUEENS UNIVERSITY": "QUEENS", "UNIVERSITY OF CALGARY": "CALGARY", "UNIVERSITY OF REGINA": "REGINA", "UNIVERSITY OF MANITOBA": "MANITOBA",
    "UNIVERSITY OF WESTERN": "WESTERN", "UNIVERSITY OF ALBERTA": "ALBERTA", "UNIVERSITY OF SASKATCHEWA": "SASKATCHEWAN",
    "MCMASTER UNIVERSITY": "MCMASTER", "LAKEHEAD UNIVERSITY": "LAKEHEAD", "TRINITY WESTERN": "TRINITY WESTERN", "THOMPSON RIVERS": "THOMPSON RIVERS",
    "SAINT MARYS": "SAINT MARYS", "ST MARY S": "SAINT MARYS",
    "MCGILL U": "MCGILL", "MCGILL": "MCGILL", "SHERBROOKE": "SHERBROOKE", "LAVAL": "LAVAL", "UQTR PATRIOTES": "UQTR", "UQTR": "UQTR",
    "U SHERBROOKE": "SHERBROOKE", "U LAVAL": "LAVAL", "U MCGILL": "MCGILL", "U MONTREAL": "MONTREAL", "U Q T R": "UQTR", "U Q A M": "UQAM",
    "U Q A C": "UQAC", "U CONCORDIA": "CONCORDIA", "U CARLETON": "CARLETON", "U OTTAWA": "OTTAWA", "UNIVERSITE DE MONTREAL": "MONTREAL",
    "ST FX": "STFX", "ST FX WOMEN": "STFX", "ST. FX": "STFX", "HALIFAST": "", "UNIVERSITY O": "?",
    "UTTAWA": "OTTAWA", "U MONTREAL": "MONTREAL", "C A UNI LAVAL": "C A UNIVERSITE LAVAL", "U Q A C": "UQAC", "U Q T R": "UQTR", "U Q A M": "UQAM",
    "U CALGARY": "CALGARY", "U OF MANITOBA": "MANITOBA", "U OF REGINA": "REGINA", "MEMORIAL UNIVERSITY OF": "MEMORIAL", "ST THOMAS V": "ST THOMAS",
    "UNIVERSITY O": "?", "UNIVERSITY OF PRINCE EDWA": "UPEI", "UNIVERSITY OF NEW": "UNB",
}


def clean_team(raw: str) -> str:
    t = raw.strip().translate(_CYR)
    for pat, rep in _TEAM_STRIP:
        t = re.sub(pat, rep, t, flags=re.I).strip()
    key = normalise_team(t)
    return LOCAL_TEAMS.get(key, t) if LOCAL_TEAMS.get(key, "?") != "?" else t


_PREFIXES = ("UNIVERSITY OF ", "UNIV OF ", "U OF ", "UNIVERSITE DE ", "UNIVERSITE DU ", "UNIVERSITE ", "U ", "UNIV ")


def team_code(raw: str, slug: str):
    c = clean_team(raw)
    code, us = map_team(c, slug)
    if not us:
        key = normalise_team(c)
        for pre in _PREFIXES:
            if key.startswith(pre):
                code2, us2 = map_team(key[len(pre):], slug)
                if us2:
                    return code2, us2, c
    if not us:
        code2, us2 = map_team(raw, slug)
        if us2:
            return code2, us2, c
    return code, us, c


def assign_places(race: Race):
    """Place = OCR'd place when it is plausible, else previous + 1. Rows are in reading order."""
    recs = race.recs
    exp, n_inferred, n_jump = 1, 0, 0
    for i, r in enumerate(recs):
        p = r.place
        if p is not None and p >= exp and p <= exp + 6:
            nxt = next((q.place for q in recs[i + 1:i + 6] if q.place is not None), None)
            if nxt is None or nxt >= p:
                if p > exp:
                    n_jump += p - exp
                    r.notes.append(f"place jumps {exp}->{p} (rows missing in OCR)")
                exp = p
            else:
                p = None
        else:
            p = None
        if p is None:
            n_inferred += 1
        r.place = exp
        exp += 1
    race.n_inferred, race.n_missing = n_inferred, n_jump


def repair_times(race: Race, lo=600, hi=4000):
    """Time order must not decrease. Try other OCR candidates for an offending row; else blank it."""
    recs = race.recs
    fixed = blanked = 0

    def ok_between(i, t):
        prev = next((q.time_s for q in reversed(recs[:i]) if q.time_s is not None), None)
        nxt = next((q.time_s for q in recs[i + 1:] if q.time_s is not None), None)
        return (prev is None or t >= prev) and (nxt is None or t <= nxt)

    for i, r in enumerate(recs):
        if r.time_s is None:
            continue
        if not ok_between(i, r.time_s):
            alt = [t for t in r.time_alts if ok_between(i, t)]
            if alt:
                r.time_s = alt[0]; r.notes.append("time from alt OCR reading"); fixed += 1
            else:
                # is this row the outlier, or its neighbours? only blank when the row itself is out of line
                prev = next((q.time_s for q in reversed(recs[:i]) if q.time_s is not None), None)
                nxt = next((q.time_s for q in recs[i + 1:] if q.time_s is not None), None)
                nn = next((q.time_s for q in recs[i + 2:] if q.time_s is not None), None)
                if prev is not None and r.time_s < prev and (nxt is None or nxt >= prev):
                    r.notes.append(f"time {r.time_s:.1f} below previous ({prev:.1f}); blanked as OCR misread"); r.time_s = None; blanked += 1
                elif nxt is not None and r.time_s > nxt and (prev is None or prev <= nxt):
                    r.notes.append(f"time {r.time_s:.1f} above next ({nxt:.1f}); blanked as OCR misread"); r.time_s = None; blanked += 1
    race.n_repaired, race.n_blanked_order = fixed, blanked


def validate(race: Race, lo=600, hi=4000):
    recs = race.recs
    issues = []
    for r in recs:
        if r.time_s is not None and not (lo <= r.time_s <= hi):
            r.notes.append(f"time {r.time_s:.1f}s outside {lo}-{hi}s; blanked"); r.time_s = None
    places = [r.place for r in recs]
    if places != list(range(1, len(recs) + 1)):
        issues.append("places not 1..n")
    last, breaks = None, 0
    for r in recs:
        if r.time_s is not None:
            if last is not None and r.time_s < last - 1e-6:
                breaks += 1
            last = r.time_s
    names = Counter((r.name.lower(), r.team_raw.lower()) for r in recs if r.name)
    dups = sum(1 for k, v in names.items() if v > 1)
    noname = sum(1 for r in recs if not r.name)
    notime = sum(1 for r in recs if r.time_s is None and r.status == "FIN")
    lowconf = sum(1 for r in recs if r.conf < 0.9)
    race.stats = dict(n=len(recs), breaks=breaks, dups=dups, noname=noname, notime=notime, lowconf=lowconf,
                      lowconf_share=(lowconf / len(recs) if recs else 0.0))
    if breaks:
        issues.append(f"{breaks} time-order breaks")
    if dups:
        issues.append(f"{dups} duplicate names")
    if noname:
        issues.append(f"{noname} rows without a name")
    race.issues = issues
    if not recs:
        race.status = "failed"
    elif breaks > 2 or places != list(range(1, len(recs) + 1)) or notime > 0.1 * len(recs) or noname > 0.1 * len(recs):
        race.status = "partial"
    else:
        race.status = "ok"
    if race.status == "partial" and (breaks > 0.1 * len(recs) or noname > 0.3 * len(recs) or notime > 0.3 * len(recs)):
        race.status = "failed"


RESULT_COLS = ["race_id", "place", "name_raw", "first", "last", "team_raw", "team_code", "time_s", "status", "bib", "year_of_eligibility", "is_usports"]
RACE_COLS = ["race_id", "meet_id", "season", "date", "sex", "distance_km", "race_type", "source_url", "source_format", "n_rows", "n_finishers", "parse_status", "parse_notes"]


# ----------------------------------------------------------------------------------------------
# Part 4: table layouts (one driver per source family)
# ----------------------------------------------------------------------------------------------
PLACE_RE = re.compile(r"^\(?(\d{1,3})\)?[.)]?$")
SKIP_DIV = re.compile(r"pee ?wee|bantam|midget|juvenile|youth|junior|\bjr\b|master|high school|\bhs\b|primaire|cadet|minime|"
                      r"benjamin|elementary|u1\d|u20|grade|novice|girls|boys", re.I)


def mk_rec(row: Row, cfg: dict):
    tx0, tx1 = cfg["time"]
    tcell, tval = None, (None, None, 0)
    for c in row.in_x(tx0, tx1):
        v = best_time(c, cfg.get("fd", 2), cfg.get("hms", False))
        if v[0] is not None:
            tcell, tval = c, v
            break
    status = "FIN"
    glued = None
    if tcell is None and cfg.get("glued_time"):
        for c in row.cells:
            m = re.match(r"^(.*?)\s+(\d{1,2}:\d{2}(?:\.\d+)?)(?:\s+\d{1,2}:\d{2}/[Kk])?$", c.text.strip())
            if m and parse_time(m.group(2), cfg.get("fd", 2), cfg.get("hms", False))[0] is not None:
                glued = (c, m.group(1), m.group(2)); break
    if glued:
        gc, gteam, gtime = glued
        v = parse_time(gtime, cfg.get("fd", 2), cfg.get("hms", False))
        tcell, tval = gc, (v[0], v[1], 1)
    if tcell is None:
        dn = [c for c in row.in_x(tx0, tx1) if re.match(r"^(DNF|DNS|DQ|DSQ)\b", c.text.strip(), re.I)]
        if dn and cfg.get("allow_dnf"):
            status = dn[0].text.strip().upper()[:3].replace("DSQ", "DQ")
        elif not cfg.get("allow_notime"):
            return None
    nx0, nx1 = cfg["name"]
    ncells = row.in_x(nx0, nx1)
    ncells = [c for c in ncells if not any(c is not d and len(c.text) < len(d.text) and c.text.strip() in d.text for d in ncells)]
    _sn = set()
    ncells = [c for c in ncells if not (c.text.strip() in _sn or _sn.add(c.text.strip()))]
    if cfg.get("glue_short") and len(ncells) > 1:
        name = ncells[0].text
        for c in ncells[1:]:
            name += (c.text if (len(c.text) <= 3 and c.text.isupper()) else " " + c.text)
        name = name.strip()
    else:
        name = " ".join(c.text for c in ncells).strip()
    place = None
    if cfg.get("place"):
        for c in row.in_x(*cfg["place"]):
            m = PLACE_RE.match(c.text.strip())
            if m:
                place = int(m.group(1)); break
    if cfg.get("merged_place"):
        m = re.match(r"^\(?(\d{1,3})[.)]?\s+(.*)$", name)
        if m:
            if place is None:
                place = int(m.group(1))
            name = m.group(2)
        elif PLACE_RE.match(name):
            place, name = int(PLACE_RE.match(name).group(1)), ""
    if cfg.get("name_re"):
        m = re.search(cfg["name_re"], name)
        name = m.group(1) if m else name
    r = Rec(row.page, row.y)
    r.name_xr = cfg["name"]
    r.team_xr = None if cfg.get("x") else cfg.get("team")
    r.place, r.status = place, status
    name = re.sub(r"^[-–—\s]+", "", name)
    ym = re.search(r"^(.+?)\s*\((FR|SO|JR|SR|GR|\d)\)\s*(.*)$", name) if cfg.get("yr_tag") else None
    glued_team = ""
    if ym:
        r.yr = ym.group(2); name = ym.group(1); glued_team = ym.group(3).strip()
    r.name = re.sub(r"\s+", " ", name).strip(" .,|")
    if cfg.get("team"):
        tc = row.in_x(*cfg["team"])
        tc = [c for c in tc if not any(c is not d and len(c.text) < len(d.text) and c.text.strip() in d.text for d in tc)]
        _seen = set()
        tc = [c for c in tc if not (c.text.strip() in _seen or _seen.add(c.text.strip()))]
        r.team_raw = " ".join(c.text for c in tc).strip()
        if glued and glued[0] in tc:
            r.team_raw = " ".join((glued[1] if c is glued[0] else c.text) for c in tc).strip()
        if cfg.get("team_strip"):
            r.team_raw = re.sub(cfg["team_strip"], "", r.team_raw, flags=re.I).strip()
    if tcell is not None:
        r.time_s, r.time_q = tval[0], tval[1]
        if tval[1] == "dec_lost":
            r.notes.append("fraction of a second unreadable; whole seconds used")
        for t, _ in ([] if glued else tcell.cands):
            sv, q = parse_time(t, cfg.get("fd", 2), cfg.get("hms", False))
            if sv is not None and sv != r.time_s:
                r.time_alts.append(sv)
        r.conf = min([tcell.conf] + [c.conf for c in ncells]) if ncells else tcell.conf
        if glued:
            r.notes.append("time was glued to team text; split out")
    else:
        r.conf = min([c.conf for c in ncells], default=0.0)
    if glued_team and not r.team_raw:
        r.team_raw = glued_team
        r.notes.append("team text was glued to the name cell; split out")
    if not r.name:
        r.notes.append("name cell not read by OCR")
    if cfg.get("bib"):
        b = [c.text for c in row.in_x(*cfg["bib"]) if re.match(r"^\d{1,4}$", c.text.strip())]
        r.bib = b[0] if b else ""
    return r


def hdr_text(rows, y_max=0.16):
    return " ".join(r.text.replace(" | ", " ") for r in rows if r.y < y_max)


def sex_from(text, default=None):
    t = text.lower()
    if re.search(r"\bwomen|\bwomens|nomen|\bgirls|ladies", t):
        return "F"
    if re.search(r"\bmen\b|\bmens\b|men's|\bboys", t):
        return "M"
    return default




def anchored_rows(cells: list[Cell], cfg: dict, first_place=None) -> list[Row]:
    """Rows are anchored on the finish-time cells (one per runner); every other cell joins the nearest time row after a
    per-column vertical offset correction (scans are warped, so columns drift by up to half a row)."""
    tx0, tx1 = cfg["time"]
    T = sorted([c for c in cells if tx0 <= c.x < tx1 and best_time(c, cfg.get("fd", 2), cfg.get("hms", False))[0] is not None], key=lambda c: c.yc)
    if len(T) < 6:
        return page_rows(cells)
    diffs = sorted(b.yc - a.yc for a, b in zip(T, T[1:]) if b.yc - a.yc > 0.004)
    P = diffs[len(diffs) // 2]
    ty = [t.yc for t in T]

    def near(y):
        j = min(range(len(ty)), key=lambda k: abs(ty[k] - y))
        return j, abs(ty[j] - y)

    tilt = None
    if first_place is not None and cfg.get("place"):
        px0, px1 = cfg["place"]
        pc = [(int(m.group(1)), c) for c in cells if px0 <= c.x < px1 and ty[0] - 1.5 * P <= c.yc <= ty[-1] + 1.5 * P and (m := PLACE_RE.match(c.text.strip()))]
        ds = sorted(c.yc - T[n - first_place].yc for n, c in pc if 0 <= n - first_place < 5 and n - first_place < len(T))
        if len(ds) >= 3:
            d = ds[len(ds) // 2]
            xp = sum(c.x for _, c in pc) / len(pc)
            xt = sum(t.x for t in T) / len(T)
            if abs(d) > 0.004 and abs(xp - xt) > 0.1:
                tilt = d / (xp - xt)       # y drift per unit x relative to the time column
                tilt_x = xt
    offs = {}
    bins = defaultdict(list)
    for c in cells:
        if c in T:
            continue
        bins[round(c.x / 0.04)].append(c)
    for b, cs in bins.items():
        if tilt is not None:
            offs[b] = tilt * (sum(c.x for c in cs) / len(cs) - tilt_x)
            continue
        if len(cs) < 6:
            continue
        best = (1e9, 0.0)
        for k in range(-20, 21):
            d = k * P / 40
            cost = sum(min(near(c.yc - d)[1], P / 2) for c in cs)
            if cost < best[0] - 1e-9:
                best = (cost, d)
        offs[b] = best[1]
    rows = {j: [t] for j, t in enumerate(T)}
    left = []
    for c in cells:
        if c in T:
            continue
        y = c.yc - offs.get(round(c.x / 0.04), 0.0)
        j, dist = near(y)
        if dist <= 0.6 * P:
            rows[j].append(c)
        else:
            left.append(c)
    out = [Row(v) for v in rows.values()]
    lo, hi = ty[0] - P, ty[-1] + P
    for r in page_rows(left):
        r.in_table = lo <= r.y <= hi
        out.append(r)
    out.sort(key=lambda r: r.y)
    return out


def deskew(cells: list[Cell], cfg: dict):
    """Scanned pages are sometimes rotated a little, so cells in different columns sit at different heights.
    Estimate the tilt from name-column vs time-column cells (paired in reading order) and flatten the y values."""
    tx0, tx1 = cfg["time"]; nx0, nx1 = cfg["name"]
    tcs = sorted([c for c in cells if tx0 <= c.x < tx1 and any(parse_time(t, cfg.get("fd", 2), cfg.get("hms", False))[0] is not None for t, _ in c.cands)], key=lambda c: c.yc)
    ncs = sorted([c for c in cells if nx0 <= c.x < nx1 and re.search(r"[A-Za-z]{3}", c.text)], key=lambda c: c.yc)
    if len(tcs) < 8 or len(tcs) != len(ncs):
        return cells, 0.0
    dys = [t.yc - n.yc for t, n in zip(tcs, ncs)]
    dx = sum(t.x for t in tcs) / len(tcs) - sum(n.x for n in ncs) / len(ncs)
    if abs(dx) < 0.05:
        return cells, 0.0
    mean_dy = sum(dys) / len(dys)
    if abs(mean_dy) < 0.003:
        return cells, 0.0
    slope = mean_dy / dx
    xref = sum(n.x for n in ncs) / len(ncs)
    for c in cells:
        c.y -= slope * (c.x - xref)
    return cells, slope


# -- CIS 2014 Nationals (Athletics NorthEAST finish lists) --
def drv_cis(cells, ctx):
    races, skipped = {}, []
    cfg = dict(place=(0.0, 0.095), name=(0.21, 0.43), team=(0.43, 0.61), time=(0.70, 0.80), fd=1, bib=(0.15, 0.205))
    sex = None
    for pg in sorted(cells):
        rows = anchored_rows(cells[pg], cfg)
        sex = sex_from(hdr_text(rows, 0.22), sex)
        for row in rows:
            rec = mk_rec(row, cfg)
            if rec is None or not (rec.name or rec.place or rec.time_s is not None):
                continue
            rk = races.setdefault(sex, Race(sex, sex, "CIS Nationals " + ("men 10k" if sex == "M" else "women 6k"), 10.0 if sex == "M" else 6.0))
            rk.recs.append(rec)
    return list(races.values()), skipped


EVENT_RE = re.compile(r"\b(Women|Men|Girls|Boys)\b[^0-9]{0,8}(\d+(?:\.\d+)?)\s*(k|K|Meter|meter)\b")


def drv_hytek(cells, ctx):
    """Hy-Tek MEET MANAGER pages: event header, 'Name Year School Finals' rows, then 'Team Scores'."""
    cfg = ctx["cfg"]
    races, skipped, cur, in_res = {}, [], None, False
    for pg in sorted(cells):
        for row in anchored_rows(cells[pg], cfg):
            t = row.text.replace(" | ", " ")
            if row.y < 0.2 or "Event" in t or "Run" in t:
                m = EVENT_RE.search(t)
                if m and ("Run" in t or "Event" in t) and row.y < 0.3:
                    sex = "F" if m.group(1) in ("Women", "Girls") else "M"
                    dist = float(m.group(2)) * (1 if m.group(3).lower() == "k" else 0.001)
                    label = re.sub(r"^.*?Run\s*(CC)?", "", t).strip(" .")
                    key = (sex, dist, label[:25])
                    full = re.sub(r"^[. ]+", "", t)
                    if SKIP_DIV.search(full) and not re.search(r"collegiate|university|open", full, re.I) or m.group(1) in ("Girls", "Boys"):
                        if key not in ctx.setdefault("skiplog", set()):
                            ctx["skiplog"].add(key); skipped.append(f"{full[:80]} (page {pg}): youth/high-school/masters event")
                        cur, in_res = None, False
                        continue
                    if cur is not None and (cur.sex, cur.distance) == (sex, dist):
                        in_res = True          # continuation header on the next page (OCR garbles the label)
                        continue
                    if key not in races:
                        races[key] = Race(key, sex, label or full, dist, collegial=bool(re.search(r"collegiate", full, re.I)) and ctx.get("collegiate_is_col", False))
                        races[key].header = full
                    cur, in_res = races[key], True
                    continue
            if re.search(r"Team Scores|Team Standings", t):
                in_res = False
                continue
            if cur is None or not in_res:
                continue
            rec = mk_rec(row, cfg)
            if rec and (rec.name or rec.place or rec.time_s is not None):
                cur.recs.append(rec)
    return list(races.values()), skipped


def drv_sections(cells, ctx):
    """Page-range driven: each section is one race (sex, distance, pages, column layout)."""
    races, skipped = [], list(ctx.get("skipped", []))
    for sec in ctx["sections"]:
        race = Race(sec.get("key", sec["sex"] + sec.get("suffix", "")), sec["sex"], sec.get("label", ""), sec.get("dist"),
                    collegial=sec.get("collegial", False))
        race.suffix = sec.get("suffix", "")
        race.pages = sec["pages"]
        race.note = sec.get("note", "")
        race.skip_team_ok = sec.get("skip_if_no_usports", False)
        y_min = sec.get("y_min", {})
        page_halves = {}
        for pg in range(sec["pages"][0], sec["pages"][1] + 1):
            src = ctx["full"] if pg in sec.get("full_pages", ()) else cells
            if pg not in src:
                continue
            pcfg = sec.get("page_cfg", {}).get(pg, sec["cfg"])
            if not pcfg.get("halves"):
                src[pg], slope = deskew(src[pg], pcfg)
                if slope:
                    race.deskewed = getattr(race, "deskewed", []) + [(pg, slope)]
            rows = anchored_rows(src[pg], pcfg, len(race.recs) + 1) if not pcfg.get("halves") else page_rows(src[pg])
            active = "start_re" not in sec or pg != sec["pages"][0] and sec.get("start_re_page") != pg
            if "start_re" in sec and pg == sec.get("start_re_page"):
                active = False
            for row in rows:
                if "end_re" in sec and pg == sec.get("end_re_page") and re.search(sec["end_re"], row.text):
                    break
                if "start_re" in sec and pg == sec.get("start_re_page") and not active:
                    if re.search(sec["start_re"], row.text):
                        active = True
                    continue
                if row.y < y_min.get(pg, 0):
                    continue
                cfg = sec.get("page_cfg", {}).get(pg, sec["cfg"])
                if cfg.get("halves"):
                    for hi, hcfg in enumerate(cfg["halves"]):
                        sub = Row([c for c in row.cells if hcfg["x"][0] <= c.x < hcfg["x"][1]]) if any(hcfg["x"][0] <= c.x < hcfg["x"][1] for c in row.cells) else None
                        if sub:
                            rec = mk_rec(sub, hcfg)
                            if rec and (rec.name or rec.place or rec.time_s is not None):
                                page_halves.setdefault((pg, hi), []).append(rec)
                else:
                    rec = mk_rec(row, cfg)
                    if rec and (rec.name or rec.place or rec.time_s is not None):
                        race.recs.append(rec)
        for k in sorted(page_halves):          # two-column pages read left column first, then right
            race.recs.extend(page_halves[k])
        races.append(race)
    return races, skipped


# ----------------------------------------------------------------------------------------------
# Part 7: run everything, write outputs
# ----------------------------------------------------------------------------------------------

def rescue_names(recs, pdf_path: Path, field: str = "name"):
    """Targeted re-OCR of name cells that every pass missed: crop the name column of that row at 5x and read it alone."""
    from PIL import Image
    todo = [r for r in recs if not getattr(r, field if field == "name" else "team_raw") and r.time_s is not None and (field == "name" or r.team_xr)]
    if not todo:
        return 0
    pdf = pdfium.PdfDocument(str(pdf_path))
    tmp = Path(tempfile.mkdtemp(prefix="rescue_"))
    man, pages = [], {}
    for i, r in enumerate(todo):
        if r.page not in pages:
            pages[r.page] = pdf.get_page(r.page - 1).render(scale=5.0).to_pil().convert("L")
        im = pages[r.page]
        W, H = im.size
        xr = r.name_xr if field == "name" else r.team_xr
        x0, x1 = max(0.0, xr[0] - 0.01), min(1.0, xr[1] + 0.02)
        y0, y1 = max(0.0, r.y - 0.0075), min(1.0, r.y + 0.0075)
        crop = im.crop((int(x0 * W), int(y0 * H), int(x1 * W), int(y1 * H)))
        canvas = Image.new("L", (crop.size[0] + 80, crop.size[1] + 80), 255)   # white margin helps Vision
        canvas.paste(crop, (40, 40))
        pth = tmp / f"r{i}.png"
        canvas.save(pth)
        man.append(f"{pth}\t{i}\t0\t1\t0\t1")
    mf = tmp / "m.tsv"
    mf.write_text("\n".join(man) + "\n")
    res = subprocess.run([str(OCR_DIR / "strip_ocr"), str(mf)], capture_output=True, text=True, check=True)
    got = defaultdict(list)
    for ln in res.stdout.splitlines():
        d = json.loads(ln)
        got[d["page"]].append(d)
    n = 0
    for i, r in enumerate(todo):
        cands = [d for d in got.get(i, []) if re.search(r"[A-Za-z]{2}", d["text"])]
        if cands:
            cy = 0.5
            best = min(cands, key=lambda d: abs((d["y"] + d["h"] / 2) - cy))
            txt = best["text"]
            txt = re.sub(r"^(?:\d{1,3}[.)]?\s+)+", "", txt).strip()
            if re.search(r"[A-Za-z]{2}", txt):
                if field == "name":
                    r.name = txt
                else:
                    r.team_raw = re.sub(r"^[FM]\s+", "", txt)
                r.notes.append(f"{field} recovered by targeted re-OCR (5x crop)")
                n += 1
    for p in tmp.glob("*"):
        p.unlink()
    tmp.rmdir()
    return n
