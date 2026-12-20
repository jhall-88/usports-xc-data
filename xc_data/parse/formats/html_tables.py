"""Parsers for result pages built from HTML tables.

Families: Speed River team-listing pages (men.htm, cis15mt.htm ...), Speed River
overall lists (dm19.htm), Startline Timing (racedaytiming.com import), RaceDay
"Individual Results" pages, TFRRS.
"""
from __future__ import annotations

import re
from bs4 import BeautifulSoup

from xc_data.parse.formats.html_common import (Race, make_row, parse_time, read_text, sex_from, dist_from,
                         is_team_string)


def _cells(tr):
    return [re.sub(r"\s+", " ", c.get_text(" ", strip=True)).strip() for c in tr.find_all(["td", "th"])]


def _soup(path):
    return BeautifulSoup(read_text(path), "lxml")


# ---------------------------------------------------------------- Speed River team listing
def speedriver_team(path, sex_hint=None, slug_=""):
    """One big table: per team a 'Team - X' row, a header row, runner rows.
    Overall place is only given to scorers, so places are derived from time order
    and checked against the printed places."""
    s = _soup(path)
    t = s.find("table")
    title = ""
    for tr in t.find_all("tr"):
        c = _cells(tr)
        if c and c[0].startswith("Final Team Results"):
            title = c[0]
        if len(c) > 1 and not c[0]:
            pass
    heads = [x for x in s.get_text("|", strip=True).split("|")[:14]]
    page_title = (s.title.get_text(strip=True) if s.title else "")
    sub = ""
    rows_t = t.find_all("tr")
    for tr in rows_t[:4]:
        c = _cells(tr)
        if c and c[0] and not c[0].startswith("Final Team"):
            sub = c[0]
            break
    sex = sex_from(title + " " + sub, sex_hint)
    dist = dist_from(sub)
    race = Race(title=f"{page_title} | {title} | {sub}", sex=sex, dist=dist)
    team = None
    cols = None
    explicit = []   # (time, printed place) for sanity check
    runners = []
    for tr in rows_t:
        c = _cells(tr)
        if not c:
            continue
        m = re.match(r"Team - (.*)", c[0])
        if m:
            team = m.group(1).strip()
            cols = None
            continue
        if "Name" in c and "Bib No" in c:
            cols = c
            continue
        if team is None or cols is None or len(c) < 4:
            continue
        # data row: columns are offset by the leading blank '#'/pos column
        d = dict(zip(cols, c)) if len(c) == len(cols) else None
        if d is None:
            # header may have a leading empty cell dropped; align from the right
            off = len(c) - len(cols)
            d = dict(zip(cols, c[off:])) if off > 0 else dict(zip(cols[-len(c):], c))
        name = d.get("Name", "")
        t_s = parse_time(d.get("Time", ""))
        if not name or t_s is None:
            continue
        oa = d.get("O'All Place", "")
        m2 = re.match(r"\(?(\d+)\)?$", oa)
        yr = d.get("Eligi") or d.get("Elegi") or ""
        runners.append((t_s, name, team, d.get("Bib No", ""), yr, int(m2.group(1)) if m2 else None))
    runners.sort(key=lambda r: r[0])
    printed = []
    for i, (t_s, name, tm, bib, yr, pp) in enumerate(runners, 1):
        race.rows.append(make_row(i, name, tm, t_s, bib=bib, year=yr, meet_slug=slug_))
        if pp is not None:
            printed.append(pp)
    mism = sum(1 for a, b in zip(printed, printed[1:]) if b < a)
    n_unprinted = len(runners) - len(printed)
    if n_unprinted:
        race.notes.append(f"{n_unprinted} of {len(runners)} runners have no printed overall place "
                          f"(non-scorers / incomplete teams); last derived place {len(runners)} vs last printed {max(printed) if printed else 'n/a'}")
    race.notes.append("places derived from finish-time order: non-scorers have no printed overall place and "
                      "incomplete-team runners are not in the official placing, so derived places can sit 1+ above printed ones")
    if mism:
        race.notes.append(f"{mism} printed scorer places out of time order")
    return [race]


