"""Part `test_2024_2026`: parse every chosen result file of the 2024-26 block into races.csv + results_parts/<race_id>.csv.

SPEC lists, per meet, which downloaded copy to parse and with which family. Hy-Tek and Time-Score-&-More
("rbd") files go through the pdf_layout readers; the rest use formats/word_layout.py and saved_pages.py.
Team mapping: xc_data/teams.py resolve_team (shared alias table, read only) plus PROPOSED aliases from
team_aliases_proposed.csv (this folder's proposals, applied here so the output is usable; the shared table
is not edited). Unresolved team strings are written to team_gaps.csv for review.

Run: .venv/bin/python -I xc_data/parse/run.py --part test_2024_2026
"""
from __future__ import annotations

import contextlib
import csv
import glob
import io
import json
import re
import sys
import pathlib
from collections import Counter, defaultdict

from xc_data.parse.paths import ROOT as PROJ, RAW_2024_2026 as RAW, OUT_2024_2026 as OUT
from xc_data.parse.formats.pdf_layout import parse_file, parse_hytek
from xc_data.teams import resolve_team, normalise_team
from xc_data.parse.formats import word_layout as fam
from xc_data.parse.formats import saved_pages as fm
from xc_data.parse.formats import hytek_columns as h2
from bs4 import BeautifulSoup

PART = "test_2024_2026"

RES = OUT / "results_parts"
RACE_COLS = ["race_id", "meet_id", "season", "date", "sex", "distance_km", "race_type", "source_url", "source_format",
             "n_rows", "n_finishers", "parse_status", "parse_notes"]
RES_COLS = ["race_id", "place", "name_raw", "first", "last", "team_raw", "team_code", "time_s", "status", "bib",
            "year_of_eligibility", "is_usports"]
ATL = re.compile(r",\s*(NS|NB|PE|PEI|NL|Nova Scotia|New Brunswick|Newfoundland|Prince Edward)", re.I)
YOUTH = re.compile(r"\b(\d{1,2}\s*[-&]\s*\d{1,2}|\d{1,2}\s*&\s*(U|Under)|\d{2}\+|U1\d|U20|Under|Masters?|Bantam|Midget|"
                   r"Juvenile|Youth|Junior|Benjamin|Minime|Cadet|Juv[ée]nile|Elementary|High School|HS|Midget|Kids?|"
                   r"Middle School|Coll[eé]gial|Relay|4x|Mixed)\b", re.I)

# meet_id -> list of entries: (file hash prefix | special key, family, kwargs)
#  families: pdfB (existing Hy-Tek / rbd parsers), sms, startline, racepro, rseq24, rseq25, wcc, hytek_pre, aus24,
#            hytek_text (Hy-Tek <pre> page), gap (generic column-gap; kwargs header_rx, sex, dist ...)
# ACAC GP Lethbridge 2025: the 'OPEN' entrants who are 2025 Calgary runners (same name, same sex, CALG in another
# 2025 race: CW 2025, U SPORTS 2025 or the 2025 Stewart Cup). Names as printed by RacePro ('LAST, FIRST' -> 'Last, First').
ACAC_2025_OPEN_CALG = frozenset({
    "Cook, Max", "Foley, Braden", "Mathews, Jackson", "Prezio, Sam", "Deausy, Kai", "Healy, Edward", "Bouma, Phoenix",
    "Schulz, Quinn",                                                                              # men 8 km (8 of 12)
    "Conrad, Jenna", "Jensen, Sophie", "Philp, Marcail", "Castillo, Eloisa", "Smith, Meagan", "Hickie, Jordis",
    "Westlake, Lauren", "Frasca, Lucy"})                                                          # women 6 km (8 of 9)
