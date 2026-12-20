"""Saved results pages (Trackie inline pages, Speed River, Startline, Raceday, TFRRS tables, text results): route one
html/txt file to its table or text reader, with the skip lists and per-page special cases. Used by parts `html`
(2014-19) and `backfill` (2010-13 pages).
"""
from __future__ import annotations

import collections
import re
from bs4 import BeautifulSoup

from xc_data.parse.formats import html_common as C
from xc_data.parse.formats import html_tables as T
from xc_data.parse.formats import text_lines as X
from xc_data.parse.formats.html_common import Race, ROOT, COLS, SKIP_TITLE, slug, read_text


# ------------------------------------------------------------------ file-level skips
SKIP_FILES = {
    "default.aspx.html": "not results: saved page is an unrelated spam site (betting rankings)",
    "PaulShortResults.aspx_path=paulshort.html": "Lehigh athletics navigation page, no results text",
    "bowles.html": "not results: saved page is Willamette MBA admissions, not the Charles Bowles results",
    "xc-ptt.html_mid=102": "JavaScript loading shell (Results spinner), no results in the saved HTML",
    "R092917A1A.html": "Paul Short 2017 menu page (links only); the race pages were not saved",
    "xcinvite18.html": "Stanford 2018 index of links to result pages, no results",
    "results.html": "Vancouver Spirit Run page: index of results links (and a road race, not a university meet)",
    "steveburgess.html": "page template with unfilled placeholders ({@LAST_NAME} ...), no results; community race",
    "results_raceId=82972.html": "RunSignup shell: results table is empty (loaded by JavaScript). 2019 Nationals NOT available from this file",
    "68950_embed-resultSetId=137220.html": "RunSignup shell: results table is empty (loaded by JavaScript); 2018 Nationals come from usxc18mt/wt.htm",
    "display-results.xhtml_raceid=102484.html": "SportStats shell: table empty (rendered client-side); 2019 RSEQ not available from this file",
}

SKIP_PATTERNS = [
    (re.compile(r"^16Augustana|^2016(GPRC|Lakeland|SAIT|Concordia)"), "file named .pdf but is the Augustana Running site home page (HTML), no results; ACAC college series"),
    (re.compile(r"^display-results\.xhtml_raceid="), "SportStats shell: results table empty (rendered by JavaScript), no results in the saved HTML"),
    (re.compile(r"^2017_Sam_Bell"), "file named .pdf but is the Indiana Athletics web page wrapper, no results text; NCAA meet"),
    (re.compile(r"^2018_10_19_EMU"), "file named .pdf but is the Eastern Michigan Athletics web page wrapper, no results text; NCAA meet"),
    (re.compile(r"^results\.asp_id="), "Zone4 community race (Trail Trot, Sault Ste. Marie): age-class results, no team column, not a university meet"),
    (re.compile(r"^2016(oa|cats|gender)_"), "Dino Dash community road race (Calgary): city column only, no team, not a university meet"),
]

# Trackie page skips (meet_id -> reason)
TRACKIE_SKIP = {
    "2014-bison-time-trial": "intrasquad time trial (Manitoba): no places, internal field",
    "2016-bison-time-trial": "intrasquad time trial (Manitoba): no places, internal field",
    "2015-st-clair-u-windsor-inter-squad-meet": "intrasquad meet, 59 characters of text, no usable results",
    "2016-windsor-blue-gold-intersquad": "intrasquad time trial (Windsor, 'not a certified meet'), 20 runners",
    "2015-vancouver-spirit-run": "road race (Vancouver Spirit Run), not a university meet; results are not tabular in the page",
    "2015-chris-mccubbins-manitoba-cross-country-champs": "Manitoba provincial champs listed by age class with no place column; not parsed",
    "2018-st-olaf-invitational": "page has team summary only (no individual list in the saved text)",
}

# Trackie meets that need a stacked-format parser
TRACKIE_SPECIAL = {
    "2014-new-balance-vic-matthews": lambda t, s: X.vic2014(t, s),
    "2014-invitation-vert-or": lambda t, s: X.vertor(t, s),
    "2016-oua-championship": lambda t, s: X.oua2016(t, s),
    "2017-don-mills-open": lambda t, s: X.donmills(t, s, with_bib=True),
    "2018-don-mills-open": lambda t, s: X.donmills(t, s, with_bib=False),
    "2016-ron-pynn-invitational": lambda t, s: X.ronpynn(t, s),
    "2017-thompson-rivers-university-xc-invitational": lambda t, s: X.tru2017(t, s),
    "2016-aus-league-meet-1-acadia-xc": lambda t, s: X.aus2016(t, s),
    "2015-uw-eau-claire-blugold-invitational": lambda t, s: X.eauclaire2015(t, s),
    "2014-uw-eau-claire-blugold-open": lambda t, s: X.eauclaire2014(t, s),
    "2015-paul-short": lambda t, s: paul_short_2015(t, s),
    "2017-purple-valley-classic": lambda t, s: X.generic_lines(t, slug_=s, order="LF"),
}

