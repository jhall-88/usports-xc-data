"""Part `backfill`: the 2010-2013 results listed in data/meets/races_stub.csv (100 files: ~70 PDF + 30 Trackie inline pages).

Run from the repo root:  .venv/bin/python -I xc_data/parse/run.py --part backfill

Writes (only these):
    data/interim/results_parts/backfill/<season>/<race_id>.csv
    data/meets/races_parts/backfill.csv
    data/meets/parse_log_backfill.md
    data/meets/team_gaps_backfill.csv
    data/raw/ocr/  (OCR caches, written by the OCR step)
Idempotent: outputs are rebuilt from data/raw each run.

Reuses: formats/html_pages.parse_file (Trackie inline text), formats/pdf_lines (Running by Design / Easyware, Brock),
formats/pdf_layout.parse_file (Hy-Tek, Leone, Roy Griak, Inland Empire), xc_data/teams.map_team via the *_common modules.
Its own families live in formats/text_blocks.py / pdf_older.py.
"""
from __future__ import annotations

import collections
import csv
import re
import shutil
import sys
from pathlib import Path

import pandas as pd

from xc_data.parse.formats import rows as B
from xc_data.parse.formats import text_blocks as BH
from xc_data.parse.formats import pdf_older as BP
from xc_data.parse.formats import html_pages as HT
from xc_data.parse.formats import pdf_lines as FA
from xc_data.parse.formats import pdf_layout as FB
from xc_data.parse.formats import pdf_pages as P17
from xc_data.parse.formats.rows import ROOT

PART = "backfill"

OUT_RES = ROOT / "data/interim/results_parts/backfill"
OUT_RACES = ROOT / "data/meets/races_parts/backfill.csv"
OUT_LOG = ROOT / "data/meets/parse_log_backfill.md"
OUT_GAPS = ROOT / "data/meets/team_gaps_backfill.csv"
SEASONS = (2010, 2011, 2012, 2013)
MIN_USPORTS = 3

COLS = ["race_id", "place", "name_raw", "first", "last", "team_raw", "team_code", "time_s", "status", "bib",
        "year_of_eligibility", "is_usports"]
RACE_COLS = ["race_id", "meet_id", "season", "date", "sex", "distance_km", "race_type", "source_url", "source_format",
             "n_rows", "n_finishers", "parse_status", "parse_notes"]

# ---------------------------------------------------------------------------------------------- handlers
PDF_FRAGMENT = "pdf"


def _pdfA_lines(path):
    plain, lay = BP.load_pages(path)
    return "\n".join(plain).split("\n"), plain, lay


def h_ew(path, meet_id, strip_pace=False, **kw):
    lines, plain, lay = _pdfA_lines(path)
    if strip_pace:      # rows end '... 18:52 * 3:08 5:03' (avg per km / per mile): drop the two pace columns
        lines = [re.sub(r"(?:\s+\*)?\s+\d:\d{2}\s+\d:\d{2}\s*$", "", l) for l in lines]
    slug = re.sub(r"^\d{4}-", "", meet_id)
    out = []
    for r in FA.parse_ew(lines, slug):
        if r.skip_reason:
            continue
        nr_ = B.from_pdfA_race(r, "easyware (pdfA)")
        fixed = 0
        for x in nr_["rows"]:         # a lone grade token ('R', 'E2') the shared parser left on the end of the name
            m = re.search(r"\s+(R|E\d)$", x["name"])
            if m and x["last"] and x["last"].endswith(m.group(0)):
                x["name"] = x["name"][:m.start()]
                x["last"] = x["last"][:-len(m.group(0))]
                x["yr"] = x["yr"] or m.group(1)
                fixed += 1
        if fixed:
            nr_["notes"].append(f"{fixed} grade tokens (R/E#) stripped from the end of names")
        out.append(nr_)
    return out


def h_brock(path, meet_id, **kw):
    lines, plain, lay = _pdfA_lines(path)
    slug = re.sub(r"^\d{4}-", "", meet_id)
    out = []
    for r in FA.parse_brock(lines, slug):
        n = B.from_pdfA_race(r, "brock (pdfA)")
        for x in n["rows"]:         # source columns are 'Last Name First Name'; the shared parser read them first-last
            x["first"], x["last"] = x["last"], x["first"]
            x["name"] = f"{x['first']} {x['last']}".strip()
        n["notes"].append("source columns are Last Name, First Name: first/last swapped after the shared Brock parser")
        out.append(n)
    return out


def _dot_times(pages):
    """Hy-Tek 'Finals' printed as mm.ss (23.15) -> mm:ss so the shared Hy-Tek parser reads them."""
    return [re.sub(r"(?<=\s)(\d{2})\.(\d{2})(?=(?:\s+\d+)?\s*$)", r"\1:\2", pg, flags=re.M) for pg in pages]