SPEC = {
    # ---------------- 2024
    "2024-48th-annual-purple-white-intrasquad": [("a2ad04", "pdfB", {})],
    "2024-aus-exhibition-cross-country-meet": [("24a179", "pdfB", {})],
    "2024-mcgill-xc-invitational": [("394494", "pdfB", {})],
    "2024-laurentian-xc-open": [("cf80f3", "pdfB", {})],
    "2024-vigars-salter-western-invitational": [("56cfd4", "pdfB", {})],
    "2024-joe-piane-invitational": [("e256b3", "pdfB", {})],
    "2024-cross-country-des-plaines": [("bfb01d", "pdfB", {})],
    "2024-stewart-cup-canwest": [("96289e", "pdfB", {"team_fill": ["e1d4a2", "1b7b29"]})],
    "2024-8-kay-marauder-invitational": [("55d718", "sms", {})],
    "2024-oua-championships": [("1095bf", "sms", {})],
    "2024-aus-championships": [("8d0271", "aus24", {})],
    "2024-cw-championships": [("0208c7", "racepro", {})],
    "2024-rseq-championships": [("687367", "rseq24", {"sex": "M", "dist": 8.0}),
                                ("3cd34a", "rseq24", {"sex": "F", "dist": 8.0})],
    "2024-usports-championships": [("acbce2", "startline", {"sex": "M", "dist": 8.0}),
                                   ("0e63a0", "startline", {"sex": "F", "dist": 8.0})],
    "2024-invitation-vert-or-jean-pierre-lemelin-de-cross-country-cham": [
        ("f9b0bf", "sportchrono_ocr", {"ocr": "f9b0bf_XC_m_RESULTS_2024-10-12_SHERBROOKE.ocr.jsonl", "sex": "M", "dist": 8.0, "expected_n": 97,
                                       "fill_html": "vertor2024_M.html"}),
        ("8fa575", "sportchrono_ocr", {"ocr": "8fa575_XC_w_RESULTS_2024-10-12_SHERBROOKE.ocr.jsonl", "sex": "F", "dist": 8.0, "expected_n": 69,
                                       "fill_html": "vertor2024_F.html"})],
    "2024-dakota-classic-university": [("trackie:9755", "webscorer_tables", {})],
    "2024-running-room-grand-prix-4-acac": [("c5e61c", "gp_sheet", {}), ("b52803", "gp_sheet", {})],
    "2024-st-olaf-invitational": [("fb9a84", "two_col_rows", {"sex": "M", "dist": 8.0}),
                                  ("40de2b", "two_col_rows", {"sex": "F", "dist": 6.0})],
    "2024-don-mills-open": [("437760", "sms_html", {})],
    "2024-aus-moncton-classique-de-xc": [("trackie:9760", "hytek_text", {})],
    "2024-capital-xc-challenge-carleton-capital-challenge": [("1e0b0c", "hytek_layout", {"sex": "M", "dist": 6.0}),
                                                             ("3b5097", "hytek_layout", {"sex": "F", "dist": 6.0})],
    # ---------------- 2025
    "2025-intrasquad-purple-and-white-49th-edition": [("616d6c", "pdfB", {})],
    "2025-laurentian-xc-open-5km": [("780687", "pdfB", {})],
    "2025-vigars-salter-western-invitational": [("74f234", "pdfB", {})],
    "2025-dalhousie-open": [("bf3fe1", "pdfB", {})],
    "2025-mcgill-invitational": [("43a456", "pdfB", {})],
    "2025-bill-roe-wwu-classic": [("c0b122", "pdfB", {})],
    "2025-joe-piane-notre-dame-invitational": [("9f0106", "pdfB", {})],
    "2025-cross-country-des-plaines": [("ad3481", "pdfB", {})],
    "2025-aus-championships": [("4802a2", "pdfB", {})],
    "2025-oua-championships": [("b69d4f", "pdfB", {})],
    "2025-usports-championships": [("16c45a", "pdfB", {})],
    "2025-western-canadian-cross-country-challenge-stewart-cup": [("a780cf", "wcc", {"dist": 8.0})],
    "2025-marauder-bayfront-open-8-kay-marauder-invitational-mcmaster": [("6ceda4", "sms", {})],
    "2025-cw-championships": [("75925b", "hytek_pre", {})],
    "2025-rseq-championships": [("b5d8ab", "rseq25", {"sex": "M", "dist": 8.0}),
                                ("f1bb31", "rseq25", {"sex": "F", "dist": 8.0})],
    "2025-aus-inv-1": [("trackie:7044", "hytek_text", {})],
    "2025-don-mills-open": [("manual:results_unknown.pdf", "sms", {})],
    "2025-capital-xc-challenge-carleton-capital-challenge": [
        ("04c04f", "gap", {"header_rx": r"^Place Bib Name Club", "sex": "M", "dist": 6.0}),
        ("5f6c33", "gap", {"header_rx": r"^Place Bib Name Club", "sex": "F", "dist": 6.0})],
    # ---------------- 2026
    "2026-purple-and-white-intrasquad": [("db0711", "pdfB", {})],
    "2026-laurentian-xc-open-5km-ramsey-tour": [("184570", "pdfB", {})],
    "2026-vigars-salter-western-invitational": [("d0a88c", "pdfB", {})],
    "2026-aus-championships": [("f89250", "pdfB", {})],
    "2026-oua-championships": [("0b40dc", "pdfB", {})],
    "2026-cw-championships": [("f89b3a", "wcc", {"dist": 8.0})],
    "2026-usports-championships": [("4e3610", "sms", {})],
    "2026-running-room-grand-prix-series-race-2": [("53b5ab", "gp_sheet", {"block_sex": ["F", "M"]})],
    "2026-running-room-grand-prix-series-race-4": [("af8c71", "gp_raceroster", {})],
    "2026-joe-piane-notr-e-dame-invitational": [("08ce5e", "joepiane26", {})],
    "2026-rseq-championships": [
        ("manual:rseq2026_8k_M.pdf", "athleticlive", {"sex": "M", "dist": 8.0, "capped": 100}),
        ("manual:rseq2026_8k_F.pdf", "athleticlive", {"sex": "F", "dist": 8.0, "capped": 100}),
        ("manual:rseq2026_6k_col_M.pdf", "athleticlive", {"sex": "M", "dist": 6.0, "capped": 100, "rid_suffix": "col",
                                                           "force_nonus": "collégial/junior race (CCAA colleges), kept as non-U SPORTS"}),
        ("manual:rseq2026_6k_col_F.pdf", "athleticlive", {"sex": "F", "dist": 6.0, "capped": 100, "rid_suffix": "col",
                                                           "force_nonus": "collégial/junior race (CCAA colleges), kept as non-U SPORTS"}),
        ("manual:rseq2026_8k_M_101plus.pdf", "athleticlive", {"sex": "M", "dist": 8.0, "extend": True}),
        ("manual:rseq2026_8k_F_101plus.pdf", "athleticlive", {"sex": "F", "dist": 8.0, "extend": True})],
    "2026-don-mills": [("manual:donmills2026.pdf", "sms", {})],
    # ---- pages saved by hand in a browser; 101+ pages are merged into the first-100 race
    "2026-invitation-ets-uqam-rseq-season-opener": [("manual:ets_uqam2026_M.pdf", "rseq_rentree", {"sex": "M", "dist": 6.0}),
                                                    ("manual:ets_uqam2026_F.pdf", "rseq_rentree", {"sex": "F", "dist": 6.0})],
    "2026-capital-xc-challenge-university-open": [("manual:capital2026_M.pdf", "gap", {"header_rx": r"^Place Bib Name Club", "sex": "M", "dist": 6.0}),
                                                  ("manual:capital2026_F.pdf", "gap", {"header_rx": r"^Place Bib Name Club", "sex": "F", "dist": 6.0})],
    "2026-invitation-vert-or-sherbrooke-invitational": [("manual:vertor2026_M.pdf", "vertor26", {"sex": "M", "dist": 8.0, "dist_note": "distance not printed; 8 km per the 2024 edition and the winning pace (men 2:57/km, women 3:22/km)"}),
                                                        ("manual:vertor2026_F.pdf", "vertor26", {"sex": "F", "dist": 8.0, "dist_note": "distance not printed; 8 km per the 2024 edition and the winning pace (men 2:57/km, women 3:22/km)"})],
    "2026-lakefront-marauder": [("manual:lakefront2026_M.pdf", "live", {"sex": "M", "dist": 8.0}),
                                ("manual:lakefront2026_M_101plus.pdf", "live", {"sex": "M", "dist": 8.0, "extend": True}),
                                ("manual:lakefront2026_F.pdf", "live", {"sex": "F", "dist": 8.0}),
                                ("manual:lakefront2026_F_101plus.pdf", "live", {"sex": "F", "dist": 8.0, "extend": True})],
    "2025-dakota-classic": [("manual:dakota2025_M.pdf", "webscorer_pdf", {"sex": "M", "dist": 8.0}),
                            ("manual:dakota2025_F.pdf", "webscorer_pdf", {"sex": "F", "dist": 8.0})],
    "2025-33rd-ronald-c-hoffmann-invitational": [("manual:hoffmann2025_tfrrs.pdf", "tfrrs", {})],
    "2024-ronald-c-hoffmann-invitational": [("manual:hoffmann2024_leone_M.pdf", "leone", {"sex": "M", "dist": 8.0}),
                                            ("manual:hoffmann2024_leone_F.pdf", "leone", {"sex": "F", "dist": 6.0})],
    "2026-wwu-bill-roe-cross-country-classic": [("manual:billroe2026_M.pdf", "pntfo", {"sex": "M", "dist": 8.0}),
                                                ("manual:billroe2026_F.pdf", "pntfo", {"sex": "F", "dist": 6.0})],
    "2024-stfx-invitational-8k": [("manual:stfx2024_M.pdf", "live", {"sex": "M", "dist": 8.0}),
                                  ("manual:stfx2024_F.pdf", "live", {"sex": "F", "dist": 8.0})],
    "2024-vancouver-spirit-run": [("manual:spirit2024_open.pdf", "startline_event", {"dist": 8.0}),
                                  ("manual:spirit2024_women.pdf", "startline_event", {"dist": 8.0})],
    "2025-vancouver-spirit-run": [("manual:spirit2025_open.pdf", "startline_event", {"dist": 8.0}),
                                  ("manual:spirit2025_women.pdf", "startline_event", {"dist": 8.0})],
    "2026-vancouver-spirit-run": [("manual:spirit2026_open.pdf", "startline_event", {"dist": 8.0}),
                                  ("manual:spirit2026_women.pdf", "startline_event", {"dist": 8.0})],
    "2026-dakota-classic": [("dac294", "gap", {"header_rx": r"^Place Competitor", "sex": "M", "dist": 8.0, "bib_idx": 0}),
                            ("108673", "gap", {"header_rx": r"^Place Competitor", "sex": "F", "dist": 8.0, "bib_idx": 0})],
    # ---- more saved pages (AUS 2026 regular season) and public files fetched by direct URL
    "2026-upei-invitational": [("manual:upei2026_F.html", "iat_html", {"sex": "F", "dist": 8.0}),
                               ("manual:upei2026_M.html", "iat_html", {"sex": "M", "dist": 8.0})],
    "2026-acadia-xc-invitational": [("manual:acadia2026_M.html", "iat_html", {"sex": "M", "dist": 8.0}),
                                    ("manual:acadia2026_F.html", "iat_html", {"sex": "F", "dist": 8.0})],
    "2026-moncton-classique-de-xc": [("manual:moncton2026_M.pdf", "hytek_2col", {"placed": False}),
                                     ("manual:moncton2026_F.pdf", "hytek_2col", {"placed": False})],
    "2025-manitoba-cross-country-championships": [("f3586f", "hytek_2col", {})],
    "2026-manitoba-cross-country-championships": [("13a368", "hytek_2col", {})],
    "2024-bill-roe-classic": [("1d6b78", "pdfB", {})],
    # ---- more pages saved by hand (originals in manual/as_saved_30nov_b/).
    # The Startline copies of Spirit Run 2026 women and Farm Fest 2026 women were saved too: they match the parsed
    # copies row for row (cross-checks, not parsed).
    "2025-moncton-invitational-la-classique-de-cross-country-universit": [("manual:moncton2025_M.pdf", "hytek_pdf", {}),
                                                                          ("manual:moncton2025_F.pdf", "hytek_pdf", {})],
    "2026-bill-dellinger-invitational": [("manual:dellinger2026.html", "watchathletics_html", {})],
    # ACAC GP Lethbridge 2025 (partial pages, used as far as they go): university runners are entered as 'OPEN'. In this
    # meet only, an 'OPEN' row is Calgary when the name is a 2025 Calgary runner in other 2025 races (16 of 21);
    # the other 5 'OPEN' rows stay non-U SPORTS. The pages hold finishers 1-30 of 53 (partial).
    "2025-acac-running-room-grand-prix-lethbridge": [("manual:acacgp2025_M.html", "racepro_html", {"open_as": ("OPEN (Calgary)", ACAC_2025_OPEN_CALG)}),
                                                     ("manual:acacgp2025_F.html", "racepro_html", {"open_as": ("OPEN (Calgary)", ACAC_2025_OPEN_CALG)})],
    "2025-st-olaf-invitational": [("manual:stolaf2025.html", "tfrrs_html", {})],
    "2026-st-olaf-invitational": [("manual:stolaf2026.html", "tfrrs_html", {})],
    "2024-pacific-lutheran-invitational": [("manual:plu2024_M.html", "pntfo_html", {"sex": "M", "dist": 8.0}),
                                           ("manual:plu2024_F.html", "pntfo_html", {"sex": "F", "dist": 6.0})],
    "2025-bc-cross-country-championships": [("manual:bcxc2025_senior.html", "startline_html", {"dist": None})],
    "2026-bc-athletics-cross-country-championships": [("manual:bcxc2026_senior.html", "startline_html", {"dist": None})],
    "2026-ronald-c-hoffmann-invitational": [("manual:hoffmann2026_tfrrs.html", "tfrrs_html", {})],
    "2024-arbutus-meadows-xc-rumble": [("manual:arbutus2024_senior.html", "startline_html", {"dist": None})],
    # Warrior 2026: the TFRRS save holds both races; it supersedes the two
    # athletic.net saves (both show the women's race; kept as cross-checks: same 125 rows, places and names, times
    # within 0.1 s from rounding).
    "2026-warrior-invitational": [("manual:warrior2026_tfrrs.html", "tfrrs_html", {})],
    "2026-ubc-farm-fest-western-canadian-xc-challenge": [
        ("795ece", "gap", {"header_rx": r"^Place Guntime Race# Name Team", "dist": 8.0,
                           "sex_rules": [(r"(?i)women|female", "F"), (r"(?i)\bmen\b|\bmale\b", "M")]})],
}
# why a meet with a downloaded file was not parsed
NOT_PARSED = {
    "2024-sea-hawks-xc-season-opener": "road-running style results (NLAA) with no team column: U SPORTS athletes can't be identified",
    "2024-stfx-invitational-8k": "image-only PDF, page printed upside down; OCR (after a 180-degree turn) gives misaligned columns and unreadable times; not parsed",
    "2024-ronald-c-hoffmann-invitational": "Leone Timing page is a JavaScript app ('Loading Data'); not scraped",
    "2025-33rd-ronald-c-hoffmann-invitational": "Leone Timing page is a JavaScript app ('Loading Data'); not scraped",
    "2024-chris-mccubbins-provincial-age-class-xc-manitoba-championshi": "Manitoba age-class provincials: the Senior 8k races hold 1 woman and 2 men (fewer than 3 rows); youth races skipped",
    "2026-rseq-championships": "only copies are AthleticLIVE (JavaScript app; plain GET returns an empty shell) and rseq-stats.ca (HTTP 403). MUST-HAVE MISSING",
    "2026-lakefront-marauder": "only copy is live.sportmadesimple.com (JavaScript app)",
    "2025-don-mills-open": "sportmadesimple.com answers HTTP 465 to scripted requests (treated as a block); no school-site copy found",
    "2026-don-mills": "sportmadesimple.com answers HTTP 465 to scripted requests (treated as a block); no school-site copy found",
    "2024-sask-age-class-provincial-xc": "age-class provincials: 2 U SPORTS rows (one U20 race, one open 10 km); no race with 3+ U SPORTS rows",
    "2025-sea-hawks-xc-season-opener": "road-running style results (NLAA) with no team column: U SPORTS athletes can't be identified",
}
INTRASQUAD = re.compile(r"intra-?squad|inter-?squad|time trial|purple.*white", re.I)



