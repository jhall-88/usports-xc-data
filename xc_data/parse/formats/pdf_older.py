"""Older PDF layouts (2010-2013: RSEQ official, AUS, StFX, Brock, ruler/regex tables). Returns NR race dicts (see rows.py)."""
from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

import pdfplumber

from xc_data.parse.formats import rows as B
from xc_data.parse.formats.rows import nr, row, ptime
from xc_data.parse.formats import text_blocks as BH

CACHE = Path(os.environ.get("BF_CACHE", os.path.join(tempfile.gettempdir(), "bf_pdf_cache")))


def load_pages(path: Path):
    """(plain_pages, layout_pages) lists of text; cached on disk keyed by path+mtime+size."""
    CACHE.mkdir(parents=True, exist_ok=True)
    key = f"{path.stem}_{int(path.stat().st_mtime)}_{path.stat().st_size}"
    cp = CACHE / (re.sub(r"[^A-Za-z0-9_.-]", "_", key) + ".txt")
    if cp.exists():
        raw = cp.read_text()
        plain, lay = raw.split("\n\x1e\n", 1)
        return plain.split("\n\f\n"), lay.split("\n\f\n")
    with pdfplumber.open(path) as pdf:
        plain = [pg.extract_text() or "" for pg in pdf.pages]
        lay = [pg.extract_text(layout=True) or "" for pg in pdf.pages]
    cp.write_text("\n\f\n".join(plain) + "\n\x1e\n" + "\n\f\n".join(lay))
    return plain, lay


# ------------------------------------------------------------------ RSEQ official PDFs (rseq-stats.ca / sportetudiant-stats.com)
RSEQ_OFF = re.compile(r"^(?P<pl>\d+|HC)\s+(?P<bib>\d+)\s+(?P<last>[^,]+?),\s*(?P<first>.+?)\s+(?P<yob>\d{4})\s+(?P<team>\S.*?)\s+"
                      r"(?P<t>\d{1,2}:\d{2}(?:[.,]\d)?)(?:\s+(?P<elig>E\d|R|HC|\S{1,3}))?(?:\s+(?P<bn>\d+))?\s*$")


def rseq_official(plain_pages):
    text = "\n".join(plain_pages)
    head = " ".join(text.split("\n")[:3])
    m = re.search(r"Universitaire\s+(Masculin|F[eé]minin)\s*\((\d+)\s*km\)", text, re.I)
    sex = ("F" if m.group(1).lower().startswith("f") else "M") if m else None
    dist = float(m.group(2)) if m else None
    rows = []
    hc = 0
    for l in text.split("\n"):
        mm = RSEQ_OFF.match(l.strip())
        if not mm:
            continue
        d = mm.groupdict()
        t = ptime(d["t"])
        if d["pl"] == "HC":
            hc += 1
            continue
        rows.append(row(int(d["pl"]), f"{d['first']} {d['last']}", d["team"], t, "FIN", d["bib"], d["elig"] or "",
                        first=d["first"].strip(), last=d["last"].strip()))
    notes = [f"header: {head[:120]}"]
    if hc:
        notes.append(f"{hc} hors-concours rows without an official place skipped")
    return [nr(m.group(0) if m else "RSEQ", sex, dist, rows, notes, family="rseq_official")]


# ------------------------------------------------------------------ AUS / UNB-STU style (bib place [..] time name team team ..)
AUS_ROW = re.compile(r"^(?P<bib>\d{2,4})\s+(?P<pl>\d+)\s+(?P<mid>(?:\d+\s+){0,2})(?P<t>(?:\d{1,2}:)?\d{1,2}:\d{2}(?:\.\d)?|DNF|DNS|DQ)\s+(?P<rest>\S.*)$")
AUS_HEAD = re.compile(r"^(WOMEN|MEN)\s*'?S?\s*(\d+)\s*km", re.I)


def _aus_split(rest, order):
    toks = rest.split()
    while toks and toks[-1] == "0":
        toks.pop()
    if len(toks) < 3:
        return None
    team = toks[-1]
    k = 0
    while len(toks) - k >= 2 and (toks[-1 - k] == team or toks[-1 - k] in (team + "-R", team + "-r")):
        k += 1
    if k >= 2:
        body = toks[:len(toks) - k]
        team_s = team
    else:
        # no repeat: 'Montreal Endurance', 'Ind.' ... take the last token as the team
        body = toks[:-1]
        team_s = team
        if len(body) >= 3 and body[-1][:1].isupper() and body[-2][:1].isupper() and order == "FL" and len(body) > 3:
            pass
    name = " ".join(body)
    if order == "LF":
        first, last = body[-1], " ".join(body[:-1])
    else:
        first, last = body[0], " ".join(body[1:])
    return name, team_s, first, last