# ---------------------------------------------------------------- Speed River overall list
def speedriver_overall(path, slug_=""):
    s = _soup(path)
    pt = s.title.get_text(strip=True) if s.title else ""
    groups = []          # (title, [dict rows], has_team)
    for t in s.find_all("table"):
        title, cols, cur = "", None, None
        for tr in t.find_all("tr"):
            c = _cells(tr)
            if not c:
                continue
            if len(c) <= 2 and c[0] and c[0] != "Top":
                title = c[0]
                cur = None
                continue
            if "Name" in c and "Place" in c:
                cols = c
                cur = [title, [], "Team" in c]
                groups.append(cur)
                continue
            if cols and cur is not None and len(c) >= 4:
                cur[1].append(dict(zip(cols, c)))
    out = []
    for title, rows, has_team in groups:
        if not rows:
            continue
        sx = sex_from(title) or sex_from(rows[0].get("Gender", ""))
        r = Race(title=f"{pt} | {title}", sex=sx, dist=dist_from(title) or dist_from(pt))
        for d in rows:
            t_s = parse_time(d.get("Total Time", ""))
            pl = d.get("Place", "")
            r.rows.append(make_row(int(pl) if pl.isdigit() else None, d.get("Name", ""), d.get("Team", ""),
                                   t_s, bib=d.get("Bib No", ""), meet_slug=slug_,
                                   status="FIN" if t_s is not None else "DNF"))
        if not has_team:
            r.notes.append("no team column in source (City only): U SPORTS status unknown, is_usports=0")
        out.append(r)
    return out


# ---------------------------------------------------------------- Startline Timing
def startline(path, slug_="", team_note=True):
    s = _soup(path)
    t = s.find("table", id="resultsTable")
    out = {}
    for tr in t.find("tbody").find_all("tr"):
        c = _cells(tr)
        if len(c) < 9:
            continue
        ev, pl, gun, bib, name, div = c[0], c[1], c[2], c[3], c[4], c[5]
        m = re.match(r"(\d+)/(\d+)", pl)
        if not m:
            continue
        name = re.sub(r"\s+\d{2}:\d{2}:\d{2}$", "", name)       # stray split appended to a name
        t_s = parse_time(gun)
        row = make_row(int(m.group(1)), name, "", t_s, bib=bib, year=div, meet_slug=slug_)
        out.setdefault(ev, []).append(row)
    races = []
    for ev, rows in out.items():
        races.append(Race(title=ev, rows=rows, dist=dist_from(ev), notes=["Startline page has no team column"]))
    return races


# ---------------------------------------------------------------- RaceDay "Individual Results"
def raceday_individual(path, slug_=""):
    s = _soup(path)
    races = []
    for t in s.find_all("table"):
        rows = t.find_all("tr")
        if not rows:
            continue
        hd = _cells(rows[0])
        if not hd or hd[0] not in ("Athlete", "Athlete -") and "Athlete" not in hd[0]:
            continue
        # preceding race header text
        title = ""
        for st in t.find_all_previous(string=True):
            tx = st.strip()
            if re.search(r"(kilomet|meters|\dkm\b|\bkm\b|\b\d+k\b)", tx, re.I) and re.search(r"\b(men|women|male|female|boy|girl)", tx, re.I) \
                    and "Go To" not in tx and len(tx) < 80:
                title = tx
                break
        cols = ["Place"] + [("Athlete" if h.startswith("Athlete") else h.rstrip(" -")) for h in hd if h != "PHOTOS"]
        race = Race(title=title, sex=sex_from(title), dist=dist_from(title))
        for tr in rows[1:]:
            c = _cells(tr)
            if len(c) < 4:
                continue
            if len(c) != len(cols):
                # PHOTOS header may or may not have a cell; align from left, drop extras
                c = c[:len(cols)] if len(c) > len(cols) else c + [""] * (len(cols) - len(c))
            d = dict(zip(cols, c))
            t_s = parse_time(d.get("Time", ""))
            pl = d.get("Place", "")
            status = "FIN" if t_s is not None else ("DNS" if re.search("DNS", d.get("Time", "")) else "DNF")
            race.rows.append(make_row(int(pl) if pl.isdigit() else None, d.get("Athlete", ""), d.get("Team", ""),
                                      t_s, status=status, bib=d.get("#", ""), year=d.get("Yr.", ""),
                                      meet_slug=slug_))
        races.append(race)
    return races


# ---------------------------------------------------------------- TFRRS
def tfrrs(path, slug_=""):
    s = _soup(path)
    races = []
    for t in s.find_all("table"):
        rows = t.find_all("tr")
        hd = _cells(rows[0]) if rows else []
        if "NAME" not in hd:
            continue
        prev = ""
        h = t.find_previous(["h3", "h2", "h4"], string=re.compile("Individual", re.I)) or t.find_previous(
            string=re.compile("Individual Results"))
        prev = (h.get_text(" ", strip=True) if hasattr(h, "get_text") else str(h or "")).strip()
        race = Race(title=prev, sex=sex_from(prev), dist=dist_from(prev))
        for tr in rows[1:]:
            c = _cells(tr)
            d = dict(zip(hd, c))
            t_s = parse_time(d.get("TIME", ""))
            pl = d.get("PL", "")
            if t_s is None:
                continue
            race.rows.append(make_row(int(pl) if pl.isdigit() else None, d.get("NAME", ""), d.get("TEAM", ""), t_s,
                                      year=d.get("YEAR", ""), meet_slug=slug_))
        races.append(race)
    return races