def load_manifest():
    man = defaultdict(list)
    for r in csv.DictReader(open(RAW / "manifest.csv")):
        if r["status"] == "ok":
            man[r["meet_id"]].append(r)
    return man


def find_file(man, meet_id, key):
    if key.startswith("manual:"):
        fn = key.split(":", 1)[1]
        return dict(path=f"manual/{fn}", url=f"saved from a browser "
                                             f"(data/raw/test_2024_2026/manual/{fn})",
                    kind="html" if fn.endswith(".html") else "pdf")
    if key.startswith("trackie:"):
        tid = key.split(":")[1]
        return dict(path=f"trackie_meets/{tid}.html", url=f"https://www.trackie.com/ (meet {tid}, inline)", kind="html")
    for r in man[meet_id]:
        if r["path"].split("/")[-1].startswith(key):
            return r
    raise KeyError(f"{meet_id}: no file {key}")


def run_family(fname, kind, path, kw):
    full = str(RAW / path)
    if kind == "pdfB":
        # record markers at the end of a row ('28:49 #', '+') break the pdfB row regexes: strip them first
        strip = lambda x: re.sub(r"(?m)\s+[#+*]{1,2}\s*$", "", x)
        t = strip((RAW / "text" / (path + ".txt")).read_text()).split("\n\f\n")
        l = strip((RAW / "text" / (path + ".layout.txt")).read_text()).split("\n\f\n")
        with contextlib.redirect_stdout(io.StringIO()):
            famname, kept, skipped = parse_file("x", path.split("/")[-1], t, l)
        return kept, [f"pdfB family {famname}"] + [f"pdfB skipped: {s}" for s in skipped]
    if kind == "hytek_layout":
        l = (RAW / "text" / (path + ".layout.txt")).read_text().replace("‐", "-").split("\n\f\n")
        rs = parse_hytek(l)
        for r in rs:
            r["sex"] = kw.get("sex") or r.get("sex")
            r["dist_km"] = r.get("dist_km") or kw.get("dist")
        return rs, ["Hy-Tek page printed from a browser; pdfB hytek parser on layout text"]
    if kind == "hytek_text":
        t = open(full, encoding="utf-8", errors="replace").read()
        pre = BeautifulSoup(t, "lxml").find("pre").get_text()
        return parse_hytek([pre]), ["Hy-Tek results inline on the Trackie page"]
    if kind == "athleticlive":
        return fam.fam_athleticlive_print(full, kw["sex"], kw["dist"]), ["AthleticLIVE page saved as PDF"]
    if kind == "sms":
        return fam.fam_sms_report(full), ["SportMadeSimple official meet report"]
    if kind == "startline":
        return fam.fam_startline(full, kw["sex"], kw["dist"]), ["Startline Timing PDF copy"]
    if kind == "racepro":
        return fam.fam_racepro_pdf(full), ["RacePro PDF"]
    if kind == "rseq24":
        return fam.fam_rseq24(full, kw["sex"], kw["dist"]), ["RSEQ university results (Laval copy)"]
    if kind == "rseq25":
        return fam.fam_rseq25(full, kw["sex"], kw["dist"]), ["RSEQ provincial results, Universite/senior section"]
    if kind == "wcc":
        return fam.fam_wcc(full, kw["dist"]), ["Calgary results (Heat Results sections)"]
    if kind == "sportchrono_ocr":
        rs = fam.fam_sportchrono_ocr(str(RAW / "derived" / kw["ocr"]), kw["sex"], kw["dist"])
        notes = ["Sportchrono page printed to PDF (fonts not extractable); macOS Vision OCR (shared/ocr/pdf_ocr)"]
        if kw.get("fill_html"):
            notes.append(fill_from_html(rs, RAW / "manual" / kw["fill_html"], kw["sex"], kw["dist"]))
        return rs, notes
    if kind == "iat_html":
        return fm.fam_iat_html(full, kw["sex"], kw["dist"]), ["'It's About Time' Timing page saved as HTML"]
    if kind == "hytek_2col":
        return h2.fam_hytek_two_col(full, placed=kw.get("placed", True)), ["Hy-Tek two-column results"]
    if kind == "hytek_pdf":
        import pdfplumber
        with pdfplumber.open(full) as pdf:
            pages = [pg.extract_text(layout=True) or "" for pg in pdf.pages]
        return parse_hytek(pages), ["Hy-Tek results PDF; pdfB hytek parser on pdfplumber layout text"]
    if kind == "startline_html":
        return fm.fam_startline_html(full, kw.get("dist")), ["Startline Timing event page saved as HTML"] + (
            [] if kw.get("dist") else ["distance not printed on the page"])
    if kind == "tfrrs_html":
        return fm.fam_tfrrs_html(full), ["TFRRS meet page saved as HTML"]
    if kind == "pntfo_html":
        return fm.fam_pntfo_html(full, kw["sex"], kw["dist"]), ["PNTFO live page saved as HTML"]
    if kind == "watchathletics_html":
        return fm.fam_watchathletics_html(full), ["Watch Athletics results page saved as HTML"]
    if kind == "racepro_html":
        return fm.fam_racepro_html(full), ["RacePro results page saved as HTML"]
    if kind == "athleticnet_html":
        return fm.fam_athleticnet_html(full, kw["sex"], kw["dist"]), ["athletic.net results page saved as HTML"]
    if kind == "webscorer_tables":
        return fam.fam_webscorer_tables(full), ["Webscorer export inline on the Trackie page"]
    if kind == "gp_sheet":
        return fam.fam_gp_sheet(full, kw.get("block_sex")), ["ACAC Grand Prix spreadsheet print-out"]
    if kind == "gp_raceroster":
        return fam.fam_gp_raceroster(full), ["ACAC Grand Prix results (wrapped names re-joined)"]
    if kind == "two_col_rows":
        return fam.fam_two_col_rows(full, kw["sex"], kw.get("dist")), ["two-column individual results"]
    if kind == "joepiane26":
        return fam.fam_joepiane26(full), ["2026 Joe Piane results PDF (Gold races only in this file)"]
    if kind == "sms_html":
        return fam.fam_sms_html(full), ["SportMadeSimple HTML results; unplaced rows without a time written as DNF"]
    if kind == "hytek_pre":
        return fam.fam_hytek_pre(full), ["Hy-Tek HTML results"]
    if kind == "aus24":
        return fam.fam_aus24(full), ["Athletics NorthEAST overall results"]
    if kind == "live":
        return fm.fam_live_print(full, kw["sex"], kw["dist"]), ["RunnerSpace live page saved as PDF"]
    if kind == "tfrrs":
        return fm.fam_tfrrs(full), ["TFRRS meet page saved as PDF"]
    if kind == "leone":
        return fm.fam_leone_2col(full, kw["sex"], kw["dist"]), ["Leone Timing page saved as PDF"]
    if kind == "pntfo":
        return fm.fam_pntfo(full, kw["sex"], kw["dist"]), ["PNTFO live page saved as PDF"]
    if kind == "webscorer_pdf":
        return fm.fam_webscorer_pdf(full, kw["sex"], kw["dist"]), ["Webscorer page saved as PDF"]
    if kind == "startline_event":
        return fm.fam_startline_event(full, kw["dist"]), ["Startline Timing event page saved as PDF"]
    if kind == "rseq_rentree":
        return fm.fam_rseq_rentree(full, kw["sex"], kw["dist"]), ["RSEQ Hy-Tek print saved as PDF"]
    if kind == "vertor26":
        return fm.fam_vert_or_2026(full, kw["sex"], kw["dist"]), ["Vert & Or results sheet saved as PDF"]
    if kind == "gap":
        kw2 = {k: v for k, v in kw.items() if k not in ("dist_note",)}
        return fam.fam_gap(full, **kw2), ["column-gap parser"]
    raise ValueError(kind)


