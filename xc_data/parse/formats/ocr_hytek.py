"""OCR route for the scanned 2010-2013 PDFs (Hy-Tek printouts). OCR cache: data/raw/ocr/bf_<stem>.jsonl, built with
xc_data/ocr/pdf_ocr (macOS Vision, scale 3). Lines are rebuilt from cell y-positions, then read with a Hy-Tek row regex.
Returns NR races (see rows.py) with ocr=True so the driver marks them; OCR text is never auto-corrected."""
from __future__ import annotations

import json
import re
import subprocess
from collections import defaultdict
from pathlib import Path

from xc_data.parse.formats import rows as B
from xc_data.parse.formats.rows import nr, row, ptime

ROOT = B.ROOT
OCR_DIR = ROOT / "data/raw/ocr"
from xc_data.parse.paths import OCR_BIN as PDF_OCR  # noqa: E402


PASSES = ((3, ""), (2, ".s2"), (4, ".s4"), (5, ".s5"))     # (scale, cache suffix)


def ocr_cache(pdf: Path, scale=3, suffix="") -> Path:
    out = OCR_DIR / f"bf_{pdf.stem}{suffix}.jsonl"
    if not out.exists():
        OCR_DIR.mkdir(parents=True, exist_ok=True)
        with open(out, "w") as fh:
            subprocess.run([str(PDF_OCR), str(pdf), str(scale)], stdout=fh, check=True)
    return out


USE_STRIPS = False      # strip passes fragment these Hy-Tek lines; the plain full-page pass reads them better
TIME_CAND = re.compile(r"^\d{1,2}\s*:\s*\d{2}(?:\s*[.:]\s*\d{1,2})?$")


def best_text(cell):
    """Reading of a cell merged over the three strip passes: if several passes read a time, take the most common
    time-shaped reading; otherwise the highest-confidence reading."""
    ts = [t.strip() for t, c in cell.cands if TIME_CAND.match(t.strip())]
    if ts:
        from collections import Counter
        return Counter(ts).most_common(1)[0][0]
    return cell.text


def cells_by_page(pdf: Path):
    from xc_data.parse.formats import ocr_scans as OP
    stem = pdf.stem
    if USE_STRIPS and (OCR_DIR / f"{stem}.strips.jsonl").exists():
        return OP.load_cells(stem)
    return None


def ocr_lines(pdf: Path, tol=0.0045, scale=3, suffix=""):
    cp = cells_by_page(pdf)
    pages = {}
    if cp is not None:
        for pg, cells in cp.items():
            cells = sorted(cells, key=lambda c: c.yc)
            rows = []
            for c in cells:
                if rows and abs(rows[-1]["y"] - c.yc) < tol:
                    rows[-1]["cells"].append(c)
                    rows[-1]["y"] = (rows[-1]["y"] + c.yc) / 2
                else:
                    rows.append(dict(y=c.yc, cells=[c]))
            pages[pg] = [" ".join(best_text(c) for c in sorted(r["cells"], key=lambda c: c.x)) for r in rows]
        return pages
    by = defaultdict(list)
    for ln in ocr_cache(pdf, scale, suffix).read_text().splitlines():
        r = json.loads(ln)
        by[r["page"]].append(r)
    for pg, cells in by.items():
        cells.sort(key=lambda c: c["y"] + c["h"] / 2)
        rows = []
        for c in cells:
            yc = c["y"] + c["h"] / 2
            if rows and abs(rows[-1]["y"] - yc) < tol:
                rows[-1]["cells"].append(c)
                rows[-1]["y"] = (rows[-1]["y"] + yc) / 2
            else:
                rows.append(dict(y=yc, cells=[c]))
        pages[pg] = [" ".join(c["text"] for c in sorted(r["cells"], key=lambda c: c["x"])) for r in rows]
    return pages


EV = re.compile(r"(?:Event\s*#?\s*\d+\s+|^#\d+\s+|^)(Women|Men|Girls|Boys|Female|Male)\w*\s+(?:(\d+)\s*[kK]|(\d+)\s*Meter)\S*\s*(?:Run)?\s*(?:CC)?\s*(.*)$", re.I)
TIME_OCR = re.compile(r"(\d{1,2})\s*:\s*(\d{2})(?:\s*[.:]\s*(\d{1,2}))?")
NAME_OCR = re.compile(r"([A-Za-z\u00C0-\u00FF][A-Za-z\u00C0-\u00FF'\u2019\.\-]*(?: [A-Za-z\u00C0-\u00FF'\u2019\.\-]+)*,\s*[A-Za-z\u00C0-\u00FF][A-Za-z\u00C0-\u00FF'\u2019\.\-]*(?: [A-Za-z\u00C0-\u00FF'\u2019\.\-]{1,}){0,1})")