def paul_short_2015(t, s):
    """Men's lines are 'place score name'; women's lines are 'id place score name'."""
    i = t.find("Women's")
    men, women = (t[:i], t[i:]) if i > 0 else (t, "")
    out = X.generic_lines(men, slug_=s, row_fn=lambda l, sl: X.runhigh_line(l, sl, idfirst=False))
    if women:
        out += X.generic_lines(women, slug_=s, row_fn=lambda l, sl: X.runhigh_line(l, sl, idfirst=True))
    return out

# ------------------------------------------------------------------ helpers
def trackie_text(path):
    s = BeautifulSoup(read_text(path), "lxml")
    pc = s.find("div", class_="postContent")
    return pc.get_text("\n") if pc else ""

def runhigh_pre(path):
    s = BeautifulSoup(read_text(path), "lxml")
    title = s.title.get_text(strip=True) if s.title else ""
    pre = s.find("pre")
    return title, (pre.get_text() if pre else "")

# ------------------------------------------------------------------ per-file dispatch
class FileOut:
    def __init__(self, status, reason="", races=None, kind=""):
        self.status, self.reason, self.races, self.kind = status, reason, races or [], kind

def parse_file(r, meet_type):
    path = ROOT / r.local_path
    base = path.name
    mid = r.meet_id
    sl = mid
    if base in SKIP_FILES:
        return FileOut("skipped", SKIP_FILES[base])
    for pat, why in SKIP_PATTERNS:
        if pat.search(base):
            return FileOut("skipped", why)
    if not path.exists():
        return FileOut("failed", "file missing on disk")

    # ---- Trackie meet pages
    if base.endswith("_trackie_page.html"):
        if mid in TRACKIE_SKIP:
            return FileOut("skipped", TRACKIE_SKIP[mid])
        text = trackie_text(path)
        if not text.strip():
            return FileOut("skipped", "Trackie meet page has no post content")
        fn = TRACKIE_SPECIAL.get(mid)
        if fn:
            races = fn(text, sl)
            kind = "trackie inline text (stacked/special)"
        else:
            hint = {"M": "M", "F": "F"}.get(str(r.sexes_guess), None)
            races = X.generic_lines(text, sex_hint=hint, slug_=sl)
            kind = "trackie inline text"
        if not races:
            return FileOut("skipped", "Trackie page text has no parsable results (no results table/links on page)", kind=kind)
        return FileOut("parsed", "", races, kind)

    # ---- Speed River team listings
    hint = "M" if re.search(r"(men\.htm|mt\d*\.htm|mt16\.htm|usxc18mt)", base) and "women" not in base else None
    if base in ("men.htm", "oua15mt.htm", "cis15mt.htm", "cismt16.htm", "usxc18mt.htm"):
        return FileOut("parsed", "", T.speedriver_team(path, "M", sl), "SpeedRiver team listing")
    if base in ("women.htm", "oua15wt.htm", "cis15wt.htm", "ciswt16.htm", "usxc18wt.htm"):
        return FileOut("parsed", "", T.speedriver_team(path, "F", sl), "SpeedRiver team listing")
    if base in ("dm19.htm", "vm19.htm"):
        return FileOut("parsed", "", T.speedriver_overall(path, sl), "SpeedRiver overall list")
    # ---- Startline / racedaytiming.com import
    if base.startswith(("2015BCXC", "2018BCXC", "2019BCXC", "2017USPORTSXC")):
        races = T.startline(path, sl)
        for rc in races:
            m = re.search(r"(\d+(?:\.\d+)?)\s*km", rc.title + " " + base)
            if m:
                rc.dist = float(m.group(1))
            divs = collections.Counter(x["year_of_eligibility"] for x in rc.rows)
            rc.notes.append("divisions: " + ", ".join(f"{k}:{v}" for k, v in divs.most_common(6)))
            rc.src_divs = set(divs)
            sx = {x["year_of_eligibility"][-1:] for x in rc.rows if re.search(r"(^|-)[FM]|[FM]$", x["year_of_eligibility"])}
            if base.startswith("2017USPORTS"):
                rc.sex = "M" if "Men" == rc.title else "F"
            else:
                d0 = rc.rows[0]["year_of_eligibility"]
                rc.sex = "F" if re.search(r"F", d0) else "M" if re.search(r"M", d0) else None
        return FileOut("parsed", "", races, "Startline Timing table")
    # ---- RaceDay timing pages
    if base in ("OUACross.html", "7701_index.html", "index.html", "46_th_Lehigh_Paul_Short_Run.html"):
        return FileOut("parsed", "", T.raceday_individual(path, sl), "RaceDay Timing individual results")
    if base == "Princeton_Cross_Country_Invitational.html":
        return FileOut("parsed", "", T.tfrrs(path, sl), "TFRRS meet page")
    # ---- runhigh pre pages
    if re.match(r"^R\d{6}A[A-Z]\.html$", base):
        title, txt = runhigh_pre(path)
        rows = X.runhigh(txt, sl)
        if not rows:
            return FileOut("skipped", "no runner rows in runhigh page (menu or empty)")
        rc = Race(title=title, sex=C.sex_from(title), dist=C.dist_from(title), rows=rows)
        return FileOut("parsed", "", [rc], "runhigh.com pre text")
    return FileOut("skipped", "no parser matched this file")