def fill_from_html(rs, html, sex, dist) -> str:
    """The saved HTML copy of the same Sportchrono page: match each OCR row by place
    and fill a time the OCR could not read; where the OCR name is not the HTML runner's (two OCR lines run
    together), take name, team and bib from the HTML. Times the OCR did read must agree with the HTML copy."""
    import unicodedata

    def k(x):
        x = unicodedata.normalize("NFKD", str(x))
        return re.sub(r"[^a-z]", "", "".join(c for c in x if not unicodedata.combining(c)).lower())
    h = {x["place"]: x for x in fm.fam_sportchrono_html(str(html), sex, dist)[0]["rows"] if x["place"]}
    filled = named = 0
    for r in rs:
        for x in r["rows"]:
            y = h.get(x["place"])
            if y is None:
                continue
            if x["time_s"] is None and y["time_s"] is not None:
                x["time_s"] = y["time_s"]
                filled += 1
            elif x["time_s"] is not None and y["time_s"] is not None:
                assert abs(x["time_s"] - y["time_s"]) < 0.5, (x, y)
            if k(x["name"]) != k(y["name"]) and k(x.get("first", "") + x.get("last", "")) != k(y["first"] + y["last"]):
                x.update(name=y["name"], first=y["first"], last=y["last"], team=y["team"], bib=y["bib"] or x["bib"])
                named += 1
    return (f"{filled} unreadable OCR times filled and {named} run-together OCR names replaced from the saved HTML "
            f"copy of the same page ({html.name}); every OCR time that was read agrees with it")