def h_pdfB(path, meet_id, dot=False, **kw):
    plain, lay = P17.load_pages(path)
    notes_extra = []
    if dot:
        plain, lay = _dot_times(plain), _dot_times(lay)
        notes_extra.append("times printed mm.ss in the source were read as mm:ss")
    fam, kept, skipped = FB.parse_file(meet_id, path.name, plain, lay)
    # union-merge races that the page-by-page parser split (same title and sex): key rows on (name, time)
    merged, idx = [], {}
    for r in kept:
        k = (r["title"].replace("....", ""), r["sex"])
        tgt = merged[idx[k]] if k in idx else None
        if tgt is not None:
            seen = {(x["name"], x.get("time_s")) for x in tgt["rows"]}
            add = [x for x in r["rows"] if (x["name"], x.get("time_s")) not in seen]
            if len(r["rows"]) - len(add) < 0.5 * min(len(r["rows"]), len(tgt["rows"])):
                # different division with the same heading (e.g. Inland Empire): keep it as its own race
                nk = sum(1 for m_ in merged if (m_["title"], m_["sex"]) == (r["title"], r["sex"])) + 1
                r["division"] = f"div{nk}"
                merged.append(r)
                continue
            tgt["rows"] += add
            tgt["notes"] = list(dict.fromkeys(tgt.get("notes", []) + r.get("notes", []) + (["rows of one event printed on several page groups were union-merged"] if add else [])))
        else:
            idx[k] = len(merged)
            merged.append(r)
    for r in merged:
        if "rows of one event printed on several page groups were union-merged" in r.get("notes", []):
            r["rows"].sort(key=lambda x: (x.get("place") is None, x.get("place") or 0, x.get("time_s") or 1e9))
    kept = merged
    out = []
    for r in kept:
        fixed = 0
        for x in r["rows"]:        # lone year/grade token ('R', 'E3') left on the end of the name by the shared Hy-Tek parser
            m = re.search(r"\s+(R|E\d)$", x["name"])
            if m:
                x["name"] = x["name"][:m.start()]
                if x.get("last") and x["last"].endswith(m.group(0)):
                    x["last"] = x["last"][:-len(m.group(0))]
                x["yr"] = x.get("yr") or m.group(1)
                fixed += 1
        if fixed:
            r.setdefault("notes", []).append(f"{fixed} grade tokens (R/E#) stripped from the end of names")
        rows = [B.row(x.get("place"), x["name"], x.get("team"), x.get("time_s"), x.get("status") or ("FIN" if x.get("time_s") is not None else "DNF"),
                      x.get("bib"), x.get("yr"), x.get("first"), x.get("last")) for x in r["rows"]]
        out.append(B.nr(r["title"], r["sex"], r.get("dist_km"), rows, list(r.get("notes", [])) + notes_extra, r.get("division") or "", f"{fam} (pdfB)"))
    return out, skipped


def h_rseq_off(path, meet_id, **kw):
    plain, lay = BP.load_pages(path)
    return BP.rseq_official(plain)


def h_rseq12(path, meet_id, **kw):
    plain, lay = BP.load_pages(path)
    return BP.rseq2012(plain)


def h_aus(order, seq=False):
    def f(path, meet_id, **kw):
        plain, lay = BP.load_pages(path)
        return BP.aus_pdf(plain, order, seq_places=seq)
    return f


def h_stfx12(path, meet_id, **kw):
    plain, lay = BP.load_pages(path)
    return BP.stfx2012(plain)


def h_chip_pdf(sexes=None):
    def f(path, meet_id, **kw):
        plain, lay = BP.load_pages(path)
        return BH.chip_text("\n".join(lay), sexes)
    return f


def h_plaines_pdf(path, meet_id, **kw):
    plain, lay = BP.load_pages(path)
    return BP.ruler_races(lay, re.compile(r"RÉSULTATS\s+(\w+)"), dict(place=0, bib=1, name=2, team=3, time=4), family="plaines_ruler")


def h_generic_html(path, meet_id, row=None, meet_type="", **kw):
    fo = HT.parse_file(row, meet_type)
    if fo.status != "parsed":
        return [], [fo.reason]
    return [B.from_html_race(r, "html_txt generic (" + fo.kind + ")") for r in fo.races], []


def _html(fn, **kw2):
    def f(path, meet_id, **kw):
        return fn(HT.trackie_text(path), **kw2)
    return f


def h_ronpynn13(path, meet_id, **kw):
    t = BH.clean(HT.trackie_text(path))
    return BP.ruler_races([t], re.compile(r"INDIVIDUAL RESULTS:\s+(\w+)", re.I),
                          dict(place=0, bib=2, name=3, team=5, time=6), family="ruler_html")


