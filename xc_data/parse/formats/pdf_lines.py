"""Per-format row parsers for the 2014-2016 PDFs. Each parse_* takes a list of text lines and returns list[Race]."""
from __future__ import annotations

import re

from xc_data.parse.formats.pdf_lines_common import (Race, Row, TIME_RE, YEAR_TOK, dist_km, is_time, map_team2, name_display, name_split,
                         parse_time, sex_of)

TIME_PAT = r"\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d+)?"
PAGE_RE = re.compile(r"Page \d+ of \d+|^Page \d+$|Hy-Tek|MEET MANAGER|Easyware|easyware", re.I)
NONNAME = {"DNF", "DQ", "DNS", "NT", "NS", "DNQ", "SCR"}


def mk_row(place, name, team, time_s, bib="", year="", first=None, last=None, status="FIN"):
    if first is None:
        first, last = name_split(name)
    return Row(place, name_display(first, last) if "," in name else name.strip(), first, last, team.strip(), time_s,
               status, str(bib or ""), year)


TEAM_WORDS = {"club", "univ", "universite", "université", "university", "u", "college", "collège",
              # no-team words ("Hofbauer, Trevor Unattached Alberta", 2015 Stewart Cup): never part of a name
              "unattached", "unatt", "unat", "independent", "ind"}


def is_team_word(tok: str) -> bool:
    """A word that starts a team string and is never part of a first name. Keeps the name/team split from
    depending on which team strings happen to be in the alias table."""
    return tok.lower().rstrip(".") in TEAM_WORDS


def split_name_team(toks, slug, min_name=2, max_name=3):
    """No delimiter between 'First Last' and team: choose the split where the remainder maps to a U SPORTS team,
    preferring 2 name tokens; default 2."""
    if len(toks) <= min_name:
        return " ".join(toks), ""
    best = None
    for k in range(min_name, min(max_name, len(toks) - 1) + 1):
        if any(is_team_word(t) for t in toks[1:k]):     # a team word ends the name ('David Willms Unattached Alberta')
            break
        team = " ".join(toks[k:])
        if map_team2(team, slug)[1]:
            best = k
            break
    k = best or min_name
    return " ".join(toks[:k]), " ".join(toks[k:])


def name_team_year(body, slug):
    """Tokens 'First Last [FR|SO|JR|SR] Team' -> (name, team, yr)."""
    yi = next((k for k in range(2, len(body)) if body[k] in ("FR", "SO", "JR", "SR", "GR", "5Y")), None)
    if yi is not None:
        return " ".join(body[:yi]), " ".join(body[yi + 1:]), body[yi]
    name, team = split_name_team(body, slug)
    return name, team, ""


def yr_num(y: str) -> str:
    y = y.upper()
    return {"FR": "1", "SO": "2", "JR": "3", "SR": "4", "GR": "5", "R": "1"}.get(y, y[1:] if re.fullmatch(r"E\d", y) else
                                                                                 (y if y.isdigit() and len(y) == 1 else ""))


# ------------------------------------------------------------------ Easyware / RunningByDesign
GRADE_RE = re.compile(r"^(E\d|R|SR|JR|SO|FR|XX|\d|GR|[A-Z]\d)$")