def aus_pdf(plain_pages, order="FL", default_dist=None, seq_places=False):
    races, cur = [], None
    for pg in plain_pages:
        for l in pg.split("\n"):
            s = l.strip()
            mh = AUS_HEAD.match(s) or re.match(r"^(WOMEN|MEN)\s*(\d+)\s*Course", s, re.I)
            if mh:
                sx = "F" if mh.group(1).upper() == "WOMEN" else "M"
                lab = f"{mh.group(1).upper()} {mh.group(2)}km"
                if cur is None or cur["title"] != lab:
                    cur = next((r for r in races if r["title"] == lab), None)
                    if cur is None:
                        cur = nr(lab, sx, float(mh.group(2)), [], family="aus_pdf")
                        races.append(cur)
                continue
            if seq_places:
                m2 = re.match(r"^(?P<bib>\d{1,4})\s+(?:(?P<pl>\d+)\s+)?(?P<t>(?:\d{1,2}:)?\d{1,2}:\d{2}(?:\.\d)?)\s+(?P<rest>\S.*)$", s)
                if m2 and cur is not None:
                    d = m2.groupdict()
                    toks = d["rest"].split()
                    while toks and toks[-1] == "0":
                        toks.pop()
                    team = toks[-1]
                    while len(toks) > 2 and toks[-2] == team:
                        toks.pop()
                    body = toks[:-1]
                    cur["rows"].append(row(len(cur["rows"]) + 1, " ".join(body), team, ptime(d["t"]), "FIN", d["bib"]))
                continue
            m = AUS_ROW.match(s)
            if m and cur is not None:
                d = m.groupdict()
                sp = _aus_split(d["rest"], order)
                if not sp:
                    continue
                name, team, first, last = sp
                if order == "LF":
                    name = f"{first} {last}"
                if d["t"] in ("DNF", "DNS", "DQ"):
                    cur["rows"].append(row(None, name, team, None, d["t"], d["bib"], first=first, last=last))
                else:
                    cur["rows"].append(row(int(d["pl"]), name, team, ptime(d["t"]), "FIN", d["bib"], first=first, last=last))
    if seq_places:
        for r in races:
            r["notes"].append("source's Place column is the team-scoring place (blank for non-scorers); overall places derived from finish order as printed")
    return [r for r in races if r["rows"]]


# ------------------------------------------------------------------ StFX 2012 ('COURSE F. NAME L. NAME TEAM PLACE TIME')
STFX = re.compile(r"^(?P<d>\d+(?:\.\d+)?)\s*km\s+(?P<name>\S.*?)\s+(?P<team>[A-Za-z.\-' ]{1,18}?)\s+(?P<pl>\d+)\s+(?P<t>\d{1,2}[:.]\d{1,2})\s*$", re.I)


def _mmss(t):
    m = re.fullmatch(r"(\d{1,2})[:.](\d{1,2})", t)
    mi, se = m.group(1), m.group(2)
    if len(se) == 1:
        se += "0"          # Excel dropped the trailing zero (26.3 = 26:30)
    return int(mi) * 60 + int(se)


def stfx2012(plain_pages):
    races, cur = [], None
    for pg in plain_pages:
        for l in pg.split("\n"):
            s = l.strip()
            m = re.match(r"^(WOMEN|MEN)'?S\s+INDIVIDUAL", s, re.I)
            if m:
                lab = s
                sx = "F" if m.group(1).upper() == "WOMEN" else "M"
                cur = next((r for r in races if r["title"] == lab), None)
                if cur is None:
                    cur = nr(lab, sx, None, [], family="stfx2012")
                    races.append(cur)
                continue
            m = STFX.match(s)
            if m and cur is not None:
                d = m.groupdict()
                toks = (d["name"] + " " + d["team"]).split()
                # team = last token (abbreviation) unless the regex already isolated it
                team = toks[-1]
                name = " ".join(toks[:-1])
                cur["dist"] = float(d["d"])
                cur["rows"].append(row(int(d["pl"]), name, team, _mmss(d["t"]), "FIN"))
    for r in races:
        if r["sex"] == "M":
            r["notes"].append("men's times printed mm.ss with Excel-dropped zeros (26.3 read as 26:30)")
    return [r for r in races if r["rows"]]