def _ruler(head, colspec, title_fn=None, dist=None, tag="ruler"):
    def f(path, meet_id, **kw):
        plain, lay = BP.load_pages(path)
        return BP.ruler_races(lay, re.compile(head, re.I), colspec, title_fn=title_fn, default_dist=dist, family=tag)
    return f


def _rx(head, row_rx, title_fn, tag):
    hre, rre = re.compile(head), re.compile(row_rx)

    def f(path, meet_id, **kw):
        plain, lay = BP.load_pages(path)
        return BP.regex_races(lay, hre, rre, title_fn, family=tag)
    return f


# plan: basename -> handler (or ('skip', reason))
SKIP = "skip"
PLAN = {
    # ---- 2010
    "798_trackie_page.html": h_generic_html,
    "797_trackie_page.html": _html(BH.unbopen2010),
    "2271_trackie_page.html": _html(BH.rms_text),
    "794_trackie_page.html": _html(BH.chip_text),
    "rseq_2010_101030-m.pdf": h_rseq_off, "rseq_2010_101030-f.pdf": h_rseq_off,
    "2010-cis-full-complete-results.pdf": h_ew,
    # ---- 2011
    "aus-league-meet-1.pdf": h_pdfB,
    "mcgill-x-country-open-2011.pdf": h_ew,
    "2011cougartrotresults.pdf": h_pdfB,
    "western_international_2011.pdf": h_ew,
    "2011uofsopen.pdf": lambda p, m, **kw: h_pdfB(p, m, dot=True),
    "AUSLeague42011.pdf": h_pdfB,
    "Brook-Open2011.pdf": lambda p, m, **kw: BP.brock_old(BP.load_pages(p)[0], 2011),
    "2011-10-29-AUS-champs.pdf": h_aus("LF"),
    "rseq_2011_111029-m.pdf": h_rseq_off, "rseq_2011_111029-f.pdf": h_rseq_off,
    "2011ProvincialOpenXCChampionships.pdf": h_pdfB,
    "1080_trackie_page.html": _html(BH.chip_text, default_sexes=("F", "M")),
    "1082_trackie_page.html": h_generic_html,
    "1093_trackie_page.html": h_generic_html,
    "1097_trackie_page.html": _html(BH.rms_text),
    "1107_trackie_page.html": _html(BH.oua2011),
    "1114_trackie_page.html": _html(BH.cis2011),
    # ---- 2012
    "1621_trackie_page.html": h_generic_html,
    "1639_trackie_page.html": _html(BH.rbd_text),
    "1659_trackie_page.html": h_generic_html,
    "1669_trackie_page.html": _html(BH.place_name_school),
    "1663_trackie_page.html": _html(BH.vicm_rms_stacked),
    "1629_trackie_page.html": lambda p, m, **kw: BH.swap_comma_names(h_generic_html(p, m, **kw)[0]),
    "1655_trackie_page.html": h_generic_html,
    "2012_Cougar_Trot.pdf": h_pdfB,
    "AUS-League-Meet-2-2012.pdf": h_stfx12,
    "2012_western_international_results.pdf": h_ew,
    "VertetOr2012XC.pdf": h_ew,
    "MustangOpen2012.pdf": h_ew,
    "2012-AUS-Cross-Country-ACADIA.pdf": h_chip_pdf(),
    "RougeEtOr2012-xc.pdf": h_plaines_pdf,
    "2012-10-13 UNB-STU-OPEN.pdf": h_aus("FL"),
    "2012_Brock_Open.pdf": lambda p, m, **kw: BP.brock_old(BP.load_pages(p)[0], 2012),
    "Results-OUA2012-XC.pdf": h_pdfB,
    "Championnat_provincial_de_cross_country_2012_resultats.pdf": h_rseq12,
    "2012CISX-Country.pdf": h_ew,
    # ---- 2013
    "2013-laurentian-open-xc.pdf": h_pdfB,
    "unb-stu-invite-xc-2013.pdf": h_aus("FL", seq=True),
    "2013-McGill-Open-XC.pdf": h_ew,
    "QueensInvite2013-xc.pdf": h_ew,
    "CougarTrot2013.pdf": h_pdfB,
    "2013-western-international-results-package.pdf": h_ew,
    "AUS-XC-meet3-2013.pdf": h_pdfB,
    "2013USCCResultsFull.pdf": h_pdfB,
    "MustangOpen2013.pdf": lambda p, m, **kw: h_ew(p, m, strip_pace=True),
    "2013InterconferenceXC-v2.pdf": h_pdfB,
    "2013-Brock-Open-Results.pdf": h_brock,
    "2013OUA-XC.pdf": h_ew,
    "rseq_2013_131026-m.pdf": h_rseq_off, "rseq_2013_131026-f.pdf": h_rseq_off,
    "2013-cis-xc-complete.pdf": h_ew,
    "2304_trackie_page.html": _html(BH.windsor_intrasquad),
    "2324_trackie_page.html": h_generic_html,
    "2260_trackie_page.html": _html(BH.vicm_stacked2),
    "2262_trackie_page.html": h_generic_html,
    "2265_trackie_page.html": _html(BH.rouge2013),
    "2372_trackie_page.html": _html(BH.bowles),
    "2316_trackie_page.html": h_generic_html,
    "2374_trackie_page.html": h_generic_html,
    "2331_trackie_page.html": h_ronpynn13,
    "2380_trackie_page.html": _html(BH.bronco),
    "2008_trackie_page.html": h_generic_html,
    "2326_trackie_page.html": h_generic_html,
    "StewartCup2013.pdf": lambda p, m, **kw: BP.stewart2013(BP.load_pages(p)[0]),
    # US meets (ruler-table families)
    "NotreDameXC2012.pdf": _rx(r"\b(?P<sex>MEN|WOMEN) TEAM RESULTS - (?P<div>\w+)",
                               r"^\s*(?P<pl>\d+)\s+(?:\d+\s+)?(?P<name>\S.*?)\s{2,}(?P<team>\S.*?)\s{2,}(?P<yr>[A-Z]{2})\s+(?P<t>\d{1,2}:\d{2}(?:\.\d+)?)\s*$",
                               lambda m: f"Notre Dame {m.group('sex')} {m.group('div')}", "notre_dame"),
    "2013-xc-notre-dame.pdf": _rx(r"NOTRE DAME CROSS COUNTRY INVITATIONAL (?P<sex>MEN|WOMEN) (?P<div>\w+)",
                                  r"^\s*(?P<pl>\d+)\s+(?:\d+\s+){0,2}(?P<name>[A-Za-z][^\d]*?)\s{2,}(?P<team>\S.*?)\s{2,}(?:(?P<yr>[A-Z]{2})\s+)?(?P<t>\d{1,2}:\d{2}(?:\.\d+)?)\s*$",
                                  lambda m: f"Notre Dame {m.group('sex')} {m.group('div')}", "notre_dame"),
    "Blugold-xc-2012.pdf": _ruler(r"^\s*(Boys|Girls) (Varsity)\s*$", dict(place=0, bib=1, name=2, yr=3, team=4, time=5),
                                  title_fn=lambda m: f"{'Men' if m.group(1).lower()=='boys' else 'Women'} Varsity", dist=None, tag="blugold"),
    "2013_Blugold_Invitational.pdf": _ruler(r"^\s*(Men|Women) (Overall)\s*$", dict(place=0, name=2, yr=3, team=4, time=5),
                                            title_fn=lambda m: f"{m.group(1)} Overall", tag="blugold"),
    "SealEarl2011Results.pdf": _rx(r"COLLEGIATE (?P<sex>MEN|WOMEN) OVERALL RESULTS",
                                   r"^\s*(?P<pl>\d+)\s+(?:\d+\s+)?(?P<bib>\d+)\s+(?P<name>\S.*?)\s+[MF]\s+(?P<t>\d{1,2}:\d{2}(?:\.\d+)?)\s+(?P<team>\S.*?)\s*$",
                                   lambda m: f"Collegiate {m.group('sex')} Overall", "loyola_rx"),
    "2013-Louisville-Classic.pdf": h_pdfB,
    "HoffmannResultsXC2013.pdf": h_pdfB,
    "Geneseo_Invite_2013.pdf": h_pdfB,
    "XC-Inland-Empire2013.pdf": h_pdfB,
}