def parse_ew(lines, slug):
    div_ignore = False
    races, cur, inrows, curev = [], None, False, None
    seen_ev = set()
    for raw in lines:
        ln = raw.strip()
        m = re.match(r"^(?:\.\.\.\.)?Event\s*#?\s*(\d+)\s+(.*)$", ln)
        if m:
            ev = m.group(1)
            if ev != curev:
                div_ignore = False
                curev = ev
                label = m.group(2)
                cur = Race(sex_of(label), label, dist_km(label))
                if ev in seen_ev:
                    cur.skip_reason = "division re-listing of an event already parsed (collegial/DIVISION block)"
                seen_ev.add(ev)
                if re.search(r"MIXED", label, re.I):
                    cur.sex = None
                races.append(cur)
                inrows = False
            continue
        if cur is None:
            continue
        if re.match(r"^DIVISION:", ln):
            div_ignore = True
            inrows = False
            continue
        if re.match(r"^OVERALL SCORE\b(?! -)", ln):
            inrows = not div_ignore
            continue
        if re.match(r"^OVERALL\s*$", ln) or re.match(r"^Top \d", ln) or "powered and engineered" in ln:
            inrows = False
            continue
        if not inrows or PAGE_RE.search(ln) or ln.startswith("="):
            continue
        toks = ln.split()
        ints = []
        i = 0
        while i < len(toks) and toks[i].isdigit() and len(ints) < 3:
            ints.append(toks[i])
            i += 1
        if not ints or i >= len(toks) or len(ints) < 2:
            continue
        place = int(ints[0])
        bib = ints[-1]
        rest = toks[i:]
        status, tsec = "FIN", None
        while rest and rest[-1] in ("*", "**"):
            rest = rest[:-1]
        if rest and rest[-1].upper() in NONNAME:
            status = rest[-1].upper()
            rest = rest[:-1]
        elif rest and is_time(rest[-1]):
            tsec = parse_time(rest[-1])
            rest = rest[:-1]
            if rest and is_time(rest[-1]):
                rest = rest[:-1]
        else:
            continue
        if rest and rest[-1].isdigit():
            rest = rest[:-1]
        # name = tokens until first all-caps token / grade token
        j = 0
        while j < len(rest) and not (rest[j].upper() == rest[j] and re.search(r"[A-Z]", rest[j])
                                     and not re.fullmatch(r"(?:[A-Z]\.)+|[A-Z]{1,2}\.?", rest[j]) or (j == 0 and False)):
            j += 1
        if j == 0:
            j = 1
        name = " ".join(rest[:j])
        grade = ""
        tt = rest[j:]
        if tt and GRADE_RE.match(tt[0]):
            grade = tt[0]
            tt = tt[1:]
        team = " ".join(tt)
        gm = re.match(r"^(.*?[A-Z.])(\d+)$", team)
        if gm:
            team = gm.group(1)
        if not name:
            continue
        cur.rows.append(mk_row(place, name, team, tsec, bib, yr_num(grade), status=status))
    return races