def hytek_ocr_pass(pdf: Path, scale=3, suffix=""):
    races = {}
    cur = None
    last_key = None
    dup_seen = set()
    for pg, lines in sorted(ocr_lines(pdf, scale=scale, suffix=suffix).items()):
        for l in lines:
            l = l.strip().lstrip(".")
            m = EV.search(l)
            if not m and re.match(r"^(?:Event\s*#?\s*\d+|#\d+)\s", l) and not TIME_OCR.search(l):
                cur, last_key = None, None       # some other event (youth / age class): not read
                continue
            if m and not TIME_OCR.search(l):
                sx = "F" if m.group(1).lower() in ("women", "girls", "female") else "M"
                dist = float(m.group(2)) if m.group(2) else float(m.group(3)) / 1000
                div = (m.group(4) or "").strip()
                youth = m.group(1).lower() in ("girls", "boys") or re.search(r"pee ?wee|bantam|midget|youth|juven|junior|master|u\d\d|&\s*under", l, re.I)
                if youth:
                    cur = None
                    continue
                key = (sx, dist, div)
                if key in races and key != last_key:
                    cur = None               # a second copy of an event later in the file (Rankings, then Results): ignored
                    dup_seen.add(key)
                    last_key = key
                    continue
                if key not in races:
                    races[key] = nr(l, sx, dist, [], division=div, family="hytek_ocr")
                    races[key]["inferred"] = 0
                    races[key]["junk"] = 0
                cur = races[key]
                last_key = key
                continue
            if re.search(r"Team Scores", l):
                cur = None
                continue
            if cur is None:
                continue
            hm = re.search(r"(\d):(\d{2})\s*:\s*(\d{2})(?:\s*[.:]\s*(\d{1,2}))?", l)
            tm = list(TIME_OCR.finditer(l))
            if hm and hm.start() > 12 and (not tm or tm[-1].start() >= hm.start() - 1):
                body = l[:hm.start()].strip()
                secs_h = int(hm.group(1)) * 3600 + int(hm.group(2)) * 60 + int(hm.group(3)) + int((hm.group(4) or "0").ljust(2, "0")[:2]) / 100
                tm = None
            else:
                if not tm or tm[-1].start() < 12:
                    continue
                tm = tm[-1]
                body = l[:tm.start()].strip()
                secs_h = None
            nm = NAME_OCR.search(body)
            if not nm:
                continue
            lead = body[:nm.start()]
            ints = re.findall(r"\d+", lead)
            exp = (max([x["place"] for x in cur["rows"]] or [0])) + 1
            place = None
            bib = ""
            if ints:
                if int(ints[0]) == exp or (len(ints) >= 2 and "#" not in lead):
                    place = int(ints[0])
                    bib = ints[1] if len(ints) > 1 else ""
                else:
                    bib = ints[-1]
            if place is None:
                place = exp
                cur["inferred"] += 1
            tail = body[nm.end():].strip()
            name_full = nm.group(1)
            last_, first_ = [x.strip() for x in name_full.split(",", 1)]
            fw = first_.split()
            if len(fw) == 2 and not re.match(r"^\d{2}\b", tail):
                # is the 2nd word a first-name word or the start of the team? prefer the split whose team maps to a school
                t1 = (fw[1] + " " + tail).strip()
                import xc_data.teams as ST
                if ST.map_team(t1, "")[1] or ST.map_team(t1.replace("FX", "F.X."), "")[1] or not ST.map_team(tail, "")[1]:
                    name_full = f"{last_}, {fw[0]}"
                    tail = t1
            ym = re.match(r"^(\d{2})\s+(.*)$", tail)
            yr, team = (ym.group(1), ym.group(2)) if ym else ("", tail)
            if tm is None:
                secs, frlen = secs_h, 2
            else:
                fr = tm.group(3) or "0"
                frlen = len(tm.group(3) or "")
                secs = int(tm.group(1)) * 60 + int(tm.group(2)) + int(fr.ljust(2, "0")[:2]) / 100
            name = name_full
            last, first = [x.strip() for x in name.split(",", 1)]
            if re.search(r"[^A-Za-z\u00C0-\u00FF'\u2019\.\- ]", first + last):
                cur["junk"] += 1
            rr_ = row(place, f"{first} {last}", re.sub(r"^[^A-Za-z\u00C0-\u00FF]+", "", re.sub(r"[^A-Za-z\u00C0-\u00FF'\u2019\.\-/ ]", "", team)).strip(), secs, "FIN", bib, yr, first=first, last=last)
            rr_["_frlen"] = frlen
            rr_["_printed"] = place if (ints and place == int(ints[0])) else None
            cur["rows"].append(rr_)
    for k in dup_seen:
        races[k]["notes"].append("a second copy of this event later in the file was ignored (same race printed twice)")
    return list(races.values())