# ------------------------------------------------------------------ generic ruler-table (fixed-width with ===== rule line)
def ruler_races(lay_pages, head_re, colspec, name_order="FL", dist_re=r"(\d+(?:[.,]\d+)?)\s*km", family="ruler", title_fn=None,
                default_dist=None):
    """colspec: dict field->column index (fields: place, bib, name, team, time, last, first).  head_re: regex with a
    group whose text gives the sex ('Hommes'/'Femmes'/'Men'/'Women'/...). Races change at each heading match."""
    races, cur, spans = [], None, None
    dist = None
    for pg in lay_pages:
        for l in pg.split("\n"):
            md = re.search(dist_re, l, re.I)
            if md and not re.search(r"\d:\d\d", l):
                dist = float(md.group(1).replace(",", "."))
            mh = head_re.search(l)
            if mh:
                sx = BH.sex_of(mh.group(1))
                key = title_fn(mh) if title_fn else re.sub(r"\s+", " ", l.strip())
                cur = next((r for r in races if r["title"] == key), None)
                if cur is None:
                    cur = nr(key, sx, dist or default_dist, [], family=family)
                    races.append(cur)
                spans = None
                continue
            if re.match(r"^\s*=+(\s+=+)+\s*$", l):
                spans = [(m.start(), m.end()) for m in re.finditer(r"=+", l)]
                continue
            if cur is None or spans is None:
                continue
            cells = [l[a:(b if i < len(spans) - 1 else len(l))].strip() if a < len(l) else "" for i, (a, b) in enumerate(spans)]
            # last column may be wider than the rule; use the rest of the line
            g = lambda k: cells[colspec[k]] if k in colspec and colspec[k] < len(cells) else ""
            pl = g("place")
            if not pl.isdigit():
                continue
            t = ptime(g("time")) if g("time") else None
            if t is None:
                continue
            yr_ = g("yr")
            if "last" in colspec:
                first, last = g("first"), g("last")
                nm = f"{first} {last}".strip()
                cur["rows"].append(row(int(pl), nm, g("team"), t, "FIN", g("bib"), yr_, first=first, last=last))
            else:
                cur["rows"].append(row(int(pl), g("name"), g("team"), t, "FIN", g("bib"), yr_))
    return [r for r in races if r["rows"]]


# ------------------------------------------------------------------ RSEQ 2012 (Trackie 'Championnat provincial ... resultats', one page per sex)
RSEQ12 = re.compile(r"^(?P<pl>\d+)\s+(?P<name>\S.*?)\s+(?P<age>\d{2})\s+(?P<team>(?:U\.?|Uni\.?|C[eé]gep|Coll\S*)\s*\S.*?)\s+(?P<t>\d{1,2}:\d{2}(?:[.,]\d)?)(?:\s|$)")


def rseq2012(plain_pages):
    races = []
    for pg in plain_pages:
        ls = pg.split("\n")
        m = next((re.search(r"Cross-country\s+(masculin|f[eé]minin)\s*\((\d+)\s*km\)", l, re.I) for l in ls[:6]
                  if re.search(r"Cross-country\s+(masculin|f[eé]minin)", l, re.I)), None)
        if not m:
            continue
        sx = "M" if m.group(1).lower().startswith("m") else "F"
        rows = []
        for l in ls:
            mm = RSEQ12.match(l.strip())
            if mm:
                d = mm.groupdict()
                rows.append(row(int(d["pl"]), d["name"], d["team"], ptime(d["t"]), "FIN", "", d["age"]))
        races.append(nr(m.group(0), sx, float(m.group(2)), rows, ["header: Résultats du Championnat Provincial Universitaire 2012"], family="rseq2012"))
    return races