# ------------------------------------------------------------------ Hy-Tek Meet Manager
def parse_hytek(lines, slug):
    races, cur, inrows, curev = [], None, False, None
    seen_ev = set()
    comma_style = False
    for raw in lines:
        ln = raw.strip()
        cont = ln.startswith("....")
        ln = re.sub(r"^\.\.\.\.", "", ln)
        m = re.match(r"^Event\s+(\d+)\s+(.*)$", ln) or re.match(r"^()((?:Women|Men|Girls|Boys)\b.*\bRun\b.*)$", ln)
        if m:
            ev = m.group(1) or m.group(2)
            if ev != curev:
                curev = ev
                label = m.group(2)
                cur = Race(sex_of(label), label, dist_km(label))
                if ev in seen_ev:
                    cur.skip_reason = "re-listing of an event already parsed"
                seen_ev.add(ev)
                races.append(cur)
            inrows = cont
            continue
        if cur is None:
            continue
        if ln.startswith("Name ") and re.search(r"Finals|Time", ln):
            inrows = True
            continue
        if ln.startswith("Team Scores") or ln.startswith("Team Rank") or re.match(r"^Team\s+Total", ln):
            inrows = False
            continue
        if not inrows or ln.startswith("=") or PAGE_RE.search(ln) or ln.startswith("Results -") or ln.startswith("Rankings"):
            continue
        toks = [re.sub(r"^X(?=\d{1,2}:\d\d)", "", t) for t in ln.split()]
        if not toks:
            continue
        if not toks[0].isdigit() or (len(toks) > 1 and toks[1].lower() == "unknown"):
            cur.unplaced += 1
            continue
        place = int(toks[0])
        rest = toks[1:]
        bib = ""
        if rest and rest[0].startswith("#"):
            bib = rest[0][1:]
            rest = rest[1:]
        # find finals time = last time token
        idx = [k for k, t in enumerate(rest) if is_time(t)]
        status, tsec = "FIN", None
        if idx:
            last_i = idx[-1]
            tsec = parse_time(rest[last_i])
            head = rest[:last_i]
            # drop avg-pace time tokens that sit right before finals
            while head and is_time(head[-1]):
                head = head[:-1]
        else:
            # dot-style times like 18.19 (min.sec) as last real token before points
            dm = [k for k, t in enumerate(rest) if re.fullmatch(r"\d{1,2}\.\d{2}(\.\d+)?", t)]
            if dm:
                k = dm[-1]
                mm, ss = rest[k].split(".")[:2]
                tsec = int(mm) * 60 + int(ss)
                head = rest[:k]
            elif rest and rest[-1].upper() in NONNAME:
                status = rest[-1].upper()
                head = rest[:-1]
            else:
                continue
        if "," in " ".join(head[:5]):
            # Last, First [yr] team
            s = " ".join(head)
            last, _, after = s.partition(",")
            at = after.split()
            if not at:
                continue
            yr = ""
            if len(at) > 1 and YEAR_TOK.match(at[1]) and (at[1].isalpha() or len(at[1]) == 2):
                first, yr, team_toks = at[0], at[1], at[2:]
            else:
                first, team_toks = at[0], at[1:]
                if len(at) > 1 and is_team_word(at[0]):
                    # no first name printed ('Boglioni Beaulieu, Club U. Montréal'): the whole remainder is the team
                    first, team_toks = "", at
                # two-word first names: if remainder maps better when first word merged. Never a team word
                # ('Club', 'Univ.'): 'Club U. Montréal' is the club, not U. Montréal with a first name 'X Club'
                elif len(team_toks) > 1 and not is_team_word(at[1]) and not map_team2(" ".join(team_toks), slug)[1] and \
                        map_team2(" ".join(team_toks[1:]), slug)[1]:
                    first, team_toks = at[0] + " " + at[1], at[2:]
            team = " ".join(team_toks)
            cur.rows.append(Row(place, f"{first} {last.strip()}".strip(), first, last.strip(), team, tsec, status, bib, yr_num(yr)))
        else:
            # First Last [yr] team ; locate year/age token
            yi = None
            for k in range(2, min(len(head), 5)):
                if YEAR_TOK.match(head[k]) and (head[k].isdigit() or head[k].isalpha()) and len(head[k]) <= 2:
                    yi = k
                    break
            if yi is not None:
                name, team = " ".join(head[:yi]), " ".join(head[yi + 1:])
                yr = head[yi]
            else:
                name, team = split_name_team(head, slug)
                yr = ""
            fn, ln_ = name_split(name)
            cur.rows.append(Row(place, name, fn, ln_, team, tsec, status, bib, yr_num(yr)))
    return races


# ------------------------------------------------------------------ one-off families
def parse_acadia(lines, slug):
    races, cur = [], None
    for raw in lines:
        ln = raw.strip()
        m = re.match(r"^acadia\s+(.*)$", ln, re.I)
        if m:
            label = ln
            if not (cur and cur.label == label):
                cur = Race(sex_of(label.replace("male", " male ") if False else label) or ("F" if "female" in label.lower() else "M"),
                           label, dist_km(label))
                races.append(cur)
            continue
        m = re.match(r"^(\d+)\s+(\d+)\s+(.+?)\s+(\S+)\s+(\d\d:\d\d:\d\d(?:\.\d+)?)\s+(.*)$", ln)
        if m and cur:
            name = m.group(3)
            cur.rows.append(mk_row(int(m.group(1)), name, m.group(6), parse_time(m.group(5)), year=yr_num(m.group(4))))
    for r in races:
        if "female" in r.label.lower():
            r.sex = "F"
        elif "male" in r.label.lower():
            r.sex = "M"
    return races