def mojibake(s: str) -> str:
    """UTF-8 text that the source PDF printed as Latin-1 ('CÃ´te' -> 'Côte'); unchanged if it does not decode."""
    if not s or "Ã" not in s:
        return s
    try:
        return s.encode("cp1252").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        try:
            return s.encode("latin-1").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            return s


def sex_of(title):
    if re.search(r"\b(women|female|girls?|f[ée]minin|femmes?|wxc)\b", title, re.I):
        return "F"
    if re.search(r"\b(men|male|boys?|masculin|hommes?|mxc)\b", title, re.I):
        return "M"
    return None


def load_proposed():
    p = OUT / "team_aliases_proposed.csv"
    out = {}
    if p.exists():
        for r in csv.DictReader(open(p, encoding="utf-8")):
            meets = tuple(x for x in (r.get("meets") or "").split("|") if x)
            seasons = tuple(x for x in (r.get("seasons") or "").split("|") if x)
            out.setdefault(normalise_team(r["team_raw"]), []).append((r["team_code"], int(r["is_usports"]), meets, seasons))
    return out


def proposed_for(proposed, key, meet_id):
    for code, isu, meets, seasons in proposed.get(key, []):
        if (not meets or meet_id in meets) and (not seasons or meet_id[:4] in seasons):
            return code, isu
    return None