SKIP_FILES = {
    "QueensXCountryResults2011.pdf": "Queen's Invitational 2011 is a 4-runner team listing (runner split times and team totals, no individual finish places and teams entered as A/B squads). Not parsed: individual places would have to be derived from split times. Skipped, not attempted further (Canadian field: Waterloo, Guelph, Queen's, Trent ...)",
    "NotreDameGold2011.pdf": "Notre Dame 2011 (US meet): individual rows wrap onto two lines (name/school, then class/time), which the line-based ruler parser does not handle; only Windsor is a U SPORTS team. Not parsed (the 2012 and 2013 Notre Dame files were parsed; no U SPORTS athletes found there)",
    "BeaverClassicXC2012.pdf": "Beaver Classic 2012 (US meet, Corvallis OR): two-column page layout with place/score/name/school interleaved; only U of Victoria runners are U SPORTS. Not parsed",
    "VictoriaWashinton2011-results.pdf": "Western Washington Invitational 2011 (US meet): glyph text with '$' for spaces and fused bib+surname ('343Chelimo'); U Victoria and UBC are the only U SPORTS teams. Not parsed",
    "2013WWU40thAnnualClassicResult.pdf": "Western Washington Classic 2013 (US meet): 'Place Tm Bib First Last Team Time' text, not parsed (time-boxed); U Victoria/UBC/Trinity Western are the U SPORTS teams",
    "EmeraldCityXC2013.pdf": "Emerald City Open 2013 (US/club meet, Seattle): 'place LAST FIRST TEAM time score' columns, not parsed (time-boxed)",
    "2013AugustanaXCResults.pdf": "Augustana ACAC Grand Prix 2013: college (ACAC) series; CCAA is deferred, and no U SPORTS teams",
    "1670_trackie_page.html": "Paul Short Run 2012 (Lehigh, US meet): multi-division runhigh dump (Gold/Brown/White, 332 and 676 rows with repeated lists); the 10 U SPORTS rows seen are not worth a bespoke parser. Not parsed",
    "UBC-X-Open-2011.pdf": "UBC Open 2011: individual rows have no team/club column (team names appear only in a separate scoring table), so U SPORTS status cannot be assigned; not parsed",
    "RoyGriak2012.pdf": "very large multi-division US meet (Gold D-I / Maroon D-II / D-III); the shared pdfB Roy Griak parser only reads the 'Maroon' headers and returns incomplete lists (148 of 249 places); only 8 U SPORTS athletes found in what it parsed. Not parsed, not attempted further",
    "RoyGriak2013.pdf": "very large multi-division US meet (Gold D-I / Maroon D-II / D-III); the shared pdfB Roy Griak parser only reads the 'Maroon' headers and returns incomplete lists (230 of 244 places, ties out of order); 12 U SPORTS athletes in what it parsed. Not parsed, not attempted further",
    "2012CISX-Country.pdf~": "",
    "QSSF-Prov-2011.pdf": "duplicate of the official RSEQ PDFs (rseq_2011_111029-m/f.pdf), which are parsed instead",
    "resultats-championnat-provincial-de-cross-country-2013.pdf": "Trackie copy of the 2013 RSEQ provincials holding every category (benjamin to senior); the official universitaire PDFs (rseq_2013_131026-m/f.pdf) are parsed instead",
    "FISU-X-2012.pdf": "FISU World University XC (national teams, no school affiliation); not a U SPORTS race",
    "13_chris_mccubbins_provincials_individual_results.pdf": "Manitoba provincial age-class championships (PeeWee to Masters, Athletics Manitoba); no university race",
    "bc-xc-2011.pdf": "BC provincial age-class championships (masters and youth categories, club teams); no university race parsed",
}