def parse_aus(lines, slug):
    races, cur, active = [], None, False
    for raw in lines:
        ln = raw.strip()
        m = re.match(r"^(WOMEN|MEN)\s+(\d+)\s*km$", ln, re.I)
        if m:
            sex = "F" if m.group(1).upper() == "WOMEN" else "M"
            if not (cur and cur.sex == sex and cur.label == ln):
                cur = Race(sex, ln, float(m.group(2)))
                races.append(cur)
            active = True
            continue
        if ln.startswith("Team Results") or ln.startswith("Team scores"):
            active = False
            continue
        if not active or cur is None:
            continue
        m = re.match(rf"^(\d+)\s+(\d+)\s+(?:(\d+)\s+)?({TIME_PAT})\s+(.+)$", ln)
        if not m:
            continue
        toks = m.group(5).split()
        yr = ""
        if toks and toks[-1] in ("0", "1", "R") and len(toks) > 2:
            yr = "1" if toks[-1] == "R" else ""
            toks = toks[:-1]
        if len(toks) >= 4 and toks[-1] == toks[-2]:
            team = toks[-1]
            name = " ".join(toks[:-2])
        else:
            team = toks[-1]
            name = " ".join(toks[:-1])
        cur.rows.append(mk_row(int(m.group(2)), name, team, parse_time(m.group(4)), bib=m.group(1), year=yr))
    return races


def parse_rouge(lines, slug):
    races, cur = [], None
    for raw in lines:
        ln = raw.strip()
        m = re.match(r"^Course\s+([\d.]+)\s*km\s+(.*)$", ln)
        if m:
            cur = Race(sex_of(m.group(2)), ln, float(m.group(1)))
            races.append(cur)
            continue
        m = re.match(rf"^(\d+)\s+(?:(\d+)\s+)?(.+?)\s+(\d+)\s+(\S.*?)\s+[\d.]+\s*km\s+(\S+)\s+({TIME_PAT})\s+\S+$", ln)
        if m and cur:
            name = m.group(3).split()
            last_first = " ".join(name)
            # Last First order: last = all but last token
            first, last = name[-1], " ".join(name[:-1])
            if not last:
                first, last = "", name[-1]
            rk = re.search(r"([\d.]+)\s*km", ln)
            if rk and len(cur.rows) == 0:
                cur.distance_km = float(rk.group(1))
            cur.rows.append(Row(int(m.group(1)), f"{first} {last}".strip(), first, last, m.group(5), parse_time(m.group(7)),
                                "FIN", m.group(4), ""))
    return races


def parse_brock(lines, slug):
    races, cur = [], None
    for raw in lines:
        ln = raw.strip()
        m = re.search(r"(Women|Men)'?s?\s+(\d+)\s*km", ln, re.I)
        if m and "Results" in ln:
            cur = Race("F" if m.group(1).lower().startswith("w") else "M", ln, float(m.group(2)))
            races.append(cur)
            continue
        if cur is None:
            continue
        toks = ln.split()
        if not toks or not toks[0].isdigit() or len(toks) < 4 or not is_time(toks[-1]):
            continue
        place = int(toks[0])
        rest = toks[1:-1]
        if rest and rest[0].isdigit():
            rest = rest[1:]
        name, team = split_name_team(rest, slug)
        cur.rows.append(mk_row(place, name, team, parse_time(toks[-1])))
    return races


def parse_wwash(lines, slug):
    races, cur, active = [], None, False
    for raw in lines:
        ln = raw.strip()
        m = re.match(r"^(MEN|WOMEN)[’']S INDIVIDUAL\s+(.*?)\s+RESULTS", ln, re.I)
        if m:
            cur = Race("F" if m.group(1).upper() == "WOMEN" else "M", ln, dist_km(m.group(2)))
            races.append(cur)
            active = True
            continue
        if "TEAM SCORES" in ln.upper():
            active = False
            continue
        if not active:
            continue
        m = re.match(rf"^(\d+)\s+(\d+|--)\s+(\d+)\s+(.+?)\s+({TIME_PAT})$", ln)
        if m:
            name, team = split_name_team(m.group(4).split(), slug)
            cur.rows.append(mk_row(int(m.group(1)), name, team, parse_time(m.group(5)), m.group(3)))
    return races


