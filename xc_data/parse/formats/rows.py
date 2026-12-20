"""Rows, race dicts, time parsing and race checks for the 2010-2013 layouts (part backfill, parts/backfill.py).

Every family parser (pdf_older.py, text_blocks.py, adapters around the pdf_lines/pdf_layout/html_pages readers) returns a list of
"NR" race dicts:

    dict(title, sex, dist (km|None), division, rows=[row], notes=[str], src=<file>, family=<str>, max_place=<int|None>)
    row = dict(place|None, name, first|None, last|None, team, time_s|None, status, bib, yr)

The backfill part maps teams, validates and writes. Nothing here writes to disk.
"""
from __future__ import annotations

import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

from xc_data.parse.paths import ROOT
from xc_data.teams import map_team, normalise_team
from xc_data.parse.formats import pdf_layout_common as PB
from xc_data.parse.formats import pdf_lines_common as PA

TIME_TOK = re.compile(r"^(?:\d{1,2}:)?\d{1,2}:\d{2}(?:[.,]\d{1,3})?$")


def ptime(s):
    """'24:24.95' / '1:05:30' / '31:05' / '24,5' -> seconds or None."""
    if s is None:
        return None
    s = str(s).strip().lstrip("Xx").rstrip("*").replace(",", ".")
    m = re.fullmatch(r"(?:(\d{1,2}):)?(\d{1,2}):(\d{2})(?:\.(\d{1,3}))?", s)
    if not m:
        return None
    h = int(m.group(1) or 0)
    mi, se = int(m.group(2)), int(m.group(3))
    if se >= 60:
        return None
    fr = float("0." + m.group(4)) if m.group(4) else 0.0
    return h * 3600 + mi * 60 + se + fr


def split_name(raw):
    return PB.split_name(raw)


def row(place, name, team, time_s, status="FIN", bib="", yr="", first=None, last=None):
    name = re.sub(r"\s+", " ", (name or "").replace("\xa0", " ")).strip()
    if first is None and last is None:
        first, last = split_name(name)
    return dict(place=place, name=name, first=first, last=last, team=re.sub(r"\s+", " ", (team or "").strip()),
                time_s=time_s, status=status, bib=str(bib or ""), yr=str(yr or ""))


def nr(title, sex, dist, rows, notes=None, division="", family="", src="", max_place=None):
    return dict(title=title, sex=sex, dist=dist, division=division, rows=rows, notes=list(notes or []),
                family=family, src=src, max_place=max_place)


# ---------------------------------------------------------------- adapters for the older parsers' objects
def from_pdfA_race(r, family=""):
    rows = [row(x.place, x.name_raw, x.team_raw, x.time_s, x.status, x.bib, x.year, x.first, x.last) for x in r.rows]
    return nr(r.label or "", r.sex, r.distance_km, rows, r.notes, r.division, family)


def from_html_race(r, family=""):
    rows = [row(x["place"], x["name_raw"], x["team_raw"], x["time_s"], x["status"], x["bib"], x["year_of_eligibility"],
                x["first"], x["last"]) for x in r.rows]
    return nr(r.title or "", r.sex, r.dist, rows, r.notes, getattr(r, "division", ""), family)


# ---------------------------------------------------------------- team mapping
def map_any(raw, slug, meet_type=""):
    """(code, is_usports, how). map_team -> pdfB variant/prefix rules -> pdfA local supplements."""
    raw = (raw or "").strip()
    if not raw:
        return "", 0, "blank"
    code, us, how = PB.resolve_team(raw, slug)
    if us:
        return code, int(us), how
    c2, u2 = PA.map_team2(raw, slug)
    if u2:
        return c2, int(u2), "pdfA-local"
    return "", 0, "none"


# ---------------------------------------------------------------- race kind filters
YOUTH_RE = PB.YOUTH_RE
COLLEGIAL_RE = PB.COLLEGIAL_RE
COLLEGE_TEAM_RE = PB.COLLEGE_TEAM_RE


# ---------------------------------------------------------------- validation
def check_places(places, times=None):
    """Tie-aware 1..n check. Returns (ok, notes).  places: list of ints (finishers with places, in source order)."""
    cnt = Counter(places)
    missing, ahead = [], 0
    for p in sorted(cnt):
        if p != ahead + 1:
            missing.append(p)
        ahead += cnt[p]
    return (not missing), missing