def plan_for(base):
    if base in SKIP_FILES:
        return SKIP, SKIP_FILES[base]
    return PLAN.get(base, None), ""


# ---------------------------------------------------------------------------------------------- team mapping
import xc_data.teams as ST                      # noqa: E402
from xc_data.parse.formats import pdf_layout_common as PBC  # noqa: E402
from xc_data.parse.formats import pdf_lines_common as PAC   # noqa: E402

ATL_RE = re.compile(r",\s*(NS|NB|PE|PEI|NL)\b|Halifax|Fredericton|Moncton|Antigonish|Wolfville|Sackville", re.I)


# Local supplements (xc_data/teams.py is read-only): short forms seen in 2010-2013 files. '' = every meet.
GLOBAL_FIX = {
    "U QUENNS": ("QUEE", 1), "TRINITYWESTERNSPARTN": ("TRIN", 1), "TRINITYWSTRNSPARTANS": ("TRIN", 1), "TRINITYWESTERNSPARTANS": ("TRIN", 1),
    "LAKEHEAD T WOLVES": ("LAKE", 1), "UMONCTON": ("MONC", 1), "WILFRED LAURIER": ("WLAU", 1), "QUEBEC A MONTREAL": ("UQAM", 1),
    "TROIS RIVIERES": ("UQTR", 1), "LAURENTIAN LADY VEES": ("LAUR", 1), "U DE M": ("", None),
    "UNIVERSITY OF NB": ("UNB", 1), "ACADIA UNINVERSITY": ("ACAD", 1), "UALBERTA": ("ALBE", 1), "U OF S B": ("SASK", 1),
    "SASK HUSKIES WHITE": ("SASK", 1), "SASK HUSKIES GREEN": ("SASK", 1), "U OF S A": ("SASK", 1),
}
MEET_FIX = {
    "don-mills": {"BADGERS": ("BROC", 1), "PALADINS": ("RMC", 1), "WARRIORS": ("WATE", 1)},
    "saskatchewan-open": {"U OF S A": ("SASK", 1), "U OF S GREEN": ("SASK", 1), "U OF S WHITE": ("SASK", 1), "SASK HUSKIES GREEN": ("SASK", 1), "ALBERTA BEARS A": ("ALBE", 1)},
    "cougar-trot": {"U OF S A": ("SASK", 1), "U OF S GREEN": ("SASK", 1), "U OF S WHITE": ("SASK", 1), "UOF SASKATCHEWAN": ("SASK", 1)},
    "stewart-memorial": {"HUSKIES GREEN": ("SASK", 1), "HUSKIES WHITE": ("SASK", 1), "BEARS PANDAS": ("ALBE", 1)},
    "stewart-cup": {"HUSKIES GREEN": ("SASK", 1), "BEARS PANDAS": ("ALBE", 1), "UOF SASKATCHEWAN": ("SASK", 1)},
    "aus-": {"SAINT THOMAS": ("STTH", 1), "UNIVERSITE DE MO": ("MONC", 1), "UNIVERSITE DE MONC": ("MONC", 1)},
    # Hargett Harrison 2012 (Oakland CC, Michigan): 'Western Universi' is Western University (Ontario): the runners (Blackney,
    # Balestrini, Parrot-Migas, Armstrong, Andrin ...) are the Mustangs listed on the 2012 Mustang Open results
    "hargett-harrison": {"WESTERN UNIVERSI": ("WEST", 1)},
}


