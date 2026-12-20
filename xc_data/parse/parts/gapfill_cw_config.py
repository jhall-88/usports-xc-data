"""Per-meet parse configuration for the gap-fill.

Keys (as in the test_2021_2023 part CFG): engine (name, or {file-regex: name}), keep (regex on race title),
files (regex on file name), dist {sex: km}, dist_note, note / notes, skip (reason).
Extra keys: section / hdr / stop / dot_times / columns / order / team_hint (eng_lines), sex_by_title {regex: sex},
sex_by_km (eng_jordanfish), infer_team (names-only results: team from same-season name match, see parts/gapfill_cw.py).
Engines: lines, text, col, pdfB, meetpro2, paren, sportstats_q, jordanfish (formats/timing_pages.py) or the auto route of route.py.
"""
SENIOR_JUNIOR = r"(?i)(senior|\bsr\b|junior|u20|open|universit|varsity)"
AGE_CLASS_NOTE = ("age-class provincial championship: only the senior/open and junior (U20) races are kept, "
                  "since university runners enter those")

CFG = {
    # ------------------------------------------------------------------ 2010
    "2010-bc-cross-country-championships": dict(engine="lines", hdr=r"^Race \d+", keep=r"(?i)junior|\bsr\b|senior",
        notes=[AGE_CLASS_NOTE, "UVic runners are entered as 'UNIVERSITY OF VICTORIA TR' (UVic Track Club string): "
               "left non-U SPORTS under the UVic Track Club rule; not applied"]),
    "2010-chris-mccubbins-age-group-xc-championship": dict(engine="col", keep=r"(?i)senior|junior", notes=[AGE_CLASS_NOTE]),
    "2010-cougar-trot": dict(engine="lines", hdr=r"(?i)^\s*(Girls|Boys|Women|Men|Mixed)\b.*Run", keep=r"(?i)\bopen\b"),
    "2010-inland-northwest-classic": dict(engine="lines", hdr=r"(?i)^\s*Event\s+\d+"),
    "2010-minot-state-invitational": dict(engine="lines", hdr=r"(?i)^\s*Event\s+\d+"),
    "2010-roy-griak-invitational": dict(engine="griak", sex_by_file={"713181": "F", "713147": "M"}),
    "2010-stewart-cup-alberta-provincial": dict(engine="col", bib_in_name=True, keep=r"(?i)\bopen\b|junior",
        notes=["Alberta XC Championships (Stewart Cup), Canmore Park; Hy-Tek file posted on the Regina site"]),
    "2010-uofs-open": dict(engine="col"),
    "2010-wwu-viking-invitational": dict(engine="lines"),
    # ------------------------------------------------------------------ 2011
    "2011-38th-annual-western-washington-university-invitational-uvic": dict(engine="lines"),
    "2011-british-columbia-xc-champs": dict(skip="only the team-awards page survives (TeamAwards2011.html), no individual results"),
    "2011-chris-mccubbins-age-group-xc-championship": dict(engine="col", keep=r"(?i)senior|junior", notes=[AGE_CLASS_NOTE]),
    "2011-roy-griak-invitational": dict(engine="col"),
    "2011-saskatchewan-age-class-championships": dict(engine={r"\.pdf$": "lines"}, files=r"\.pdf$", order="last_first",
        keep=SENIOR_JUNIOR, notes=[AGE_CLASS_NOTE]),
    "2011-university-of-british-columbia-open": dict(skip="original files are old BIFF .xls (UBCXCM.xls / UBCXCW.xls); "
        "the repo venv has no xlrd, so they are not read here (pre-2014, low priority)"),
    # ------------------------------------------------------------------ 2012
    "2012-sundodger-invitational": dict(engine="text"),
    "2012-st-martins-invite": dict(engine="text", files=r"092212aaa"),
    "2012-roy-griak-inv": dict(engine="griak2", dist={"M": 8.0, "F": 6.0}, dist_note="Griak Maroon/Gold: men 8 km, women 6 km (titles of the 2010-11 files)"),
    "2012-uofs-open": dict(engine="lines", dot_times=True, columns=2, dist={"M": 7.5, "F": 4.5},
        dist_note="distance from the 2010 and 2012 U of S Open university events (Men 7500 m / Women 4500 m in the 2010 file; "
                  "the 2012 printout's event title says 'Men 7500 Meter CC University')"),
    "2012-western-washington-classic": dict(engine="lines", files=r"100612aaa", dist={"M": 10.0, "F": 6.0},
        dist_note="distance per the 2011 and 2010 editions of the same meet (men 10 km, women 6 km; the 2012 page prints none)"),
    "2012-inland-empire-classic": dict(engine="col"),
    "2012-chris-mccubbins-age-group-xc-championship": dict(engine="col", keep=r"(?i)senior|junior", notes=[AGE_CLASS_NOTE]),
    "2012-sask-provincial-xc-championship": dict(engine="col", keep=r"(?i)junior|open|senior", notes=[AGE_CLASS_NOTE]),
    # ------------------------------------------------------------------ 2013-2015
    "2013-roy-griak-invitational": dict(engine="griak2", dist={"M": 8.0, "F": 6.0}, dist_note="Griak Maroon: men 8 km, women 6 km (titles of the 2010-11 files)"),
    "2014-cougar-trot": dict(engine="lines", order="first_last", hdr=r"(?i)^#?\d*\s*(Girls|Boys|Women|Men)\b", keep=r"(?i)\bopen\b"),
    "2014-roy-griak-invitational": dict(engine="griak2", dist={"M": 8.0, "F": 6.0}, dist_note="Griak Maroon: men 8 km, women 6 km (titles of the 2010-11 files)"),
    "2014-saskatchewan-cross-country-provincials": dict(engine="grid_ocr", keep=r"(?i)^junior", notes=[AGE_CLASS_NOTE,
        "PARTIAL: image-only PDF; the junior tables OCR cleanly but the open tables (page 5, rotated columns) do not, "
        "so only the junior races are kept, and OCR drops some rows (see PARSE_LOG.md)"]),
    "2015-jordan-fish-xc-open": dict(engine="jordanfish", sex_by_km={"5": "F", "8": "M"},
        sex_note="sex from distance: the printout headings give only '5 km results' / '8 km results' (Running Room Grand Prix "
                 "format: women 5 km, men 8 km; names checked)"),
    "2015-chris-mccubbins-manitoba-cross-country-champs": dict(engine="lines", order="first_last", keep=r"(?i)senior|junior",
        notes=[AGE_CLASS_NOTE]),
    "2015-saskatchewan-age-class-championships": dict(engine="paren", keep=r"(?i)^(open|junior)\s+(men|women)",
        notes=[AGE_CLASS_NOTE, "Trackie inline page: 'Name (Club) - time' lists in finish order"]),
    # ------------------------------------------------------------------ 2016-2019
    "2016-charles-bowles-invitational": dict(engine="meetpro2"),
    "2016-northwest-inland-cross-country-classic": dict(skip="godinos copy is the same Non-NCAA races already parsed from "
        "Trackie (2016-northwest-inland-cross-country-classic-M/F: same 84/63 rows)"),
    "2016-university-of-saskatchewan-open": dict(skip="already parsed from Trackie (2016-university-of-saskatchewan-open-M/F, "
        "full school names); the Huskies Hy-Tek copy is a cross-check only"),
    "2017-charles-bowles-willamette-invite": dict(engine="meetpro2"),
    "2017-northwest-inland-classic": dict(skip="godinos Non-D1 files are the same races already parsed (2017-northwest-inland-classic-M/F: "
        "same 139/129 rows)"),
    "2017-u-of-s-sled-dog-open-cross-country": dict(engine="lines", dot_times=True, files=r"2017uofscc-univ",
        dist={"M": 8.0, "F": 8.0}, dist_note="distance from the event titles ('Women 8k Run CC', 'Men 8k Run CC')",
        notes=["full-name copy (Huskies Hy-Tek file) of the university races: replaces the Trackie copy, which truncates "
               "school names to 'University o' (existing race ids 2017-u-of-s-sled-dog-open-cross-country-M/F)"]),
    "2018-northwest-inland-classic": dict(skip="same races as the existing Trackie copy (2018-northwest-inland-classic-M/F)"),
    "2018-stanford-invitational": dict(engine="text", files=r"F01[34]\.htm$"),
    "2018-ubco-invitational": dict(mmss00=True, notes=["Wayback copy of the UBCO (goheat Presto) release tables"]),
    "2019-emerald-city-open": dict(engine="col"),
    "2019-roy-griak-invitational": dict(engine="col"),
    "2019-sask-provincial-age-class-xc": dict(skip="age-class results with club printed before the name on wrapped lines; "
        "only ~4 university runners (junior/open); not parsed"),
    # ------------------------------------------------------------------ 2021-2023
    "2021-sask-provincial-age-class-xc": dict(skip="age-class results; only a couple of U of R Track Club runners; not parsed"),
    "2022-sask-provincial-age-class-xc": dict(skip="age-class results; ~3 university runners in U20/open; not parsed"),
    "2021-bc-cross-country-championships": dict(files=r"\.html$", keep=r"8 km",
        notes=["racedaytiming copy: women's R4 8 km (the existing part has the men's race); team scoring PDF not used"]),
    "2022-pacific-lutheran-invitational": dict(engine="col", keep=r"Meter Run\s*$",
        notes=["combined results only (the file repeats the field as Varsity / Junior Varsity lists)"]),
    "2022-wwu-bill-roe-classic": dict(engine="col"),
    "2022-roy-griak-invitational": dict(engine="col"),
    "2022-stewart-cup": dict(engine="lines", files=r"Stewart-Womens", keep=r"1-99", dist={"M": 8.0, "F": 8.0},
        dist_note="Open races Events 15/16, 8k per the event list (Event 15 Women 1-99 8k Run CC Open)",
        notes=["Open 8k races only: the Varsity races are already in the data from Trackie (2022-stewart-cup-M/F)"]),
    "2022-emu-fall-classic": dict(engine="col", files=r"CORRECT_", dist={"M": 5.0},
        dist_note="5,000 m per the file header ('Men's 5,000')",
        notes=["women's file is a team-grouped 'Final Team Results' sheet (not parsed)"]),
    "2022-bc-cross-country-championships": dict(engine="meetpro", files=r"U20", keep=r"U20",
        notes=["U20 races only; the Senior/Masters 8 km PDF is image-only (see PARSE_LOG.md)"]),
    "2023-pacific-lutheran-invitational": dict(engine="col"),
    "2023-vancouver-spirit-run": dict(keep=r"(?i)open|U20", dist={"M": 8.0, "F": 8.0},
        dist_note="8 km (Startline/racedaytiming event 'Open' of the 8 km Spirit Run, as in 2022)",
        notes=["open road/trail race used as an opener; place = order within sex in the source table"]),
    "2023-manitoba-championships": dict(engine="col", keep=r"(?i)senior|U20", notes=[AGE_CLASS_NOTE]),
    "2018-invitation-rouge-et-or": dict(engine="sportstats_q",
        files=r"SportstatsQuebec", notes=["Sportstats copy on Trackie; Laval team-score PDF kept as a cross-check only"]),
}

