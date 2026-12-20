"""Result pages saved by hand in a browser: TFRRS meet pages, athletic.net result grids,
a Leone Timing <pre> printout and a RunnerSpace/DyeStat table. Used by part `manual_r2`."""
from __future__ import annotations

import re
from collections import Counter
from bs4 import BeautifulSoup


def tsec(s):
    s = (s or "").strip()
    m = re.fullmatch(r"(?:(\d+):)?(\d{1,2}):(\d{2}(?:\.\d+)?)", s)
    if not m:
        return None
    h, mm, ss = m.groups()
    return round((int(h) if h else 0) * 3600 + int(mm) * 60 + float(ss), 2)

def row(place, name, team, t, yr="", bib="", first=None, last=None, status=None):
    ts = tsec(t)
    d = dict(place=place, name=re.sub(r"\s+", " ", name).strip(), team=re.sub(r"\s+", " ", team or "").strip(),
             time_s=ts, yr=yr, bib=bib, status=status or ("FIN" if ts is not None and place else "DNF"))
    if first is not None:
        d["first"], d["last"] = first, last
    return d

# ------------------------------------------------------------------ engines
def eng_tfrrs(path, extra):
    """TFRRS meet page: each 'Individual Results (Nk)' h3 is followed by a PL/NAME/YEAR/TEAM/Avg. Mile/TIME/SCORE
    table. Sex from the TFRRS team links in the table (/teams/xc/<st>_college_<m|f>_...)."""
    s = BeautifulSoup(path.read_text(errors="replace"), "lxml")
    races = []
    for h in s.find_all("h3"):
        title = re.sub(r"\s+", " ", h.get_text(" ", strip=True)).replace("Top↑", "").strip()
        title = re.sub(r"START TIME:.*$", "", title).strip()
        if "Individual Results" not in title:
            continue
        tb = h.find_next("table")
        cols = [c.get_text(" ", strip=True).upper() for c in tb.find("thead").find_all("th")]
        rows = []
        for tr in tb.find("tbody").find_all("tr"):
            cells = [re.sub(r"\s+", " ", c.get_text(" ", strip=True)) for c in tr.find_all("td")]
            rec = dict(zip(cols, cells))
            pl = rec.get("PL", "")
            tm = rec.get("TIME", "")
            st = "DNF" if re.search(r"DNF", tm + pl, re.I) else ("DNS" if re.search(r"DNS", tm + pl, re.I) else None)
            rows.append(row(int(pl) if pl.isdigit() else None, rec.get("NAME", ""), rec.get("TEAM", ""), tm,
                            yr=rec.get("YEAR", ""), status=st))
        if not rows:
            continue
        sx = Counter(re.findall(r"/teams/xc/[A-Z]{2}_college_([mf])_", str(tb)))
        sex = {"m": "M", "f": "F"}[sx.most_common(1)[0][0]] if sx else ""
        dk = re.search(r"\((\d+(?:\.\d+)?)k\)", title)
        races.append(dict(title=title, sex=sex, dist_km=float(dk.group(1)) if dk else None, rows=rows,
                          notes=["TFRRS meet page saved by hand; sex from the TFRRS team links "
                                 f"({dict(sx)})"]))
    return races

def eng_athletic(path, extra):
    """athletic.net result grid (one event per saved page): div.result-row with place, athlete link, team, mark."""
    s = BeautifulSoup(path.read_text(errors="replace"), "lxml")
    rows = []
    for r in s.select("div.result-row"):
        pl = r.select_one(".place-column").get_text(" ", strip=True)
        tt = r.select_one(".primary .title")
        for av in tt.select("twin-avatar"):
            av.decompose()                     # avatar initials ('JD')
        nm = tt.get_text(" ", strip=True)      # unregistered athletes have no profile link, only text
        team = r.select_one(".subtitle.team")
        mark = r.select_one(".secondary .title")
        yr = re.search(r"Yr:\s*(\w+)", r.get_text(" ", strip=True))
        rows.append(row(int(pl) if pl.isdigit() else None, nm,
                        team.get_text(" ", strip=True) if team else "", mark.get_text(" ", strip=True) if mark else "",
                        yr=yr.group(1) if yr else ""))
    title = s.find("title").get_text(" ", strip=True)
    notes = []
    seen = {}
    for x in rows:                  # a name printed twice: keep the first, the later row stays as an unnamed finisher
        k = (x["name"].lower(), x["team"].lower())
        if k in seen:
            notes.append(f"the source prints {x['name']} ({x['team']}) at places {seen[k]} and {x['place']}: the later "
                         "row is kept as an unknown finisher (no name, no team) so the other places stay as printed")
            x["name"], x["team"] = f"(unknown, source repeats {x['name']})", ""
        else:
            seen[k] = x["place"]
    pl = sorted(x["place"] for x in rows if x["place"])
    gaps = [p for p in range(1, pl[-1] + 1) if p not in set(pl)]
    if gaps:
        notes.append(f"the source skips place(s) {gaps} (last place {pl[-1]}, {len(pl)} placed rows)")
    return [dict(title=title, sex=extra["sex"], dist_km=extra["dist"], rows=rows,
                 notes=["athletic.net results page saved by hand; the meet page is flagged 'Partial Results' "
                        "by athletic.net"] + notes)]