def hytek_ocr(pdf: Path):
    """Union of the OCR passes (scales 3, 2, 4, 5): Vision drops different lines at each scale, so rows are keyed on
    (race, surname, first name) and the reading with a full 2-digit hundredths is preferred. Places are then the rank
    by finish time (ties keep first-seen order); the printed place, where a pass read it, is compared with that rank."""
    merged = {}
    order = []
    for sc, suf in PASSES:
        try:
            rs = hytek_ocr_pass(pdf, sc, suf)
        except Exception:
            continue
        for r in rs:
            key = (r["sex"], r["dist"], r["division"])
            tgt = merged.get(key)
            if tgt is None:
                tgt = merged[key] = dict(race=r, rows={}, printed={})
                order.append(key)
            for x in r["rows"]:
                k = (re.sub(r"[^a-z]", "", x["last"].lower()), re.sub(r"[^a-z]", "", x["first"].lower()))
                old = tgt["rows"].get(k)
                if old is None or (x["_frlen"] == 2 and old["_frlen"] < 2):
                    tgt["rows"][k] = x
                if x["_printed"] is not None:
                    tgt["printed"].setdefault(k, x["_printed"])
    out = []
    for key in order:
        t = merged[key]
        race = t["race"]
        import difflib
        rows0 = sorted(t["rows"].values(), key=lambda x: (x["time_s"], x["name"]))
        rows, merged_n = [], 0
        for x in rows0:        # the same runner read differently by two passes: same time (or time within 0.7 s) and a similar name
            dup = next((y for y in reversed(rows[-6:]) if abs(y["time_s"] - x["time_s"]) <= 0.7 and
                        difflib.SequenceMatcher(None, y["name"].lower(), x["name"].lower()).ratio() >= 0.6), None)
            if dup is not None:
                merged_n += 1
                if x["_frlen"] == 2 and dup["_frlen"] < 2:
                    rows[rows.index(dup)] = x
                continue
            rows.append(x)
        agree = dis = 0
        for i, x in enumerate(rows, 1):
            k = (re.sub(r"[^a-z]", "", x["last"].lower()), re.sub(r"[^a-z]", "", x["first"].lower()))
            pp = t["printed"].get(k)
            if pp is not None:
                agree += pp == i
                dis += pp != i
            x["place"] = i
        for x in rows:
            x.pop("_frlen", None)
            x.pop("_printed", None)
        race["rows"] = rows
        race["notes"] = [n for n in race["notes"]] + [
            f"{merged_n} duplicate readings of the same runner merged", f"union of {len(PASSES)} OCR passes (scales {', '.join(str(a) for a, _ in PASSES)}); places = rank by finish time; printed place read for {agree + dis} rows: {agree} agree, {dis} differ (a differing printed place usually means a row OCR missed in every pass or two times that tie)",
            "hundredths digit unreliable in OCR (a dropped last digit is padded with 0): treat times as good to 0.1 s"]
        race["ocr_agree"], race["ocr_dis"] = agree, dis
        out.append(race)
    return out


def parse(path: Path, meet_id: str, meet_type: str):
    if path.name.startswith("2011-results-quebec"):
        rs = plaines2011(path)
        return [r for r in rs if r["rows"]], ["collegial 4k/8k lists (pages 3-4) and the open 'Circuit des couleurs' lists (pages 5-6) not parsed (CCAA deferred; open lists have no school column)"]
    rs = hytek_ocr(path)
    for r in rs:
        r["notes"].append("OCR (macOS Vision, scale 3) of a scanned Hy-Tek printout; text not auto-corrected")
        if r.get("inferred"):
            r["notes"].append(f"{r['inferred']} rows had no readable place number; place taken as previous place + 1")
    return [r for r in rs if r["rows"]], []