# names-only racedaytiming pages: team from a same-season name match (see gapfill_cw.infer_teams)
for _m in ["2015-vancouver-spirit-run", "2016-vancouver-spirit-run", "2017-vancouver-spirit-run", "2018-vancouver-spirit-run",
           "2019-vancouver-spirit-run", "2021-vancouver-spirit-run", "2016-bc-cross-country-championships",
           "2017-bc-cross-country-championships", "2017-university-of-victoria-vikes-cross-country-invitational",
           "2018-vikes-xc-invitational", "2021-uvic-vikes-xc-open", "2021-bc-cross-country-championships"]:
    CFG.setdefault(_m, {})["infer_team"] = True

for _m in ["2015-vancouver-spirit-run", "2016-vancouver-spirit-run", "2017-vancouver-spirit-run", "2018-vancouver-spirit-run",
           "2019-vancouver-spirit-run", "2021-vancouver-spirit-run", "2016-bc-cross-country-championships",
           "2017-bc-cross-country-championships", "2017-university-of-victoria-vikes-cross-country-invitational",
           "2018-vikes-xc-invitational", "2021-uvic-vikes-xc-open", "2021-bc-cross-country-championships"]:
    CFG[_m]["engine"] = "rdt"
CFG["2016-bc-cross-country-championships"]["notes"] = ["senior races (Race 4 women, Race 5 men); distance not printed"]
CFG["2017-bc-cross-country-championships"]["notes"] = ["senior races (Race 4 women, Race 5 men); distance not printed"]
CFG["2023-vancouver-spirit-run"]["label_by_title"] = {r"^Open": "open", r"U20": "u20"}
CFG["2011-cross-country-des-plaines-dabraham"] = dict(engine="plaines2011w", page=2,
    notes=["women's university race only; the men's 8 km (page 1) is already in the data"])
CFG["2013-roy-griak-invitational"].update(dist_force=True, max_place=500)
CFG["2022-stewart-cup"] = dict(skip="Regina's copy adds only the Open 8k races (Events 15/16): club and alumni runners "
    "(U of C Athletics Club, Cochrane Endurance; birth years 1973-2004), no varsity entries; the Varsity races are already "
    "in the data from Trackie (2022-stewart-cup-M/F), so nothing new for U SPORTS")
CFG["2011-saskatchewan-age-class-championships"] = dict(skip="age-class sheet (Last / First / team / time, no place column, "
    "page per category); pre-2014 and only a few university runners: not parsed")
CFG["2022-bc-cross-country-championships"] = dict(engine={r"U20": "meetpro", r"Senior": "ocr_meetpro"},
    files=r"U20|Senior", label_by_title={r"U20": "u20", r"\d km$": "senior"},
    notes=["Ocean Athletics copies: U20 races (text PDF) and the Senior/Masters 8 km races (image-only PDF, OCR)"])
CFG["2022-bc-cross-country-championships"]["keep"] = r"(?i)U20|\d km\b"