# ------------------------------------------------------------------ generic layout-regex races (heading regex + row regex with named groups)
def regex_races(pages, head_re, row_re, title_fn, family="layout_regex", dist=None, time_fn=None):
    races, cur = [], None
    for pg in pages:
        for l in pg.split("\n"):
            mh = head_re.search(l)
            if mh:
                key = title_fn(mh)
                sx = BH.sex_of(mh.group("sex") if "sex" in head_re.groupindex else mh.group(1))
                cur = next((r for r in races if r["title"] == key), None)
                if cur is None:
                    cur = nr(key, sx, dist, [], family=family)
                    races.append(cur)
                continue
            if cur is None:
                continue
            m = row_re.match(l.rstrip())
            if not m:
                continue
            d = m.groupdict()
            t = (time_fn or ptime)(d["t"])
            if t is None:
                continue
            name = re.sub(r"\s+", " ", d["name"]).strip().replace("\\'", "'")
            if d.get("last") is not None:
                first, last = d["name"].strip(), d["last"].strip()
                name = f"{first} {last}"
                cur["rows"].append(row(int(d["pl"]), name, d.get("team") or "", t, "FIN", d.get("bib") or "", d.get("yr") or "", first=first, last=last))
            else:
                cur["rows"].append(row(int(d["pl"]), name, d.get("team") or "", t, "FIN", d.get("bib") or "", d.get("yr") or ""))
    return [r for r in races if r["rows"]]


# ------------------------------------------------------------------ Brock Open 2011 / 2012 (Place Score [Bib#] Last First Affiliation Time)
def brock_old(plain_pages, year):
    text = "\n".join(plain_pages)
    races, cur = [], None
    sec = 0
    for l in text.split("\n"):
        s = l.strip()
        mh = re.search(r"(Individual Results:\s*(Women|Men)|(MENS|WOMENS)\s+RESULTS)", s, re.I)
        if mh:
            w = (mh.group(2) or mh.group(3) or "").lower()
            cur = nr(s, "F" if w.startswith("w") else "M", None, [], family="brock_old")
            races.append(cur)
            continue
        if re.match(r"^Place\s+Score", s):
            if cur is None or (year == 2011 and cur["rows"]):
                # 2011 prints the heading only above the men's list; the second 'Place Score ...' header opens the women's list
                cur = nr("Brock Open 2011 " + ("men" if not races else "women"), "M" if not races else "F", None, [], family="brock_old")
                races.append(cur)
            continue
        if re.match(r"^(Place\s+Team|Team Results)", s):
            cur = None
            continue
        if cur is None:
            continue
        m = re.match(r"^(?P<pl>\d+)\s+(?:(?P<a>\d+)\s+)?(?:(?P<b>\d+)\s+)?(?P<last>\S+)\s+(?P<first>\S+)\s+(?P<team>\S.*?)\s+(?P<t>\d{1,2}:\d{2}(?:\.\d)?)$", s)
        if m:
            d = m.groupdict()
            cur["rows"].append(row(int(d["pl"]), f"{d['first']} {d['last']}", d["team"], ptime(d["t"]), "FIN", d["b"] or (d["a"] if year == 2011 and d["a"] and int(d["a"]) > 99 else ""), first=d["first"], last=d["last"]))
    for r in races:
        r["notes"].append("distance and sex heading not both stated per list in source; sex from heading/order (men's list first in 2011)" if year == 2011 else "distance not stated in source")
    return [r for r in races if r["rows"]]


# ------------------------------------------------------------------ Stewart Memorial XC 2013 (Place Comp# Name Time Club)
def stewart2013(plain_pages):
    races, cur = [], None
    for l in "\n".join(plain_pages).split("\n"):
        s = l.strip()
        if s in ("Men", "Women"):
            cur = next((r for r in races if r["title"] == s), None) or nr(s, "M" if s == "Men" else "F", None, [], family="stewart2013")
            if cur not in races:
                races.append(cur)
            continue
        if re.search(r"CanWest Team Results", s):
            cur = None
            continue
        if cur is None:
            continue
        m = re.match(r"^(?P<pl>\d+)\s+(?P<bib>\d+)\s+(?P<name>\S.*?)\s+(?P<t>\d{1,2}:\d{2}(?:\.\d)?)(?:\s+(?P<team>\S.*))?$", s)
        if m:
            d = m.groupdict()
            cur["rows"].append(row(int(d["pl"]), d["name"], d["team"] or "", ptime(d["t"]), "FIN", d["bib"]))
    return [r for r in races if r["rows"]]