def parse_leone(lines, slug):
    races, cur = [], None
    for raw in lines:
        ln = raw.strip()
        m = re.match(r"^(MENS|WOMEN'?S)\s+RACE\s*-\s*(\S+)", ln, re.I)
        if m:
            cur = Race("F" if m.group(1).upper().startswith("W") else "M", ln, dist_km(m.group(2)))
            races.append(cur)
            continue
        m = re.match(rf"^(\d+)\s+(.+?)\s+({TIME_PAT})\s+\S+$", ln)
        if m and cur:
            body = m.group(2).split()
            if body and re.fullmatch(r"[\d\-\u00ad\u2010-\u2015]+", body[0]):
                body = body[1:]
            # drop year-place int that follows the year token (e.g. 'JR 1')
            yi = next((k for k in range(2, len(body)) if body[k] in ("FR", "SO", "JR", "SR", "GR")), None)
            if yi is not None and yi + 1 < len(body) and body[yi + 1].isdigit():
                body = body[:yi + 1] + body[yi + 2:]
            elif yi is None and len(body) > 3 and body[2].isdigit():
                body = body[:2] + body[3:]
            name, team, yr = name_team_year(body, slug)
            if name.lower().startswith("unknown"):
                continue
            cur.rows.append(mk_row(int(m.group(1)), name, team, parse_time(m.group(3)), year=yr_num(yr)))
    return races


def parse_ndame(lines, slug):
    races, cur = [], None
    for raw in lines:
        ln = raw.strip()
        m = re.match(r"^(Men|Women)'s\s+(.*)$", ln)
        if m and not re.match(r"^\d", ln):
            if not (cur and cur.label == ln):
                cur = Race("F" if m.group(1) == "Women" else "M", ln, dist_km(m.group(2)))
                races.append(cur)
            continue
        m = re.match(rf"^(\d+)\s+(\S+)\s+#(\d+)\s+(.+?)\s+({TIME_PAT})\s+\S+\s+\S+$", ln)
        if m and cur:
            name, team, yr = name_team_year(m.group(4).split(), slug)
            cur.rows.append(mk_row(int(m.group(1)), name, team, parse_time(m.group(5)), m.group(3), yr_num(yr)))
    return races


def parse_wayzata(lines, slug):
    races, cur, ind, racekey = [], None, False, None
    for raw in lines:
        ln = raw.strip()
        m = re.match(r"^Race #(\d+)", ln)
        if m:
            racekey = m.group(1)
            ind = False
            continue
        m = re.match(r"^(Men|Women)'?s?\s+(.*?)\s+Race$", ln, re.I) or re.match(r"^(MEN|WOMEN)\s*•\s*(.*)$", ln)
        if m and racekey is not None:
            if not (cur and cur.key == racekey):
                cur = Race("F" if m.group(1).lower().startswith("w") else "M", ln, dist_km(m.group(2)))
                cur.key = racekey
                races.append(cur)
            continue
        if ln.upper().startswith("INDIVIDUAL RESULTS"):
            ind = True
            continue
        if ln.upper().startswith("TEAM SCORING"):
            ind = False
            continue
        if not ind or cur is None:
            continue
        toks = ln.split()
        if not toks or not toks[0].isdigit():
            continue
        ti = [k for k, t in enumerate(toks) if is_time(t)]
        dn = [k for k, t in enumerate(toks) if t.upper() in ("DNF", "DQ", "DNS")]
        status = "FIN"
        if dn and (not ti or dn[0] < ti[0]):
            t = dn[0]
            tsec = None
            status = toks[t].upper()
        elif ti:
            t = ti[0]
            tsec = parse_time(toks[t])
        else:
            continue
        mid = toks[1:t]
        while mid and (re.fullmatch(r"\(?\d+\)?", mid[-1]) or mid[-1] in ("-", "--")):
            mid = mid[:-1]
        yi = None
        for k in range(2, len(mid)):
            if mid[k].strip("()") in ("FR", "SO", "JR", "SR", "GR", "5Y"):
                yi = k
                break
        if yi is not None:
            name, team, yr = " ".join(mid[:yi]), " ".join(mid[yi + 1:]), mid[yi].strip("()")
        else:
            name, team = split_name_team(mid, slug)
            yr = ""
        cur.rows.append(mk_row(int(toks[0]), name, team, tsec, year=yr_num(yr), status=status))
    return races


