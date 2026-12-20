"""Hy-Tek 'two results columns per page' printouts (no fixed row layout across the page), read by word position.

Used by the 2024-26 block for the 2026 Moncton Classique (no place column: the finish order is the reading order,
left column then right column) and the 2025-26 Manitoba age-class provincials (place printed; events in both
columns). Reading order is left column top to bottom, then right column, then the next page; an event that runs
off the bottom of a column continues at the top of the next column. Name / team / time are cut at the x positions of
the column's own 'Name', 'Team' and 'Finals' header words. Local files only; nothing here summarises results.
"""
from __future__ import annotations

import re

import pdfplumber

from xc_data.parse.formats.word_layout import ptime, row, race

EVENT_RX = re.compile(r"^(?:Event\s+\d+\s+)?((?:Women|Men|Girls|Boys)\b.*?Run CC.*)$")


def _columns(path, stop_rx, ytol=2.5):
    """[(page, column, [(top, [words])])] with column 0 = left half, 1 = right half. A full-width section that
    starts with a line matching stop_rx (the team scores) ends both columns of that page."""
    out = []
    with pdfplumber.open(path) as pdf:
        for pno, p in enumerate(pdf.pages):
            ws = p.extract_words(x_tolerance=1.5)
            stops = [w["top"] for w in ws if re.match(stop_rx, w["text"] + " " + " ".join(
                v["text"] for v in ws if abs(v["top"] - w["top"]) <= ytol and v["x0"] > w["x0"]))]
            if stops:
                ws = [w for w in ws if w["top"] < min(stops) - ytol]
            mid = p.width / 2
            for col, keep in ((0, lambda w: w["x0"] < mid - 20), (1, lambda w: w["x0"] >= mid - 20)):
                lines = []
                for w in sorted((w for w in ws if keep(w)), key=lambda w: (w["top"], w["x0"])):
                    if lines and abs(lines[-1][0] - w["top"]) <= ytol:
                        lines[-1][1].append(w)
                    else:
                        lines.append([w["top"], [w]])
                out.append((pno, col, [(t, sorted(l, key=lambda w: w["x0"])) for t, l in lines]))
    return out


def hytek_two_col(path, sex_of_event, placed=True, stop_rx=r"^Team Scores"):
    """{event title: [row dicts]} in reading order. placed=False: place = order of the rows in the event."""
    events, cur, cuts = {}, None, {}
    cols = _columns(path, stop_rx)
    for pno, col, lines in cols:          # first header of each column: rows above it (a continued event) use it
        for top, ws in lines:
            heads = {w["text"]: w["x0"] for w in ws}
            if col not in cuts and {"Name", "Team", "Finals"} <= set(heads):
                cuts[col] = (heads["Team"], heads["Finals"])
    for pno, col, lines in cols:
        for top, ws in lines:
            text = " ".join(w["text"] for w in ws).strip()
            m = EVENT_RX.match(text)
            if m:
                cur = m.group(1).strip()
                events.setdefault(cur, [])
                continue
            heads = {w["text"]: w["x0"] for w in ws}
            if "Name" in heads and "Team" in heads and "Finals" in heads:
                cuts[col] = (heads["Team"], heads["Finals"])
                continue
            if cur is None or col not in cuts or text.startswith(("Results", "====")):
                continue
            team_x, fin_x = cuts[col]
            # the time is right-aligned under 'Finals' (it can start a little left of the header word): the first
            # word after the team column that reads as a time or DNF/DNS; points (if printed) follow it
            ti = next((i for i, w in enumerate(ws) if w["x0"] >= team_x + 20 and
                       (ptime(w["text"]) is not None or w["text"].upper() in ("DNF", "DNS"))), None)
            if ti is None:
                continue
            name = [w["text"] for w in ws[:ti] if w["x0"] < team_x - 3]
            team = [w["text"] for w in ws[:ti] if w["x0"] >= team_x - 3]
            rest = [w["text"] for w in ws[ti:]]
            if not name:
                continue
            place = None
            if placed:
                if not re.fullmatch(r"\d+", name[0]):
                    continue
                place, name = int(name[0]), name[1:]
            t = rest[0]
            tv = ptime(t)
            status = "FIN" if tv is not None else ("DNF" if t.upper() == "DNF" else "DNS" if t.upper() == "DNS" else None)
            if status is None or "," not in " ".join(name):
                continue
            if not placed:
                place = sum(1 for x in events[cur] if x["status"] == "FIN") + 1 if status == "FIN" else None
            events[cur].append(row(place, " ".join(name), " ".join(team), tv, status))
    return events


def fam_hytek_two_col(path, dist_of=None, placed=True, keep_rx=r"Senior|Run CC$", sex=None):
    """One race per event whose title matches keep_rx (the recipe's youth filter still applies to the titles)."""
    out = []
    for title, rows in hytek_two_col(path, None, placed=placed).items():
        if not rows or not re.search(keep_rx, title):
            continue
        s = sex or ("F" if re.match(r"(Women|Girls)", title) else "M")
        md = re.search(r"(\d+)\s*k\b", title)
        dist = float(md.group(1)) if md else (dist_of or None)
        notes = ["Hy-Tek two-column printout read by word position"]
        if not placed:
            notes.append("no place column: place = finish order (left column, then right column)")
        out.append(race(title, s, dist, rows, division=title, notes=notes))
    return out
