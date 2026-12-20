"""Part `test_2021_2023`: every downloaded result file of the 2021-23 block, to the results contract.

Writes (all under data/test_seasons/2021_2023/):
  results_parts/<race_id>.csv   race_id, place, name_raw, first, last, team_raw, team_code, time_s, status, bib,
                                year_of_eligibility, is_usports
  races.csv                     same columns as data/meets/races_parts/pdfB.csv
  team_gaps.csv                 team strings that did not resolve (for team_aliases_proposed.csv)
Idempotent: results_parts/ is rebuilt every run. Reads only the raw cache (data/raw/test_2021_2023/).
The format routing and the race finisher are in xc_data/parse/route.py; the per-meet choices are here.
"""
from __future__ import annotations

import csv, json, re, shutil
from collections import Counter, defaultdict
from pathlib import Path

from xc_data.parse.route import RAW, OUT, RES, RACE_COLS, load_proposed, races_for_file, keep_race, division_label, finalize

PART = "test_2021_2023"

# ----------------------------------------------------------------------------- per-meet configuration
# engine: which parser to use for the meet's files (default: auto).
# keep: regex on race title of races to keep (default: drop youth/masters/collegial titles, keep the rest).
# files: regex on local file name of files to use (default: all files of the meet).
# dist: {sex: km} when the file does not print the distance (source of the number given in note).
# note: text added to every race's parse_notes.
CFG = {
    "2021-western-intrasquad-purple-and-white": dict(engine="pdfB", note="intrasquad"),
    "2022-western-intrasquad-purple-and-white": dict(engine="pdfB", note="intrasquad"),
    "2023-intrasquad-purple-and-white-47th-editon": dict(engine="pdfB", note="intrasquad"),
    "2021-bisons-time-trial": dict(engine="pdfB", note="intrasquad (Bisons time trial)"),
    "2022-bisons-time-trial": dict(note="intrasquad (Bisons time trial)"),
    "2023-bison-time-trial": dict(note="intrasquad (Bisons time trial)"),
    "2021-mcgill-xc-invite": dict(engine="pdfB"),
    "2022-mcgill-open-xc": dict(engine="pdfB"),
    "2023-mcgill-xc-invitiational": dict(engine="pdfB"),
    "2021-western-international-invitational": dict(engine="pdfB"),
    "2022-vigars-salter-western-invitational": dict(engine="pdfB"),
    "2021-oua-conference-championship": dict(engine="pdfB"),
    "2022-oua-cross-country-champs": dict(engine="pdfB"),
    "2021-quebec-cross-country-champs-including-rseq": dict(files=r"211030-[mf]\.pdf$", dist={"M": 8.0, "F": 8.0},
        note="distance 8 km per RSEQ university championship format (file prints no distance; winning times ~24-29 min)"),
    "2022-rseq": dict(engine="pdfB", files=r"individuels-universitaire[mf]\.pdf$"),
    "2023-rseq-cross-country-champs": dict(engine="pdfB", files=r"231028-[mf]\.pdf$"),
    "2021-usports-x-country-championships": dict(files=r"u-sports-cross-country-2021-results-[mf]\.pdf$",
        note="first/last columns are swapped for a few rows in the source (kept as printed)"),
    "2022-canada-west-xc-champs": dict(files=r"2022canadawestxc\.html$"),
    "2021-capital-xc-challenge": dict(keep=r"University|Open"),
    "2022-capital-xc": dict(keep=r"University|Open"),
    "2023-capital-xc-university-open-division": dict(keep=r"University|Open"),
    "2021-bison-open-cross-country": dict(keep=r"Open|University|Varsity|\b(20-34|18-19)\b.*(6000|8000)|8000 m|6000 m",
        note="age-class divisions share starts; the printout repeats one header for several divisions, so some divisions "
             "run together (places restart inside a race)"),
    "2021-chris-mccubbins-age-class-provincials": dict(keep=r"^(?!.*Master).*(Senior|U20)"),
    "2022-chris-mccubbins-age-class-provincials": dict(keep=r"^(?!.*Master).*(Senior|U20)"),
    "2023-sea-hawks-xc-season-opener": dict(keep=r"5 km", dist={"M": 5.0, "F": 5.0}),
    "2022-invitation-vert-or": dict(engine="pdfB"),
    "2022-stewart-cup": dict(keep=r"Varsity"),
    "2022-uofs-sled-dog-open": dict(dist={"M": 8.097}, note="one distance header (8097 m) at the top of the file covers both races"),
    "2021-canada-west-championships": dict(dist={"M": 8.0, "F": 8.0}, note="distance not printed: women 8 km per UBC "
        "recap (gothunderbirds.ca 2021-10-30); men 8 km per the U SPORTS men's 10->8 km change from 2020 (winning time consistent)"),
    "2023-canada-west-cross-country-championships": dict(dist={"M": 8.0, "F": 8.0}, note="distance not printed: women 8 km "
        "per UBC recap (gothunderbirds.ca 2023-10-28); men 8 km per the U SPORTS men's 10->8 km change from 2020 (winning time consistent)"),
    "2021-twu-spartan-cross-country-open": dict(engine="twu2021"),
    "2021-uofs-sled-dog-open": dict(engine="webscorer"),
    "2023-marauder-bayfront-open": dict(keep=r"\((University|Open)\)"),
    "2023-bc-cross-country-championships": dict(files=r"Final_2023_BC_Club", keep=r"^Senior"),
    "2021-bc-cross-country-championships": dict(keep=r"8 km"),
    "2021-invitation-vert-et-or": dict(keep=r"universitaire"),
    "2023-vigars-salter-western-invitational": dict(engine="meetpro"),
    "2023-stfx-invitational-8k-old": dict(skip="scanned Hy-Tek printout: OCR merges rows and columns (names, teams and times "
                                      "come out as separate blocks), so places cannot be matched to runners; not parsed"),
    "2023-emu-fall-classic": dict(skip="phone photo of the printout; retried 29 Nov with line strips and with column-by-column OCR "
                                  "from header positions: OCR still drops or misreads finish times on 2 of 4 pages (e.g. 9 names vs 6 times on "
                                  "the men's page 2; non-monotonic times on the women's page 2), so runners cannot be paired with times "
                                  "reliably; not parsed (US meet, Windsor only)"),
    "2021-don-mills-xc": dict(dist={"M": 8.0, "F": 8.0}, note="distance 8 km from the race titles ('Men's 8000m'); saved by hand"),
    "2022-don-mills-open": dict(dist={"M": 6.0, "F": 6.0}, note="distance 6 km from the race titles ('6 km Men'); saved by hand"),
    "2021-mcmaster-bayfront": dict(keep=r"University|Open", note="saved by hand; coed open races have no sex and are dropped"),
    "2022-marauder-bayfront-xc-open": dict(keep=r"University|Open", note="saved by hand"),
    "2022-vancouver-spirit-run": dict(note="open road/trail race, all ages; place = gender place; distance 8 km (Startline record, 8.000 km)"),
    "2021-stewart-cup-xc": dict(sex_by_dist={8.0: "M", 6.0: "F"}, sex_note="source table headed only by distance; "
        "8 km table is the men's race, 6 km the women's (names/teams in each table)"),
    "2023-stewart-cup-xc-canwest-race": dict(sex_by_dist={8.0: "M", 6.0: "F"}, sex_note="source table headed only by distance; "
        "8 km table is the men's race, 6 km the women's (names/teams in each table)"),
}