def clean_name(n):
    n = re.sub(r"^#\s*\d+\s+", "", n or "")
    n = re.sub(r"\s*\((R|r)\)\s*$", "", n)
    return re.sub(r"\s+", " ", n).strip()


def main():
    man = load_manifest()
    meets = {m["meet_id"]: m for m in csv.DictReader(open(OUT / "meets.csv", encoding="utf-8"))}
    proposed = load_proposed()
    RES.mkdir(parents=True, exist_ok=True)
    for f in RES.glob("*.csv"):
        f.unlink()
    races_out, gaps = [], Counter()
    gap_ctx = defaultdict(set)
    for meet_id, entries in SPEC.items():
        m = meets[meet_id]
        season = int(m["season"])
        region = "ATL" if ATL.search(m["location"]) or m["conference"] == "AUS" else ""
        slug = meet_id[5:]
        built = []
        for key, kind, kw in entries:
            fr = find_file(man, meet_id, key)
            raw, notes = run_family(meet_id, kind, fr["path"], kw)
            if kw.get("team_fill"):
                # another copy of the same results prints full team names where this one truncates them
                fill = {}
                for k2 in kw["team_fill"]:
                    f2 = find_file(man, meet_id, k2)
                    for ln in (RAW / "text" / (f2["path"] + ".txt")).read_text().splitlines():
                        mf = re.search(r"([A-Z][^,\d]+,\s*[^\d]+?)\s+([A-Z][A-Za-z .'-]+?)\s*\d{1,2}:\d{2}\.\d", ln)
                        if mf and not mf.group(2).startswith("University"):
                            fill.setdefault(fam.norm(mf.group(1)).lower().replace(" ", ""), mf.group(2).strip())
                nfill = 0
                for r in raw:
                    for x in r["rows"]:
                        if normalise_team(x.get("team")) in ("UNIVERSITY O", "UNIVERSITY", "UNIVERSITE D"):
                            k = fam.norm(clean_name(x.get("name"))).lower().replace(" ", "")
                            if k in fill:
                                x["team"] = fill[k]
                                nfill += 1
                notes = notes + [f"{nfill} truncated 'University o' teams filled by name from the host's second copy ({', '.join(kw['team_fill'])})"]
            if kw.get("extend"):
                for r in raw:
                    tgt = next(b for b in reversed(built) if b["sex"] == r["sex"] and b["_kw"].get("rid_suffix") == kw.get("rid_suffix"))
                    have = {x["place"] for x in tgt["rows"] if x["place"]}
                    assert not any(x["place"] in have for x in r["rows"] if x["place"]), "overlapping places in extension file"
                    tgt["rows"] += r["rows"]
                    tgt["_kw"] = dict(tgt["_kw"], capped=None)
                    tgt["_notes"] = [n for n in tgt["_notes"] if "1-100 only" not in n and "1-100 only" not in n.replace(" ", " ")] + [
                        f"finishers 101+ added from a second saved page ({key.split(':')[1]}); first page {tgt['_src']['path']}"]
                continue
            for r in raw:
                for x in r["rows"]:
                    if kw.get("team_fix") and x.get("team") in kw["team_fix"]:
                        x["team"] = kw["team_fix"][x["team"]]
                    oa = kw.get("open_as")
                    if oa and (x.get("team") or "").strip().upper() == "OPEN" and (x.get("name") or "").strip() in oa[1]:
                        x["team"] = oa[0]   # 'OPEN (Calgary)': named runners only; meet-scoped alias -> CALG (ACAC 2025)
                r.setdefault("notes", [])
                r["_src"] = fr
                r["_notes"] = notes + r["notes"]
                r["_kw"] = kw
                if not r.get("sex"):
                    r["sex"] = sex_of(r.get("title", "") + " " + (r.get("division") or ""))
                built.append(r)
        by_sex = defaultdict(list)
        for r in built:
            by_sex[r["sex"]].append(r)
        for r in built:
            title = (r.get("title") or "") + " " + (r.get("division") or "")
            src = r["_src"]
            notes = list(dict.fromkeys(r["_notes"]))
            # rows
            rows = []
            nraw = len(r["rows"])
            teams_seen = sorted({(x.get("team") or "").strip() for x in r["rows"] if (x.get("team") or "").strip()},
                                key=len, reverse=True)
            for x in r["rows"]:
                nm = (x.get("name") or "").strip()
                mb = re.match(r"^(\d{1,4})\s+(\D.*)$", nm)
                if mb:
                    x["bib"] = x.get("bib") or mb.group(1)               # bib merged into the name field
                    x["name"] = mb.group(2)
                    nm = x["name"]
                if not (x.get("team") or "").strip() and nm:
                    # name and team read as one field: split off a team string printed elsewhere in this race
                    for tm in teams_seen:
                        if len(tm) > 3 and nm.endswith(" " + tm) and len(nm[:-len(tm)].split()) >= 2:
                            x["name"], x["team"] = nm[:-len(tm)].strip(), tm
                            break
            # one runner listed twice: a DNS/DNF entry (a club entry) besides a finish under the same name (J01)
            fin_names = {fam.norm(clean_name(x.get("name"))).lower() for x in r["rows"] if (x.get("status") or "FIN") == "FIN"}
            n_before = len(r["rows"])
            r["rows"] = [x for x in r["rows"] if (x.get("status") or "FIN") == "FIN"
                         or fam.norm(clean_name(x.get("name"))).lower() not in fin_names]
            if len(r["rows"]) < n_before:
                notes.append(f"{n_before - len(r['rows'])} DNS/DNF entry rows dropped: the same name also finished "
                             "(one runner entered twice)")
            nraw = len(r["rows"])
            n_moj = 0
            for x in r["rows"]:
                nm0, tm0 = x.get("name") or "", x.get("team") or ""
                x["name"], x["team"] = mojibake(nm0), mojibake(tm0)
                n_moj += (x["name"], x["team"]) != (nm0, tm0)
            if n_moj:
                notes.append(f"{n_moj} names/teams printed with broken accents in the source (UTF-8 read as Latin-1) repaired")
            for x in r["rows"]:
                name = clean_name(x.get("name"))
                if x.get("time_s") is None and (x.get("status") or "FIN") == "FIN" and (x.get("place") or 0) > nraw + 5:
                    continue               # page title read as a row ('2025 AUS Cross Country Championships ...')
                if not name or re.search(r"\d{4}|Championship|Ghost Number|^Team\b", name):
                    if x.get("time_s") is None:
                        continue           # header / junk line read as a row
                if re.search(r"Ghost Number", name):
                    notes.append("dropped a 'Ghost Number' filler row")
                    continue
                yr_tag = ""
                mtag = re.match(r"^(.+?,\s*\S.*?)\s+(R|RS|GR|E[1-6]|FR|SO|JR|SR)$", name)
                if mtag and not x.get("yr"):
                    # Hy-Tek 'Last, First YR Team': the class tag stays on the name in the pdfB split
                    name, yr_tag = mtag.group(1), mtag.group(2)
                first, last = fam.split_name(name)
                if last and last == last.upper() and re.search(r"[A-Z]{2}", last):
                    last = last.title()
                if first and first == first.upper() and re.search(r"[A-Z]{2}", first):
                    first = first.title()
                bib = x.get("bib") or ""
                mb = re.match(r"^#\s*(\d+)", x.get("name") or "")
                if mb and not bib:
                    bib = mb.group(1)
                team_raw = re.sub(r"\s+", " ", (x.get("team") or "").replace("‐", "-")).strip()
                team_raw = re.sub(r"[^\x00-\x7FÀ-ÿ'’]+", " ", team_raw).strip()       # OCR noise ('Montreal šŚ Carabins')
                team_raw = re.sub(r"\s+", " ", team_raw)
                mx = re.match(r"^(.*?)\s+x((?:\d{1,2}:)?\d{1,2}:\d{2}\.\d+)$", team_raw)
                if mx:
                    # Hy-Tek exhibition time glued to a truncated team ('University o x31:04.86'): split it back out
                    team_raw = mx.group(1)
                    if x.get("time_s") is None:
                        x["time_s"] = fam.ptime(mx.group(2))
                    notes.append("exhibition ('x') times glued to the team field were split back out")
                key = normalise_team(team_raw)
                pr = proposed_for(proposed, key, meet_id)
                if pr:
                    code, isu = pr
                    how = "proposed"
                else:
                    code, isu, how = resolve_team(team_raw, slug, m["meet_type"], region)
                isu = 1 if isu == 1 else 0
                if r.get("_kw", {}).get("force_nonus"):
                    isu = 0
                if isu == 0:
                    code = ""
                if how in ("none", "ambiguous", "unsafe") and team_raw:
                    gaps[(team_raw, how)] += 1
                    gap_ctx[(team_raw, how)].add(meet_id)
                t = x.get("time_s")
                st = x.get("status") or "FIN"
                if key == "HC":
                    st = "HC"        # RSEQ hors concours (team printed 'HC'): not in the championship
                if t is not None and (t < 600 or t > 4000):
                    notes.append(f"time {t} s blanked (outside 600-4000 s)")
                    t = None
                rows.append(dict(place=x.get("place"), name_raw=x.get("name") or "", first=first, last=last,
                                 team_raw=team_raw, team_code=code, time_s=t, status=st, bib=bib,
                                 year_of_eligibility=x.get("yr") or yr_tag, is_usports=isu))
            # status per race
            n_us = sum(rw["is_usports"] for rw in rows)
            status = "ok"
            kw = r.get("_kw", {})
            if kw.get("force_nonus"):
                notes.append(kw["force_nonus"])
            if r["sex"] and kw.get("force_nonus"):
                n_us = -1          # keep the race (contract: collegial races stay in the data, unrated)
            if r["sex"] is None:
                status, notes = "skipped", notes + ["sex undetermined"]
            elif YOUTH.search(title) and not re.search(r"universit|varsity|open|senior", title, re.I):
                status, notes = "skipped", notes + ["youth / age-class / masters / relay / mixed race"]
            elif n_us == 0:
                status, notes = "skipped", notes + ["no U SPORTS athletes in race"]
            elif len(rows) < 3:
                status, notes = "skipped", notes + ["fewer than 3 rows"]
            places = sorted(rw["place"] for rw in rows if rw["place"] is not None)
            n_fin = sum(1 for rw in rows if rw["status"] == "FIN")
            if places:
                cnt = Counter(places)
                dup = [p for p, c in cnt.items() if c > 1]
                tie_gaps = {p + k for p in dup for k in range(1, cnt[p])}
                missing = sorted(set(range(1, places[-1] + 1)) - set(places) - tie_gaps)
                tied = [p for p in dup if all(p + k not in cnt for k in range(1, cnt[p]))]
                if tied:
                    notes.append(f"tied places in source (standard ranking) {tied[:8]}")
                bad_dup = [p for p in dup if p not in tied]
                if bad_dup:
                    notes.append(f"duplicate places {bad_dup[:8]}")
                    if status == "ok":
                        status = "partial"
                if missing:
                    notes.append(f"places missing vs last place {places[-1]}: {missing[:12]}" + ("..." if len(missing) > 12 else ""))
                    if status == "ok" and len(missing) > max(1, 0.02 * places[-1]):
                        status = "partial"
                notes.append(f"last place in source {places[-1]}; rows {len(rows)}")
            cap = r.get("_kw", {}).get("capped")
            if cap and len(rows) >= cap:
                notes.append(f"source page lists finishers 1-{cap} only; the field may be larger (later finishers missing)")
                if status == "ok":
                    status = "partial"
            n_tot = r.get("n_total")
            if n_tot and len(rows) < n_tot and status == "ok":
                status = "partial"           # saved page holds only the first records of the race (RacePro, 30 per page)
            exp = r.get("_kw", {}).get("expected_n")
            if exp and len(rows) < exp:
                notes.append(f"source header says {exp} participants, {len(rows)} rows read")
                if status == "ok":
                    status = "partial"
            ts = [rw["time_s"] for rw in sorted(rows, key=lambda z: z["place"] or 9999) if rw["time_s"] is not None and rw["place"]]
            inv = sum(1 for a, b in zip(ts, ts[1:]) if b + 0.5 < a)
            if inv:
                notes.append(f"{inv} time inversions vs place order")
            dist = r.get("dist_km") or None
            if dist is None:
                md = re.search(r"(\d+(?:\.\d+)?)\s*(?:k|km|K)\b", title)
                dist = float(md.group(1)) if md else None
            if dist is None:
                notes.append("distance not found in file")
            if INTRASQUAD.search(m["meet_name"]):
                notes.append("intrasquad")
            # race id
            same = [z for z in by_sex[r["sex"]] if not (YOUTH.search((z.get("title") or "") + " " + (z.get("division") or "")) and not re.search(r"universit|varsity|open|senior", (z.get("title") or "") + " " + (z.get("division") or ""), re.I))]
            rid = f"{season}-{slug}-{r['sex'] or 'X'}"
            if r.get("_kw", {}).get("rid_suffix"):
                rid += "-" + r["_kw"]["rid_suffix"]
            elif len([z for z in same if not z.get("_kw", {}).get("rid_suffix")]) > 1 or status == "skipped":
                suffix = fam.norm(r.get("division") or r.get("title") or "")
                suffix = re.sub(r"[^a-z0-9]+", "-", suffix.lower()).strip("-")[:30] or "race"
                if status == "skipped" or same.index(r) > 0 if r in same else True:
                    rid += "-" + suffix
            while any(o["race_id"] == rid for o in races_out):
                rid += "-b"
            for rw in rows:
                rw["race_id"] = rid
            if status != "skipped":
                with open(RES / f"{rid}.csv", "w", newline="", encoding="utf-8") as fh:
                    w = csv.DictWriter(fh, fieldnames=RES_COLS)
                    w.writeheader()
                    for rw in sorted(rows, key=lambda z: (z["place"] is None, z["place"] or 0)):
                        rw = dict(rw)
                        rw["place"] = "" if rw["place"] is None else rw["place"]
                        rw["time_s"] = "" if rw["time_s"] is None else rw["time_s"]
                        w.writerow(rw)
            notes.append(f"is_usports {max(n_us, 0)}/{len(rows)}")
            races_out.append(dict(race_id=rid, meet_id=meet_id, season=season, date=m["date"], sex=r["sex"] or "",
                                  distance_km=dist or "", race_type=m["meet_type"], source_url=src.get("url", ""),
                                  source_format=src.get("kind", "pdf"), n_rows=len(rows), n_finishers=n_fin,
                                  parse_status=status, parse_notes="; ".join(dict.fromkeys(notes))))
    # meets with no parsable results -> failed rows
    for mid, m in meets.items():
        if mid in SPEC:
            continue
        man_rows = [r for r in csv.DictReader(open(RAW / "manifest.csv")) if r["meet_id"] == mid]
        why = "; ".join(sorted({f"{r['status']}: {r['url'][:90]}" for r in man_rows})) or "no result URL found"
        if mid in NOT_PARSED:
            why = NOT_PARSED[mid] + " [" + why + "]"
        races_out.append(dict(race_id=f"{m['season']}-{mid[5:]}", meet_id=mid, season=m["season"], date=m["date"], sex="",
                              distance_km="", race_type=m["meet_type"], source_url="", source_format="", n_rows=0,
                              n_finishers=0, parse_status="failed", parse_notes="not parsed: " + why))
    with open(OUT / "races.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=RACE_COLS)
        w.writeheader()
        w.writerows(races_out)
    with open(OUT / "team_gaps.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["team_raw", "how", "rows", "meets"])
        for (t, how), c in gaps.most_common():
            w.writerow([t, how, c, "|".join(sorted(gap_ctx[(t, how)]))])
    print(Counter(r["parse_status"] for r in races_out))