def map_any(raw, slug, meet_type, region):
    raw = (raw or "").strip()
    if not raw:
        return "", 0, "blank"
    k_ = ST.normalise_team(raw)
    for ms, tbl in MEET_FIX.items():
        if ms in slug and k_ in tbl:
            return tbl[k_][0], tbl[k_][1], "meet-fix"
    if k_ in GLOBAL_FIX and GLOBAL_FIX[k_][1] and meet_type != "us_meet":
        return GLOBAL_FIX[k_][0], 1, "local-fix"
    code, isu, how = ST.resolve_team(raw, slug, meet_type, region)
    if isu == 1:
        return code, 1, how
    if meet_type == "us_meet":
        return "", 0, how
    code, us, how2 = PBC.resolve_team(raw, slug)
    if us:
        return code, int(us), "pdfB-" + how2
    c2, u2 = PAC.map_team2(raw, slug)
    if u2:
        return c2, int(u2), "pdfA-local"
    if region == "ATL":
        # Atlantic abbreviations used by the Chip-timing sheets
        k = ST.normalise_team(raw)
        tbl = {"UDM": ("MONC", 1), "SMU R": ("STMA", 1), "SMU": ("STMA", 1), "ACA": ("ACAD", 1), "ACADIA": ("ACAD", 1)}
        if k in tbl:
            return tbl[k][0], 1, "atl-abbrev"
    return "", 0, how


# ---------------------------------------------------------------------------------------------- filters
AGE_RE = re.compile(r"\b\d{1,2}\s*-\s*\d{1,2}\b|\b\d{1,2}\s*years?\b|\bgirls?\b|\bboys?\b|\bpee ?wee|\bbantam|\bmidget|\bjuv|"
                    r"\bmasters?\b|\bcadet|\bbenjamin|\bminime|\bvet", re.I)


def keep_race(r, meet_type):
    t = (r["title"] or "") + " " + (r["division"] or "")
    if B.YOUTH_RE.search(t) and not re.search(r"univ", t, re.I):
        return False, f"youth/age-class/masters title {r['title'][:50]!r}"
    if AGE_RE.search(t) and not re.search(r"univ|20\+", t, re.I):
        return False, f"age-class title {r['title'][:50]!r}"
    if re.search(r"half[- ]split", t, re.I):
        return False, f"half-split timing list, not a separate race {r['title'][:50]!r}"
    if r["dist"] is not None and not (3.9 <= r["dist"] <= 13):
        return False, f"distance {r['dist']} km outside 3.9-13 km {r['title'][:50]!r}"
    if r["sex"] not in ("M", "F"):
        return False, f"sex undetermined {r['title'][:50]!r} ({len(r['rows'])} rows)"
    if len(r["rows"]) < 3:
        return False, f"fewer than 3 rows {r['title'][:50]!r}"
    return True, ""


def slugify(s):
    return B.PB.slug(s)


def source_text(path):
    if path.suffix.lower() == ".pdf":
        try:
            return "\n".join(BP.load_pages(path)[0])
        except Exception:
            return ""
    return HT.trackie_text(path) if path.name.endswith("_trackie_page.html") else ""