# ----------------------------------------------------------------------------- files saved by hand in a browser
# meet_id -> [(file under data/raw/test_2021_2023/manual/<meet_id>/, family in xc_data/parse/formats/saved_pages.py or word_layout.py, kwargs)]
MANUAL = {
    "2021-don-mills-xc": [("donmills2021.pdf", "sms", {})],
    "2022-don-mills-open": [("donmills2022.pdf", "sms", {})],
    "2023-don-mills-open": [("donmills2023.pdf", "sms", {})],
    "2021-mcmaster-bayfront": [("bayfront2021.pdf", "sms", {})],
    "2022-marauder-bayfront-xc-open": [("bayfront2022.pdf", "sms", {})],
    "2023-dakota-classic": [("dakota2023_men.pdf", "webscorer_pdf", {"sex": "M", "dist": 8.0}),
                            ("dakota2023_women.pdf", "webscorer_pdf", {"sex": "F", "dist": 8.0})],
    "2023-wwu-bill-roe-classic": [("billroe2023_tfrrs.pdf", "tfrrs", {})],
    # spirit2022_open_female.pdf (the same event filtered to women) is a duplicate of the women's rows in spirit2022_open.pdf: not parsed
    "2022-vancouver-spirit-run": [("spirit2022_open.pdf", "startline_event", {"dist": 8.0})],
}