def parse_inland(lines, slug):
    races, cur = [], None
    for raw in lines:
        ln = raw.strip()
        if re.search(r"(MEN|WOMEN)", ln) and re.search(r"RESULTS", ln) and "TEAM" not in ln.upper():
            if not (cur and cur.label == ln):
                cur = Race(sex_of(ln), ln, dist_km(ln.split("–")[-1]) if "–" in ln else None)
                races.append(cur)
            continue
        m = re.match(rf"^(\d+)\.\s+(\d+)\s+(?:(\d+)\s+)?(.+?)\s+([MF])\s+(.*?)\s*({TIME_PAT})\s+({TIME_PAT})$", ln)
        if m and cur:
            cur.rows.append(mk_row(int(m.group(1)), m.group(4), m.group(6), parse_time(m.group(7)), m.group(2)))
    return races


def parse_plaines2015(lines, slug):
    races, cur = [], {}
    label = None
    for raw in lines:
        ln = raw.strip()
        m = re.match(r"^(\d+)\s*km\s+(.*)$", ln, re.I)
        if m:
            label = ln
            continue
        m = re.match(rf"^(\d+)\s+(\d+)\s+(\d+)\s+(.+?),\s*(.*?)\s*(\d+)\s+(\d+)\s+([MF])\s+({TIME_PAT})\s+\S+\s+(.*)$", ln)
        if m and label:
            key = (label, m.group(8))
            if key not in cur:
                cur[key] = Race(m.group(8), f"{label} {m.group(8)}", dist_km(label))
                races.append(cur[key])
            first, last = m.group(5), m.group(4)
            cur[key].rows.append(Row(int(m.group(1)), f"{first} {last}", first, last, m.group(10).strip(),
                                     parse_time(m.group(9)), "FIN", m.group(6), ""))
    return races


def parse_plaines2016(lines, slug):
    races, cur = [], None
    for raw in lines:
        ln = raw.strip()
        m = re.match(r"^(Men|Women)'s\s+(\S+)", ln)
        if m:
            if not (cur and cur.label == ln):
                cur = Race("F" if m.group(1) == "Women" else "M", ln, dist_km(m.group(2)))
                races.append(cur)
            continue
        toks = ln.split()
        if cur and toks and toks[0].isdigit() and len(toks) >= 6 and is_time(toks[-1]) and toks[-3] in ("M", "F"):
            # place name... team bib gender time
            body = toks[1:-3] if False else toks[1:-1]
            # body ends with: bib gend  (time already removed)
            body = toks[1:-1]
            gend = body[-1]
            bib = body[-2]
            mid = body[:-2]
            name, team = split_name_team(mid, slug)
            if name.lower().startswith("unknown"):
                continue
            cur.rows.append(mk_row(int(toks[0]), name, team, parse_time(toks[-1]), bib))
        elif cur and toks and toks[0].isdigit() and is_time(toks[-1]) and len(toks) >= 6:
            body = toks[1:-1]
            digs = [k for k, t in enumerate(body) if t.isdigit()]
            if digs:
                k = digs[0]
                name, team = split_name_team(body[:k], slug)
                cur.rows.append(mk_row(int(toks[0]), name, team, parse_time(toks[-1]), body[k]))
    return races


def parse_inuk(lines, slug):
    races, cur = [], None
    for raw in lines:
        ln = raw.strip()
        if re.match(r"^UNIVERSITAIRE\s+(MASCULIN|FEMININ|FÉMININ)", ln, re.I):
            sx = "M" if "MASC" in ln.upper() else "F"
            cur = next((r for r in races if r.sex == sx), None)
            if cur is None:
                cur = Race(sx, ln, None)
                races.append(cur)
            continue
        if re.match(r"^(COLLEGIAL|COLLÉGIAL|CIVIL|JUNIOR|OPEN|CADET|JUVENILE)", ln, re.I):
            cur = None
            continue
        m = re.match(rf"^(\d+)\s+(\d+)\s+(.+?),\s+(\S+(?:\s+\S+)?)\s+(\S.*?)\s+({TIME_PAT})$", ln)
        if m and cur:
            toks = (m.group(4) + " " + m.group(5)).split()
            first = toks[0]
            team = " ".join(toks[1:])
            cur.rows.append(Row(int(m.group(1)), f"{first} {m.group(3)}", first, m.group(3), team, parse_time(m.group(6)),
                                "FIN", m.group(2), ""))
    return races