# ------------------------------------------------------------------ Cross-Country des Plaines 2011 (Quebec Chrono list; PDF text layer is garbled, so OCR)
class _C:
    """minimal cell for the plain full-page OCR records"""
    def __init__(self, r):
        self.page, self.x, self.y, self.w, self.h, self.text = r["page"], r["x"], r["y"], r["w"], r["h"], r["text"]
        self.cands = [(r["text"], r["conf"])]
        self.yc = r["y"] + r["h"] / 2


def plaines2011(pdf: Path):
    by = defaultdict(list)
    for ln in ocr_cache(pdf).read_text().splitlines():
        r = json.loads(ln)
        by[r["page"]].append(_C(r))
    races = []
    for pg in (1, 2):                     # universitaire 8 km (men), 4 km (women); pages 3-6 are collegial / open lists
        cells = sorted(by[pg], key=lambda c: c.yc)
        hdr = " ".join(c.text for c in cells if c.y < 0.2)
        m = re.search(r"UNIVERSITAIRE\s+(\d+)\s*KM", hdr, re.I)
        dist = float(m.group(1)) if m else None
        hx = {}
        for c in cells:
            t = c.text.strip().lower()
            if 0.15 < c.y < 0.36 and t in ("rang", "nom", "ville", "no", "sexe") and t not in hx:
                hx[t] = c.x
        rows, cur = [], None
        for c in cells:
            if cur is not None and abs(cur["y"] - c.yc) < 0.0042:
                cur["cells"].append(c)
            else:
                cur = dict(y=c.yc, cells=[c])
                rows.append(cur)
        nom, ville = hx.get("nom", 0.12), hx.get("ville", 0.38)
        lastx = (nom + ville) / 2 - 0.02
        recs, sexes, inferred, last_pl = [], [], 0, 0
        for r in rows:
            col = defaultdict(list)
            for c in sorted(r["cells"], key=lambda c: c.x):
                x, t = c.x, c.text.strip()
                if TIME_CAND.match(t):
                    k = "time"
                elif x < nom - 0.03 and re.fullmatch(r"\d{1,3}", t):
                    k = "rang"
                elif x < nom - 0.03:
                    continue
                elif x < lastx:
                    k = "first"
                elif x < ville - 0.02:
                    k = "last"
                elif t in ("F", "H", "M"):
                    k = "sexe"
                elif re.fullmatch(r"\d{1,4}", t):
                    k = "no"
                elif x < ville + 0.17:
                    k = "ville"
                else:
                    k = "gr"
                col[k].append(t)
            j = lambda k: " ".join(col.get(k, [])).strip()
            rang, first, last, ville_, no, sx, tt = j("rang"), j("first"), j("last"), j("ville"), j("no"), j("sexe"), j("time")
            if not first or not ville_ or not last:
                continue
            mt = re.match(r"^(\d{1,2}):(\d{2})(?:\.(\d))?$", tt.replace(" ", ""))
            if mt:
                secs = int(mt.group(1)) * 60 + int(mt.group(2)) + (int(mt.group(3)) / 10 if mt.group(3) else 0)
                if rang:
                    pl = int(rang)
                else:
                    pl, inferred = last_pl + 1, inferred + 1
                last_pl = pl
                st = "FIN"
            elif "DNF" in " ".join(sum(col.values(), [])):
                secs, st, pl = None, "DNF", None
            else:
                continue
            sexes.append(sx)
            recs.append(row_(pl, first, last, ville_, secs, st, no, ""))
        if recs:
            sexv = max(set(sexes), key=sexes.count) if sexes else ""
            sex = "F" if sexv.startswith("F") else "M"
            notes = ["OCR (macOS Vision, scale 3); PDF text layer is unreadable (unmapped glyphs); header: CROSS COUNTRY DES PLAINES - ROUGE ET OR INVITATION, 8 OCTOBRE 2011"]
            if inferred:
                notes.append(f"{inferred} rows had no readable rank cell; place taken as previous place + 1 (list is in finish order)")
            races.append(nr(f"UNIVERSITAIRE {dist:g}KM (page {pg})", sex, dist, recs, notes, family="plaines2011_ocr"))
    return races


def row_(pl, first, last, ville, secs, st, no, age):
    return row(pl, f"{first} {last}", ville, secs, st, no, age, first=first, last=last)