def main():
    load_proposed()
    shutil.rmtree(RES, ignore_errors=True)
    RES.mkdir(parents=True)
    meets = {m["meet_id"]: m for m in csv.DictReader(open(OUT / "meets.csv", encoding="utf-8"))}
    files = list(csv.DictReader(open(RAW / "files.csv")))
    race_rows, gaps, log = [], Counter(), defaultdict(list)
    by_meet = defaultdict(list)
    for f in files:
        by_meet[f["meet_id"]].append(f)
    for mid, lst in MANUAL.items():
        by_meet[mid] = [f for f in by_meet.get(mid, []) if f.get("local_path")]    # drop the 'no file' placeholder rows
        for fn, key, kw in lst:
            rel = f"data/raw/test_2021_2023/manual/{mid}/{fn}"
            by_meet[mid].append(dict(meet_id=mid, season=mid[:4], url=f"saved from a browser ({rel})",
                                     local_path=rel, format="pdf", status="manual", fam=(key, kw)))
    for mid, fs in by_meet.items():
        meet = meets[mid]
        cfg = CFG.get(mid, {})
        if re.search(r"relays", mid):
            log[mid].append("relay meet: not parsed (team relay legs)")
            continue
        if cfg.get("skip"):
            log[mid].append("not parsed: " + cfg["skip"])
            continue
        kept = []
        for f in fs:
            if not f["local_path"]:
                log[mid].append(f"no file ({f['status']}): {f['url']}")
                continue
            if cfg.get("files") and not re.search(cfg["files"], f["local_path"]):
                log[mid].append(f"file not used (duplicate/alternate copy): {Path(f['local_path']).name}")
                continue
            try:
                eng, races = races_for_file(f, meet, cfg)
            except Exception as e:      # keep going; log
                import traceback
                traceback.print_exc()
                log[mid].append(f"parser exception on {Path(f['local_path']).name}: {e!r}")
                continue
            if not races:
                log[mid].append(f"{eng}: no races found in {Path(f['local_path']).name}")
            for r in races:
                r.setdefault("family", eng)
                if cfg.get("sex_by_dist") and not r.get("sex") and r.get("dist_km") in cfg["sex_by_dist"]:
                    r["sex"] = cfg["sex_by_dist"][r["dist_km"]]
                    r.setdefault("notes", []).append(f"sex from distance ({cfg.get('sex_note', 'meet config')})")
                if cfg.get("dist") and r.get("sex") in cfg["dist"] and not r.get("dist_km"):
                    r["dist_km"] = cfg["dist"][r["sex"]]
                ok, why = keep_race(r, cfg)
                if not ok:
                    log[mid].append(f"race dropped ({why}): {r.get('title','')[:70]!r} {len(r['rows'])} rows")
                    continue
                if not r.get("sex"):
                    log[mid].append(f"race dropped (sex unknown): {r.get('title','')[:70]!r} {len(r['rows'])} rows")
                    continue
                r["file"] = f
                if cfg.get("note"):
                    r.setdefault("notes", []).append(cfg["note"])
                kept.append(r)
        # race ids
        bysex = defaultdict(list)
        for r in kept:
            bysex[r["sex"]].append(r)
        for sx, rs in bysex.items():
            if len(rs) == 1:
                rs[0]["race_id"] = f"{mid}-{sx}"
            else:
                seen = Counter()
                for r in rs:
                    d = division_label(r)
                    seen[d] += 1
                    r["race_id"] = f"{mid}-{sx}-{d}" + (f"-{seen[d]}" if seen[d] > 1 else "")
        for r in kept:
            race_rows.append(finalize(r, meet, r["file"], gaps))
    race_rows.sort(key=lambda x: x["race_id"])
    with open(OUT / "races.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, RACE_COLS)
        w.writeheader()
        w.writerows(race_rows)
    with open(OUT / "team_gaps.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["team_raw", "how", "n_rows"])
        for (t, how), n in sorted(gaps.items(), key=lambda kv: -kv[1]):
            w.writerow([t, how, n])
    with open(RAW / "manual_files.csv", "w", newline="", encoding="utf-8") as fh:      # files saved by hand, read by check.py / write_inventory.py
        w = csv.writer(fh)
        w.writerow(["meet_id", "season", "date", "url", "local_path", "format", "status"])
        for mid, lst in MANUAL.items():
            for fn, key, kw in lst:
                rel = f"data/raw/test_2021_2023/manual/{mid}/{fn}"
                w.writerow([mid, mid[:4], meets[mid]["date"], f"saved from a browser ({rel})", rel, "pdf", "manual"])
    (RAW / "parse_file_log.json").write_text(json.dumps(log, indent=1, ensure_ascii=False))
    print(Counter((r["season"], r["parse_status"]) for r in race_rows))