# ---------------------------------------------------------------------------------------------- main
def main(ocr_hook=True):
    stub = pd.read_csv(ROOT / "data/meets/races_stub.csv")
    stub = stub[stub.season.isin(SEASONS)].reset_index(drop=True)
    meets = pd.read_csv(ROOT / "data/meets/meets.csv").set_index("meet_id")
    if OUT_RES.exists():
        shutil.rmtree(OUT_RES)
    OUT_RES.mkdir(parents=True, exist_ok=True)

    file_log = []                              # dict per stub row
    pending = collections.defaultdict(list)    # meet_id -> list of NR
    for _, r in stub.iterrows():
        path = ROOT / r.local_path
        base = path.name
        mt = meets.loc[r.meet_id, "meet_type"]
        fl = dict(season=int(r.season), meet_id=r.meet_id, base=base, status="", reason="", n_found=0, kept=0, family="", skipped=[])
        file_log.append(fl)
        h, why = plan_for(base)
        if h == SKIP:
            fl.update(status="skipped", reason=why)
            continue
        if base in OCR_FILES:
            fl.update(status="ocr")
            if ocr_hook:
                try:
                    from xc_data.parse.formats import ocr_hytek as bf_ocr
                    res = bf_ocr.parse(path, r.meet_id, mt)
                    races, sk = res
                except Exception as e:                # noqa: BLE001
                    fl.update(status="failed", reason=f"OCR parse exception {type(e).__name__}: {e}")
                    continue
                for x in races:
                    x.update(meet_id=r.meet_id, file=base, url=r.result_url, season=int(r.season), fmt="pdf", ocr=True)
                    pending[r.meet_id].append(x)
                fl.update(status="parsed (OCR)", n_found=len(races), skipped=list(sk))
            continue
        if h is None:
            fl.update(status="skipped", reason="no parser for this layout (not attempted)")
            continue
        if not path.exists():
            fl.update(status="failed", reason="file missing on disk")
            continue
        try:
            res = h(path, r.meet_id, row=r, meet_type=mt)
        except Exception as e:                        # noqa: BLE001
            import traceback
            traceback.print_exc()
            fl.update(status="failed", reason=f"parser exception {type(e).__name__}: {e}")
            continue
        skipped = []
        if isinstance(res, tuple):
            res, skipped = res
        txt = source_text(path)
        fam = res[0]["family"] if res else ""
        fl.update(status="parsed" if res else "skipped", n_found=len(res), family=fam, skipped=list(skipped),
                  reason="" if res else "parser found no races/rows")
        for x in res:
            x.update(meet_id=r.meet_id, file=base, url=r.result_url, season=int(r.season), file_text=txt,
                     fmt="pdf" if base.lower().endswith(".pdf") else "html", ocr=False)
            pending[r.meet_id].append(x)

    race_rows, gaps = [], collections.Counter()
    gap_ex = {}
    problems, skipped_races = [], []
    by_file = {fl["base"]: fl for fl in file_log}
    for mid in sorted(pending):
        m = meets.loc[mid]
        mt, date = m.meet_type, m.date
        slug = mid[5:]
        loc = str(m.location)
        region = "ATL" if (m.conference == "AUS" or ATL_RE.search(loc)) else ""
        cands = []
        for r in pending[mid]:
            ok, why = keep_race(r, mt)
            if not ok:
                skipped_races.append((mid, r["file"], why))
                by_file[r["file"]]["skipped"].append(why)
                continue
            cands.append(r)
        # map teams
        for r in cands:
            n_us = n_col = 0
            for x in r["rows"]:
                code, us, how = map_any(x["team"], slug, mt, region)
                x["code"], x["us"] = code, us
                n_us += us
                if x["team"] and not us:
                    gaps[(x["team"], mt)] += 1
                    gap_ex.setdefault((x["team"], mt), mid)
                if B.COLLEGE_TEAM_RE.search(x["team"] or ""):
                    n_col += 1
            note = B.repair_wrapped_places(r["rows"])
            if note:
                r["notes"].append(note)
            teamed = sum(1 for x in r["rows"] if x["team"])
            r["n_us"], r["n_teamed"] = n_us, teamed
            t = r["title"] + " " + (r["division"] or "")
            r["collegial"] = bool(B.COLLEGIAL_RE.search(t)) or (teamed > 0 and n_col >= 0.9 * teamed and mt != "us_meet")
        # drop duplicate lists (same sex, identical place/name sequence)
        uniq = []
        for r in cands:
            sig = (r["sex"], tuple((x["place"], x["name"]) for x in r["rows"]))
            dup = next((u for u in uniq if u[0] == sig), None)
            if dup:
                by_file[r["file"]]["skipped"].append(f"duplicate list of {dup[1]['title'][:40]!r} (identical rows)")
                continue
            uniq.append((sig, r))
        cands = [u[1] for u in uniq]
        kept = []
        for r in cands:
            has_team = r["n_teamed"] > 0
            if has_team and r["n_us"] < MIN_USPORTS and mt not in ("nationals", "conference") and not (r["collegial"] and r["n_teamed"] >= MIN_USPORTS):
                why = f"only {r['n_us']} U SPORTS athletes among {len(r['rows'])} rows; nothing to rate ({r['title'][:40]!r})"
                skipped_races.append((mid, r["file"], why))
                by_file[r["file"]]["skipped"].append(why)
                continue
            kept.append(r)
        for r in list(kept):
            if r["n_teamed"] == 0 and any(o is not r and o["sex"] == r["sex"] and o["n_teamed"] > 0 for o in kept):
                why = f"no team column in source and another {r['sex']} race with teams exists in the meet (open/community list): {r['title'][:50]!r}"
                skipped_races.append((mid, r["file"], why))
                by_file[r["file"]]["skipped"].append(why)
                kept.remove(r)
        groups = collections.defaultdict(list)
        for r in kept:
            groups[(r["sex"], r["collegial"])].append(r)
        for (sx, col), rs in groups.items():
            used = collections.Counter()
            for r in rs:
                sfx = "-col" if col else ""
                rid = f"{mid}-{sx}{sfx}"
                if len(rs) > 1:
                    d = slugify(r["division"] or re.sub(r"(?i)\b(event|#)\s*\d+|\b(women'?s?|men'?s?|womens|mens|run|cc|results?|race)\b|\d+(\.\d+)?\s*(km|k|m|meter)?", " ", r["title"])) \
                        or (f"{r['dist']:g}k" if r["dist"] else "race")
                    rid = f"{rid}-{d}"
                    used[rid] += 1
                    if used[rid] > 1:
                        rid = f"{rid}-{used[rid]}"
                r["race_id"] = rid
                out = []
                for x in r["rows"]:
                    out.append(dict(race_id=rid, place=x["place"], name_raw=x["name"], first=x["first"] or "", last=x["last"] or "",
                                    team_raw=x["team"], team_code=x["code"], time_s=("" if x["time_s"] is None else round(x["time_s"], 2)),
                                    status=x["status"], bib=x["bib"], year_of_eligibility=x["yr"], is_usports=x["us"]))
                vrows = [dict(o, time_s=(None if o["time_s"] == "" else o["time_s"])) for o in out]
                status, notes = B.validate_race(vrows, r["dist"], sx, r.get("file_text", ""), r.get("max_place"), r["family"])
                notes = list(r["notes"]) + notes
                if col:
                    notes.insert(0, "collegial race (kept with -col; CCAA deferred)")
                if not r["n_teamed"]:
                    status = "partial" if status == "ok" else status
                    notes.append("no team column in source: is_usports=0 for all; infer from other meets by name at merge" + (" (Nationals entries are all U SPORTS)" if mt == "nationals" else ""))
                elif r["n_us"] == 0 and mt != "us_meet":
                    notes.append("WARNING: no team string mapped to U SPORTS (see team_gaps_backfill.csv)")
                if re.search(r"intrasquad|inter-squad|time-trial", mid):
                    notes.append("single-team intrasquad/time trial: unrated at merge (rated=0)")
                notes.append(f"is_usports {r['n_us']}/{len(r['rows'])}")
                notes.append(f"family={r['family']}; file={r['file']}; title={r['title'][:60]!r}")
                n_fin = sum(1 for o in out if o["status"] == "FIN" and o["time_s"] != "")
                df = pd.DataFrame(out, columns=COLS)
                df["place"] = df["place"].astype("Int64")
                od = OUT_RES / str(r["season"])
                od.mkdir(parents=True, exist_ok=True)
                df.to_csv(od / f"{rid}.csv", index=False)
                race_rows.append(dict(race_id=rid, meet_id=mid, season=r["season"], date=date, sex=sx,
                                      distance_km=r["dist"] if r["dist"] is not None else "", race_type=mt, source_url=r["url"],
                                      source_format=r["fmt"], n_rows=len(out), n_finishers=n_fin, parse_status=status,
                                      parse_notes="; ".join(notes)))
                by_file[r["file"]]["kept"] += 1
                if status != "ok":
                    problems.append((rid, status, notes))

    race_rows.sort(key=lambda d: d["race_id"])
    OUT_RACES.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT_RACES, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, RACE_COLS)
        w.writeheader()
        w.writerows(race_rows)
    with open(OUT_GAPS, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["team_raw", "n_rows", "meet_type", "example_meet", "note"])
        for (t, mt), n in sorted(gaps.items(), key=lambda kv: -kv[1]):
            if mt == "us_meet":
                continue
            w.writerow([t, n, mt, gap_ex[(t, mt)], ""])
    from xc_data.parse.parts import backfill_log as bf_log
    bf_log.write_log(OUT_LOG, file_log, race_rows, problems, skipped_races, gaps, gap_ex, OUT_RES)
    c = collections.Counter((r["season"], r["parse_status"]) for r in race_rows)
    print("races written:", len(race_rows), dict(sorted(c.items())))


OCR_FILES = {"HargetteXC2012.pdf", "Results_StewartCupXC_12.pdf", "2013_StFX_Invitational_Results.pdf", "2011-results-quebec-x-country.pdf"}