TITLE_RE = re.compile(r"^\s*((MEN|WOMEN)'S (\w+) RACE) - (\d+)K\s*$")

def eng_leone(path, extra):
    """Leone Timing printout in one <pre>: race pages 'MEN'S GOLD RACE - 8K' (a race may run over several pages,
    each repeating the heading), column header 'PLACE PTS NAME YR TEAM TIME ...', then team scores (skipped)."""
    s = BeautifulSoup(path.read_text(errors="replace"), "lxml")
    lines = s.find("pre").get_text().splitlines()
    races, cur, hdr = {}, None, None
    for ln in lines:
        m = TITLE_RE.match(ln)
        if m:
            cur = (m.group(1), m.group(2), float(m.group(4)))
            races.setdefault(cur, [])
            hdr = None
            continue
        if "TEAM SCORES" in ln:
            cur = None
            continue
        if cur is None:
            continue
        if re.match(r"^\s*PLACE\s+PTS\s+NAME", ln):
            hdr = dict(name=ln.index("NAME"), yr=ln.index("YR"), team=ln.index("TEAM"))
            continue
        if hdr is None or not ln.strip() or ln.strip().startswith("-"):
            continue
        name = ln[hdr["name"]:hdr["yr"]].strip()
        head = ln[:hdr["name"]].split()
        if not name or (head and not head[0].isdigit()):
            continue
        yr = ln[hdr["yr"]:hdr["team"]].strip()
        tail = ln[hdr["team"]:]
        mt = re.match(r"^(.*?)\s+(\d{1,2}:\d{2}\.\d)\s", tail + " ")
        if mt and head and not re.search(r"\b(DNF|DNS)\s*$", ln):
            team, t = mt.group(1).strip(), mt.group(2)
            races[cur].append(row(int(head[0]) if head else None, name, team, t, yr=yr))
        else:
            team = re.split(r"\s{2,}", tail.strip())[0]
            st = "DNF" if re.search(r"\bDNF\s*$", ln) else ("DNS" if re.search(r"\bDNS\s*$", ln) else "DNF")
            races[cur].append(row(None, name, team, "", yr=yr, status=st))
    out = []
    for (title, sexw, dk), rows in races.items():
        out.append(dict(title=f"{title} - {int(dk)}K", sex="M" if sexw == "MEN" else "F", dist_km=dk, rows=rows,
                        label=title.split()[1].lower(),
                        notes=["Leone Timing printout (Watch Athletics repost) saved by hand; PTS column not used"]))
    return out

def eng_runnerspace(path, extra):
    """RunnerSpace/DyeStat results tables (first column, headed 'Bib#', holds the place; Name is 'Last, First').
    Title 'Mens 8k' / 'Womens 6k' from the text before the table."""
    s = BeautifulSoup(path.read_text(errors="replace"), "lxml")
    races = []
    for h0 in s.find_all("tr"):
        hdr = [c.get_text(" ", strip=True) for c in h0.find_all(["th", "td"], recursive=False)]
        if not ("Bib#" in hdr and {"Name", "School", "Time"} <= set(hdr)):
            continue
        trs = [h0] + h0.find_next_siblings("tr")
        title = ""
        prev = h0
        for _ in range(200):
            prev = prev.find_previous(string=True)
            if prev is None:
                break
            if re.fullmatch(r"\s*(Mens|Womens) \d+k\s*", prev):
                title = prev.strip()
                break
        ix = {h: i for i, h in enumerate(hdr)}
        rows, printed = [], []
        for tr in trs[1:]:
            c = [x.get_text(" ", strip=True).replace("\xa0", " ").strip() for x in tr.find_all("td", recursive=False)]
            if "Bib#" in c:
                break                                # the next race's table starts in the same tbody
            if len(c) < len(hdr) or not c[0].isdigit():
                continue
            nm = c[ix["Name"]]
            last, first = (nm.split(",", 1) + [""])[:2] if "," in nm else ("", nm)
            pl = int(c[0])
            if printed and pl <= printed[-1]:        # a typo ('51' after 60): next place
                pl = printed[-1] + 1
            printed.append(int(c[0]))
            rows.append(row(pl, f"{first.strip()} {last.strip()}", c[ix["School"]], c[ix["Time"]],
                            yr=c[ix.get("Yr", 0)] if "Yr" in ix else "", first=first.strip(), last=last.strip()))
        notes = ["RunnerSpace (DyeStatCOLLEGE) results page saved by hand"
                 + ("; the page's men's file is the 'Revised' one, posted 23 Oct 2012" if title.startswith("Mens") else "")]
        for i, (x, p) in enumerate(zip(rows, printed)):
            if x["place"] != p:
                notes.append(f"the source prints place {p} for {x['name']} between places {rows[i-1]['place']} and "
                             f"{rows[i+1]['place'] if i + 1 < len(rows) else '-'} (typo): read as {x['place']}")
        got = {x["place"] for x in rows}
        miss = [p for p in range(1, max(got) + 1) if p not in got]
        if miss:
            notes.append(f"the source skips place(s) {miss} ({len(rows)} rows, last place {max(got)})")
        sex = "M" if title.startswith("Mens") else "F"
        dk = float(re.search(r"(\d+)k", title).group(1))
        races.append(dict(title=title, sex=sex, dist_km=dk, rows=rows, notes=notes))
    return races