def validate_race(rows, dist_km, sex, file_text="", max_place=None, family=""):
    """rows: final-format row dicts (place int|None, time_s float|None, status, name_raw, first, last).
    Returns (status, notes)."""
    notes = []
    status = "ok"
    if not rows:
        return "failed", ["no rows parsed"]
    fin = [r for r in rows if r["status"] == "FIN"]
    placed = [r for r in fin if r["place"] is not None]
    places = [r["place"] for r in placed]
    # --- places 1..n
    if places:
        ok, missing = check_places(places)
        ties = len(places) - len(set(places))
        if ties:
            notes.append(f"{ties} tied place rows in source")
        if not ok:
            status = "partial"
            notes.append(f"place sequence breaks at {len(missing)} places (e.g. {missing[:6]}; max {max(places)}, {len(places)} placed)")
    else:
        status = "partial"
        notes.append("no numeric places")
    unplaced = [r for r in fin if r["place"] is None]
    if unplaced:
        if places and check_places(places)[0] and all(r["time_s"] is not None for r in unplaced):
            notes.append(f"{len(unplaced)} timed finishers without a place number in source (exhibition / unscored rows); placed rows run 1..{len(places)}")
        else:
            status = "partial"
            notes.append(f"{len(unplaced)} finishers without a place")
    # --- time order
    seq = sorted(placed, key=lambda r: r["place"])
    tl = [(r["place"], r["time_s"]) for r in seq if r["time_s"] is not None]
    bad = [(a[0], b[0]) for a, b in zip(tl, tl[1:]) if b[1] < a[1] - 0.06]
    if bad:
        status = "partial"
        notes.append(f"times decrease with place at {len(bad)} rows (first after place {bad[0][0]})")
    # --- range
    outr = [r for r in fin if r["time_s"] is not None and not (600 <= r["time_s"] <= 4000)]
    if outr:
        status = "partial"
        notes.append(f"{len(outr)} times outside 600-4000 s (first {outr[0]['time_s']} at place {outr[0]['place']})")
    if not any(r["time_s"] is not None for r in fin):
        status = "partial"
        notes.append("no finish times in source")
    # --- winner plausibility
    ts = [r["time_s"] for r in fin if r["time_s"] is not None]
    if ts and dist_km:
        w = min(ts)
        pace = w / dist_km
        lo, hi = (150, 290) if sex == "M" else (165, 340)
        if not (lo <= pace <= hi):
            status = "partial"
            notes.append(f"winner {w:.1f}s for {dist_km} km implausible ({pace:.0f} s/km)")
    elif not dist_km:
        notes.append("distance not stated in source")
    # --- names
    nameless = [r for r in rows if not (r["name_raw"] or "").strip()
                or not ((r["first"] or "").strip() or (r["last"] or "").strip())]
    if nameless:
        status = "partial"
        notes.append(f"{len(nameless)} rows with missing name")
    nofirst = [r for r in rows if (r["last"] or "").strip() and not (r["first"] or "").strip()]
    if nofirst:
        notes.append(f"{len(nofirst)} rows with a single-token name (first blank)")
    keys = Counter((normalise_team(r["first"]), normalise_team(r["last"])) for r in rows
                   if (r["first"] or "").strip() and (r["last"] or "").strip())
    dups = [k for k, c in keys.items() if c > 1]
    if dups:
        status = "partial"
        notes.append(f"DUPLICATE first+last in race: {len(dups)} (e.g. {' '.join(dups[0])}); kept as printed")
    # --- completeness
    n_fin = len(fin)
    if places:
        mx = max(places)
        # n_finishers (rows with a place) vs highest printed place
        if len(places) < mx - 0 and not (ties and len(places) >= mx - ties):
            status = "partial"
            notes.append(f"COMPLETENESS: {len(places)} placed finishers but highest place {mx}")
    if max_place is not None and places and max_place > max(places):
        status = "partial"
        notes.append(f"COMPLETENESS: source prints place {max_place}, parsed highest {max(places)}")
    if file_text:
        cands = []
        for pat in (r"(\d{2,4})\s+(?:finishers|runners finished|participants|athletes)\b",
                    r"(?:finishers|participants|athletes|runners)\s*[:=]\s*(\d{2,4})\b",
                    r"(?:Nombre d'?(?:athl[eè]tes|coureurs)[^:\n]{0,60}:)\s*(\d{2,4})"):
            cands += [int(x) for x in re.findall(pat, file_text, re.I)]
        big = [c for c in cands if c > n_fin and c <= 2.5 * n_fin]
        if big and family != "rseq":
            notes.append(f"NOTE: file mentions {max(big)} finishers/participants; parsed {n_fin} (may be other races in file)")
    return status, notes


def fmt_t(x):
    if x is None:
        return ""
    m, s = divmod(x, 60)
    return f"{int(m)}:{s:05.2f}"


def repair_wrapped_places(rows):
    """Some Hy-Tek PDFs print only the last digit of the place (11 -> '1'). When the printed places of the timed
    finishers (in source order) equal i mod 10 (10 for multiples of 10) throughout and times never decrease, restore
    the true places from the row order. Returns a note or None. rows: NR rows (place, time_s, status)."""
    fin = [x for x in rows if x["status"] == "FIN" and x["place"] is not None and x["time_s"] is not None]
    if len(fin) < 12:
        return None
    if check_places([x["place"] for x in fin])[0]:
        return None
    fin = sorted(fin, key=lambda x: x["time_s"])      # the shared parser re-sorts rows by printed place; time order = finish order
    for mod in (10, 100):
        if all(x["place"] == ((i % mod) or mod) for i, x in enumerate(fin, 1)):
            for i, x in enumerate(fin, 1):
                x["place"] = i
            rows.sort(key=lambda x: (x["place"] is None, x["place"] or 0))
            return f"source prints only the last {1 if mod == 10 else 2} digit(s) of the place (11 shows as '1'); places restored from row order (printed values match i mod {mod} for all {len(fin)} finishers)"
    return None