def parse_rseq(lines, slug):
    """RSEQ provincial championships (2014/2015 style, 'Last, First')."""
    races, cur = [], None
    for raw in lines:
        ln = raw.strip()
        m = re.match(r"^(Universitaire|Collégial|Collegial|Civil|Cadet|Juvénile|Juvenile|Junior|Senior|Sénior|Vétéran|Benjamin|Minime)\w*\s+(Féminin|Masculin|Feminin)\s*\((\d+)\s*km\)", ln, re.I)
        if m:
            cur = Race("F" if m.group(2).lower().startswith("f") else "M", ln, float(m.group(3)))
            cur.division = m.group(1).lower()
            if not any(r.label == ln for r in races):
                races.append(cur)
            else:
                cur = next(r for r in races if r.label == ln)
            continue
        m = re.match(r"^(\d+km|\d+\s*km)\s+\((\w+)\)\s*([HF])?", ln)
        if m:
            tag = m.group(2)
            sex = "F" if tag.lower().endswith("f") else "M"
            label = ln
            cur = next((r for r in races if r.label == label), None)
            if cur is None:
                cur = Race(sex, label, float(re.match(r"\d+", ln).group(0)))
                cur.division = tag.lower()
                races.append(cur)
            continue
        if cur is None:
            continue
        # 2015: "1 1 526 Morin, Nicolas Université Laval 31:30"
        m = re.match(rf"^(\d+)\s+(?:(\d+)\s+)?(\d+)\s+(.+?),\s+(.+?)\s+({TIME_PAT})$", ln)
        if m:
            rest = m.group(5).split()
            if len(rest) > 2 and rest[1] == "Carabins":
                rest = rest[:1] + rest[2:]
            first, team = rest[0], " ".join(rest[1:])
            if len(rest) > 1 and not map_team2(team, slug)[1] and map_team2(" ".join(rest[2:]), slug)[1]:
                first, team = rest[0] + " " + rest[1], " ".join(rest[2:])
            cur.rows.append(Row(int(m.group(1)), f"{first} {m.group(4)}", first, m.group(4), team, parse_time(m.group(6)),
                                "FIN", m.group(3), ""))
            continue
        # 2014: "1 363 Flynn, Jullien 1993 U. Mcgill 22:12.0 E4 1"
        m = re.match(rf"^(\d+)\s+(\d+)\s+([^\d\s].*?)\s*,\s+(\S+)\s+(?:(\d{{4}})\s+)?(.*?)\s+({TIME_PAT})\b", ln)
        if m:
            first = m.group(4)
            cur.rows.append(Row(int(m.group(1)), f"{first} {m.group(3)}", first, m.group(3), m.group(6).strip(),
                                parse_time(m.group(7)), "FIN", m.group(2), ""))
            continue
    return races


def parse_sault(lines, slug):
    races, cur = [], None
    for raw in lines:
        ln = raw.strip()
        m = re.search(r"Description\s*:\s*(\w+)", ln)
        if m:
            cur = Race("F" if m.group(1).lower().startswith("f") else "M", ln, None)
            races.append(cur)
            continue
        m = re.match(rf"^(\d+)\s+(\d+)\s+(.+?)\s+({TIME_PAT})\s+(.+?)\s+\d:\d\d\s+/Km(?:\s+\S+)?$", ln)
        if m and cur:
            cur.rows.append(mk_row(int(m.group(1)), m.group(3), m.group(5), parse_time(m.group(4)), m.group(2)))
    return races


def parse_runroom(lines, slug):
    races, cur = [], None
    for raw in lines:
        ln = raw.strip()
        m = re.match(r"^(\d+)\s*km results", ln, re.I)
        if m:
            d = float(m.group(1))
            cur = next((r for r in races if r.distance_km == d), None)
            if cur is None:
                cur = Race("M" if d >= 8 else "F", ln, d)
                cur.notes.append("sex inferred from distance (8 km = men, 5 km = women); file does not state sex")
                races.append(cur)
            continue
        m = re.match(rf"^(.+?)\s+(\S+)\s+(\d+)\s+({TIME_PAT})\s+(\d+)\s+(?:\d+\s+)*\d\d:\d\d$", ln)
        if m and cur:
            name = m.group(1)
            cur.rows.append(mk_row(int(m.group(5)), name, m.group(2), parse_time(m.group(4)), m.group(3)))
    return races


def parse_ronpynn15(lines, slug):
    races, cur = [], None
    for raw in lines:
        ln = raw.strip()
        m = re.match(r"^(Men|Women)$", ln)
        if m:
            cur = Race("F" if ln == "Women" else "M", ln, None)
            races.append(cur)
            continue
        m = re.match(r"^(\d+)K$", ln)
        if m and cur:
            cur.distance_km = float(m.group(1))
            continue
        if ln.startswith("Class -") and cur is not None:
            cur.label = cur.label + " " + ln
            continue
        m = re.match(rf"^(\d+)\s+(\d+|DNS|\([<>]\s*\d+\))\s+(.+?)\s+({TIME_PAT})$", ln)
        if m and cur:
            name, team = split_name_team(m.group(3).split(), slug)
            cur.rows.append(mk_row(int(m.group(1)), name, team, parse_time(m.group(4))))
    return races


def parse_ronpynn14(lines, slug):
    """Two-line rows; individual tables per division. Team column included."""
    races, cur = [], None
    pend = None
    for raw in lines:
        ln = raw.strip()
        m = re.match(r"^INDIVIDUAL RESULTS:\s*(MEN'S|WOMEN'S)\s*-\s*(.*)$", ln)
        if m:
            cur = Race("F" if m.group(1).startswith("W") else "M", ln, 8.0 if m.group(1).startswith("M") else 6.0)
            cur.division = m.group(2).lower()
            races.append(cur)
            continue
        if cur is None:
            continue
        m = re.match(rf"^(\d+)\s+(\d+/\d+|--)\s+(\d+)\s+(.+?)\s+({TIME_PAT})$", ln)
        if m:
            pend = (int(m.group(1)), m.group(3), m.group(4))
            continue
        if pend and re.match(rf"^({TIME_PAT})\s+({TIME_PAT})\s+\S+$", ln):
            t = ln.split()
            body = pend[2].split()
            yi = next((k for k, x in enumerate(body) if x in ("FR", "SO", "JR", "SR", "GR")), None)
            if yi:
                name, team, yr = " ".join(body[:yi]), " ".join(body[yi + 1:]), body[yi]
            else:
                name, team = split_name_team(body, slug)
                yr = ""
            cur.rows.append(mk_row(pend[0], name, team, parse_time(t[1]), pend[1], yr_num(yr)))
            pend = None
    return races


def parse_rseq16(lines, slug):
    """RSEQ 2016 per-category files: 'Rang Temps Dossard Nom complet École/Club Naissance'."""
    races, cur = [], None
    for raw in lines:
        ln = raw.strip()
        m = re.match(r"^([FH])_(\d+)km\s*\((\w+)\)", ln)
        if m:
            cur = Race("F" if m.group(1) == "F" else "M", ln, float(m.group(2)))
            cur.division = m.group(3).lower()
            races.append(cur)
            continue
        if cur is None:
            continue
        m = re.match(rf"^(\d+)\s+({TIME_PAT})\s+(\d+)\s+(.+?)\s*,\s+(\S+)\s+(.*?)\s*(\d{{4}})?$", ln)
        if m:
            first = m.group(5)
            cur.rows.append(Row(int(m.group(1)), f"{first} {m.group(4)}", first, m.group(4), m.group(6).strip(),
                                parse_time(m.group(2)), "FIN", m.group(3), ""))
    return races
