"""Part `ocr`: the scanned (image-only) 2014-19 result PDFs listed in data/meets/needs_ocr_pdf{A,B}.csv.

Reads the strip-OCR caches in data/raw/ocr/ (built once with `run.py --part ocr --ocr-strips`; never rebuilt by a
normal run, since Vision output can change with the macOS version) through xc_data/parse/formats/ocr_scans.py, and
writes data/interim/results_parts/ocr/, data/meets/races_parts/ocr.csv, team_gaps_ocr.csv and parse_log_ocr.md.
Per-file layouts (FILES) and the AUS 2016 team-name resolver live here.
"""
from __future__ import annotations
import csv, re
from collections import Counter, defaultdict

from xc_data.parse.formats.ocr_scans import (  # noqa: F401  (engine names used by the registry and the run)
    ROOT, OCR_DIR, SCALES, build_strips, load_full, load_cells, page_rows, hdr_text, split_name, team_code,
    assign_places, repair_times, validate, rescue_names, drv_cis, drv_hytek, drv_sections, RESULT_COLS, RACE_COLS)
from xc_data.teams import map_team, normalise_team  # noqa: F401

PART = "ocr"


def queue():
    out = []
    for fn in ("needs_ocr_pdfA.csv", "needs_ocr_pdfB.csv"):
        with open(ROOT / "data" / "meets" / fn, newline="") as f:
            out += list(csv.DictReader(f))
    return out


# ----------------------------------------------------------------------------------------------
# Part 5: per-file registry
# ----------------------------------------------------------------------------------------------
GRADE_PREFIX = r"^(?:[A-Z]{1,2}\d?|\d{1,2})\s+(?=[A-Z])"
HYTEK_MERGED = dict(place=None, name=(0.0, 0.30), merged_place=True, team=(0.30, 0.50), time=(0.50, 0.62), fd=2)
ARS = dict(fd=2, hms=True)

FILES = {
    "cis-championships2014-11-08-15-57-47": dict(meet_id="2014-cis-championships", driver=drv_cis, family="athletics-northeast finish list",
        ctx={"team_fix": {"UNIVERSITY OF": ("SASK", 1), "UNIVERSITE DU QUEBEC A": ("", 1)}}),   # 'University of' = Saskatchewan (Bigsby, same runner as Cougar Trot); UQ campus ambiguous
    "gonzaga-invitational2014-09-20-21-42-43": dict(meet_id="2014-gonzaga-invitational", driver=drv_hytek, family="hytek",
        ctx={"cfg": dict(HYTEK_MERGED, time=(0.52, 0.64))}),
    "mustang-open2014-10-09-21-45-34": dict(meet_id="2014-mustang-open", driver=drv_sections, family="race-management overall list",
        ctx={"sections": [
            dict(sex="F", dist=4.0, pages=(1, 3), label="Event 1 women 4k (overall, mixed HS/college/university field)",
                 cfg=dict(place=(0, 0.12), name=(0.255, 0.50), team=(0.50, 0.76), team_strip=GRADE_PREFIX, time=(0.84, 0.95), fd=0)),
            dict(sex="M", dist=6.0, pages=(4, 5), label="Event 2 men 6k (overall, mixed HS/college/university field)",
                 cfg=dict(place=(0, 0.12), name=(0.255, 0.50), team=(0.50, 0.76), team_strip=GRADE_PREFIX, time=(0.84, 0.95), fd=0))],
            "skipped": ["pages 6-9: 'DIVISION: 1 High School Division' re-listing of events 1 and 2 (high-school runners only; same athletes already in the overall lists)"]}),
    "rseq-aus-interlocking-meet2014-10-11-18-27-04": dict(meet_id="2014-rseq-aus-interlocking-meet", driver=drv_sections, family="StFX results sheet",
        ctx={"sections": [
            dict(sex="F", dist=6.0, pages=(2, 3), label="Women's results (6K)", cfg=dict(name=(0.08, 0.415), merged_place=True, team=(0.415, 0.52), time=(0.52, 0.64), fd=2, hms=True, glue_short=True)),
            dict(sex="M", dist=8.0, pages=(4, 5), label="Men's results (8K)", cfg=dict(name=(0.08, 0.415), merged_place=True, team=(0.415, 0.52), time=(0.52, 0.64), fd=2, hms=True, glue_short=True))],
            "skipped": ["pages 1 and 6: team-score sheets"]}),
    "northwest-inland-classic2015-10-17-17-13-46": dict(meet_id="2015-northwest-inland-classic-u-of-calgary", driver=drv_sections, family="inland empire overall results",
        ctx={"sections": [dict(sex=sx, dist=d, pages=pg, suffix=sf, label=lb, skip_if_no_usports=True,
                               cfg=dict(place=(0, 0.07), name=(0.12, 0.42), name_re=r"^(?:\d{1,3}\s+)?(.+)$", team=(0.455, 0.70), team_strip=r"^[FM]\s+", time=(0.73, 0.81), fd=0, bib=(0.06, 0.12)))
                          for sx, d, pg, sf, lb in [("M", 8.0, (2, 3), "-nd1", "Men non-Division 1"), ("M", 8.0, (5, 5), "-d1", "Men Division 1"),
                                                     ("F", 6.0, (7, 8), "-nd1", "Women non-Division 1"), ("F", 6.0, (10, 10), "-d1", "Women Division 1")]],
            "skipped": ["pages 1, 4, 6, 9: team results"]}),
    "stfx-invitational2015-09-26-15-43-13": dict(meet_id="2015-stfx-invitational", driver=drv_sections, family="StFX results sheet",
        ctx={"sections": [
            dict(sex="F", dist=6.0, pages=(1, 2), label="Women", cfg=dict(place=(0.05, 0.125), name=(0.05, 0.33), merged_place=True, team=(0.33, 0.58), time=(0.60, 0.76), fd=0, hms=True)),
            dict(sex="M", dist=8.0, pages=(4, 5), label="Men", cfg=dict(place=(0.05, 0.125), name=(0.05, 0.33), merged_place=True, team=(0.33, 0.58), time=(0.60, 0.76), fd=0, hms=True))],
            "skipped": ["pages 3 and 6: aggregate team pages"]}),
    "aus-cross-country-championships2016-10-29-13-28-36": dict(meet_id="2016-aus-cross-country-championships", driver=drv_hytek, family="hytek",
        ctx={"cfg": HYTEK_MERGED, "resolver": "aus16", "team_fix": {"UNIVERSITY O": ("", 1)}}),   # all 'University *' teams at the AUS championships are AUS schools
    "husson-harrier-invitational2016-09-11-03-55-14": dict(meet_id="2016-husson-harrier-invitational", driver=drv_sections, family="meetpro two-column",
        ctx={"sections": [
            dict(sex="M", dist=6.92, pages=(1, 1), label="Race #1 men 4.3 mi", cfg=dict(halves=[
                dict(x=(0.0, 0.5), yr_tag=True, name=(0.0, 0.20), merged_place=True, team=(0.20, 0.335), time=(0.375, 0.43), fd=1, allow_dnf=True),
                dict(x=(0.5, 1.0), yr_tag=True, name=(0.5, 0.67), merged_place=True, team=(0.67, 0.79), time=(0.82, 0.89), fd=1, allow_dnf=True)])),
            dict(sex="F", dist=4.67, pages=(2, 2), label="Race #2 women 2.9 mi", cfg=dict(halves=[
                dict(x=(0.0, 0.5), yr_tag=True, name=(0.0, 0.20), merged_place=True, team=(0.20, 0.335), time=(0.375, 0.43), fd=1, allow_dnf=True),
                dict(x=(0.5, 1.0), yr_tag=True, name=(0.5, 0.67), merged_place=True, team=(0.67, 0.79), time=(0.82, 0.89), fd=1, allow_dnf=True)]))]}),
    "invitation-sherbrooke2016-09-25-17-10-41": dict(meet_id="2016-invitation-sherbrooke", driver=drv_sections, family="race-management overall list",
        ctx={"sections": [
            dict(sex="F", dist=6.0, pages=(1, 2), label="Event 9 women Universite 6K", cfg=dict(place=(0, 0.14), name=(0.27, 0.50), team=(0.50, 0.77), team_strip=GRADE_PREFIX, time=(0.84, 0.95), fd=1)),
            dict(sex="M", dist=8.0, pages=(3, 4), end_re=r"Event # 11", end_re_page=4, label="Event 10 men Universite 8K", cfg=dict(place=(0, 0.14), name=(0.27, 0.50), team=(0.50, 0.77), team_strip=GRADE_PREFIX, time=(0.84, 0.95), fd=1)),
            dict(sex="F", dist=6.0, pages=(4, 4), suffix="-open", start_re=r"Event # 11", start_re_page=4, label="Event 11 women Ouvert 6K", cfg=dict(place=(0, 0.14), name=(0.27, 0.50), team=(0.50, 0.77), team_strip=GRADE_PREFIX, time=(0.84, 0.95), fd=1))]}),
    "u-of-r-cougar-trot-x-country2016-09-18-03-54-23": dict(meet_id="2016-u-of-r-cougar-trot-x-country", driver=drv_hytek, family="hytek",
        ctx={"cfg": dict(place=(0, 0.09), name=(0.12, 0.40), team=(0.44, 0.70), time=(0.70, 0.82), fd=2)}),
    "2017-Ronn-Pynn_Invitational": dict(meet_id="2017-ronn-pynn-invitational", driver=drv_sections, family="race-management finish list",
        ctx={"sections": [
            dict(sex="M", dist=8.0, pages=(1, 3), label="Men's 8K overall finish list", cfg=dict(place=(0, 0.16), name=(0.20, 0.50), name_re=r"^(?:\d{1,4}\s+)?(.+)$", team=(0.50, 0.72), time=(0.70, 0.80), fd=1, glued_time=True)),
            dict(sex="F", dist=5.0, pages=(7, 8), label="Women's 5K overall finish list", cfg=dict(place=(0, 0.16), name=(0.20, 0.50), name_re=r"^(?:\d{1,4}\s+)?(.+)$", team=(0.50, 0.72), time=(0.70, 0.80), fd=1, glued_time=True))],
            "skipped": ["pages 4-6 and 9-11: per-team detail pages (duplicate of the overall list)"]}),
    "StFX_Invitational_Cross_Country_results_2018": dict(meet_id="2018-st-fx-invitational", driver=drv_sections, family="timing-company export",
        ctx={"sections": [
            dict(sex="F", dist=6.0, pages=(1, 1), label="Women (distance not printed; 6K from pace)", cfg=dict(place=(0.05, 0.12), name=(0.05, 0.34), merged_place=True, team=(0.34, 0.55), time=(0.55, 0.68), fd=3, hms=True)),
            dict(sex="M", dist=8.0, pages=(3, 4), label="Men (distance not printed; 8K from time)", cfg=dict(place=(0.05, 0.12), name=(0.05, 0.34), merged_place=True, team=(0.34, 0.55), time=(0.55, 0.68), fd=3, hms=True))],
            "skipped": ["page 2: team scoring table"]}),
    "2018_AUS_Cross_Country_Championship_Results": dict(meet_id="2018-aus-championships", driver=drv_sections, family="timing-company export",
        ctx={"sections": [
            dict(sex="F", dist=8.0, pages=(1, 2), label="8Km Women Overall Results", cfg=dict(place=(0.1, 0.20), name=(0.19, 0.295), team=(0.295, 0.455), time=(0.54, 0.63), fd=2, hms=True)),
            dict(sex="M", dist=10.0, pages=(3, 4), label="10Km Men Overall Results", cfg=dict(place=(0.1, 0.20), name=(0.19, 0.295), team=(0.295, 0.455), time=(0.54, 0.63), fd=2, hms=True))],
            "skipped": ["page 4 lower half: XC report team table"]}),
    "Acadia_Invitational_2019": dict(meet_id="2019-acadia-invitational", driver=drv_sections, family="timing-company export",
        ctx={"sections": [
            dict(sex="F", dist=6.0, pages=(1, 2), label="Womens 6K Overall Results", full_pages=(2,),
                 cfg=dict(place=(0.1, 0.20), name=(0.20, 0.32), team=(0.32, 0.46), time=(0.53, 0.63), fd=2, hms=True),
                 page_cfg={2: dict(place=(0.1, 0.24), name=(0.24, 0.33), team=(0.33, 0.45), time=(0.50, 0.60), fd=2, hms=True)}),
            dict(sex="M", dist=8.0, pages=(5, 5), label="Mens 8K Overall Results", cfg=dict(place=(0.1, 0.20), name=(0.20, 0.32), team=(0.32, 0.46), time=(0.53, 0.63), fd=2, hms=True))],
            "skipped": ["pages 3-4 and 6-7: team result pages"]}),
}


# ----------------------------------------------------------------------------------------------
# Part 6: AUS 2016 truncated team names ("University o"), resolved from the team-score pages
# ----------------------------------------------------------------------------------------------
def aus16_scorers(cells):
    """{(sex_key, team full name): set(places)} from the 'Team Scores' tables (place lists per team)."""
    out = {}
    for pg in sorted(cells):
        rows = page_rows(cells[pg])
        in_scores, sex = False, None
        t = hdr_text(rows, 0.12)
        sex = "F" if re.search(r"Women", " ".join(r.text for r in rows[:8])) else ("M" if re.search(r"\bMen\b", " ".join(r.text for r in rows[:8])) else None)
        for row in rows:
            if "Team Scores" in row.text:
                in_scores = True
                continue
            if not in_scores:
                continue
            first = row.cells[0]
            m = re.match(r"^(\d{1,2})\s+(.+)$", first.text)
            if m and first.x < 0.12:
                team = m.group(2).strip()
                nums = set()
                for c in row.cells[1:]:
                    if c.x < 0.37:
                        continue
                    for n in re.findall(r"\d+", c.text):
                        nums.add(int(n))
                out[(pg, team)] = nums
    return out


def resolve_aus16(race, cells):
    """Assign full team names to Hy-Tek's 12-char 'University o' strings using the scorer lists on the team pages."""
    sc = aus16_scorers(cells)
    pages = sorted({r.page for r in race.recs})
    # team pages sit on the last page(s) of each event: take team rows from the page range of this race
    team_places = {}
    for (pg, team), nums in sc.items():
        if min(pages) <= pg <= max(pages) + 1:
            team_places.setdefault(team, set()).update(nums)
    for r in race.recs:
        raw = r.team_raw.strip()
        if normalise_team(raw) in ("UNIVERSITY O", "UNIVERSITY OF"):
            cands = [t for t, nums in team_places.items() if r.place in nums and normalise_team(t).startswith(("UNIVERSITY OF", "UNIVERSITE DE"))]
            # r.place is final place assigned later: caller runs this after assign_places
            if len(cands) == 1:
                r.team_raw = cands[0]; r.notes.append(f"team 'University o' resolved to {cands[0]} from team-score page")
            else:
                r.notes.append("team 'University o' ambiguous (UNB or UPEI), left uncoded")


def load_meets():
    with open(ROOT / "data" / "meets" / "meets.csv", newline="") as f:
        return {r["meet_id"]: r for r in csv.DictReader(f)}


def fmt_t(x):
    return "" if x is None else (f"{x:.2f}".rstrip("0").rstrip(".") if x != int(x) else str(int(x)))


def run_file(row, meets, eye):
    pdf = ROOT / row["local_path"]
    stem = pdf.stem
    spec = FILES[stem]
    meet = meets[spec["meet_id"]]
    slug = re.sub(r"^\d{4}-", "", spec["meet_id"])
    season = meet["season"]
    ctx = dict(spec["ctx"])
    cells = load_cells(stem)
    ctx["full"] = load_full(stem)
    races, skipped = spec["driver"](cells, ctx)
    allrecs = [r for rc in races for r in rc.recs]
    n_resc = rescue_names(allrecs, pdf, "name")
    n_resc_t = rescue_names(allrecs, pdf, "team")
    team_fix = ctx.get("team_fix", {})
    out_races, used_ids, gaps = [], set(), Counter()
    gap_info = {}
    skipped = list(skipped)
    if n_resc_t:
        skipped.append(f"(info) {n_resc_t} empty team cell(s) recovered by targeted 5x re-OCR of the row")
    if n_resc:
        skipped.append(f"(info) {n_resc} name cell(s) missed by all OCR passes were recovered by a targeted 5x re-OCR of the row")
    file_log = dict(stem=stem, meet_id=spec["meet_id"], pages=row["pages"], family=spec["family"], skipped=skipped, races=[])
    for race in races:
        assign_places(race)
        if ctx.get("resolver") == "aus16":
            resolve_aus16(race, cells)
        repair_times(race)
        validate(race)
        base = f"{spec['meet_id']}-{race.sex}{getattr(race, 'suffix', '')}"
        if race.collegial:
            base += "-col"
        rid, k = base, 2
        while rid in used_ids:
            rid = f"{base}-{k}"; k += 1
        used_ids.add(rid)
        race.race_id = rid
        n_us = 0
        rows = []
        for r in race.recs:
            key = normalise_team(r.team_raw)
            fixk = key if key in team_fix else next((k for k in team_fix if len(k) > 14 and key.startswith(k)), None)
            if fixk is not None:
                code, us = team_fix[fixk]; cleaned = r.team_raw
            else:
                code, us, cleaned = team_code(r.team_raw, slug)
            if race.collegial:
                code, us = "", 0
            first, last = split_name(r.name)
            n_us += us
            if not us and r.team_raw and meet["meet_type"] != "us_meet":
                gaps[cleaned] += 1
                gap_info.setdefault(cleaned, set()).add(rid)
            elif not us and r.team_raw:
                gaps[cleaned] += 1
                gap_info.setdefault(cleaned, set()).add(rid)
            rows.append(dict(race_id=rid, place=r.place, name_raw=r.name, first=first, last=last, team_raw=r.team_raw, team_code=code,
                             time_s=fmt_t(r.time_s), status=r.status, bib=r.bib, year_of_eligibility=r.yr, is_usports=us, _notes=r.notes))
        race.rows, race.n_us = rows, n_us
        # US-meet races without a single U SPORTS athlete are skipped like pdfB does
        race.skipped_no_us = (meet["meet_type"] == "us_meet" and n_us == 0)
        if race.skipped_no_us:
            race.status = "skipped"
        race.row_notes = sum(1 for r in race.recs if r.notes)
        out_races.append(race)
        file_log["races"].append(race)
    return dict(meet=meet, season=season, races=out_races, gaps=gaps, gap_info=gap_info, log=file_log, spec=spec, cells=cells)


def race_row(res, race):
    meet = res["meet"]
    n_dnf = sum(1 for r in race.rows if r["status"] != "FIN")
    n_fin = len(race.rows) - n_dnf
    st = race.stats
    notes = [f"family={res['spec']['family']}; pages={res['log']['pages']}; label='{race.label}'",
             f"scanned PDF read with strip-OCR (3 scales, merged); lowconf<0.9 rows {st['lowconf']}/{st['n']} ({st['lowconf_share']:.1%})"]
    if race.collegial:
        notes.append("collegial race")
    if getattr(race, "note", ""):
        notes.append(race.note)
    if getattr(race, "deskewed", None):
        notes.append("rotated scan flattened on page(s) " + ",".join(str(p) for p, _ in race.deskewed))
    if race.n_inferred:
        notes.append(f"{race.n_inferred} places inferred from row order (place cell not read)")
    if race.n_missing:
        notes.append(f"{race.n_missing} rows missing in OCR (place jumps)")
    nd = sum(1 for r in race.recs if any("fraction" in x for x in r.notes))
    if nd:
        notes.append(f"{nd} times read to whole seconds only (decimals unreadable)")
    if race.n_blanked_order or race.n_repaired:
        notes.append(f"time repairs: {race.n_repaired} fixed from alt OCR, {race.n_blanked_order} blanked (order break)")
    nblank = sum(1 for r in race.rows if r["time_s"] == "" and r["status"] == "FIN")
    if nblank:
        notes.append(f"{nblank} finishers with blank time")
    if race.issues:
        notes.append("issues: " + "; ".join(race.issues))
    if race.skipped_no_us:
        notes.append("no U SPORTS athletes in race; results not written")
    notes.append(f"U SPORTS rows {race.n_us}/{len(race.rows)}")
    return dict(race_id=race.race_id, meet_id=meet["meet_id"], season=meet["season"], date=meet["date"], sex=race.sex,
                distance_km=("" if race.distance is None else race.distance), race_type=meet["meet_type"],
                source_url=meet["result_urls"].split("|")[0], source_format="pdf", n_rows=len(race.rows), n_finishers=n_fin,
                parse_status=race.status, parse_notes="; ".join(notes))


def write_outputs(results, eye):
    res_root = ROOT / "data" / "interim" / "results_parts" / "ocr"
    race_rows, gap_rows = [], []
    gaps_all = defaultdict(lambda: [0, set(), ""])
    for res in results:
        for race in res["races"]:
            race_rows.append(race_row(res, race))
            if race.status in ("ok", "partial") and race.rows and not race.skipped_no_us:
                d = res_root / res["season"]
                d.mkdir(parents=True, exist_ok=True)
                with open(d / f"{race.race_id}.csv", "w", newline="") as f:
                    w = csv.DictWriter(f, RESULT_COLS, extrasaction="ignore")
                    w.writeheader()
                    w.writerows(race.rows)
        for t, n in res["gaps"].items():
            g = gaps_all[(t, res["meet"]["meet_id"])]
            g[0] += n
            g[1] |= res["gap_info"][t]
            g[2] = res["meet"]["meet_type"]
    with open(ROOT / "data" / "meets" / "races_parts" / "ocr.csv", "w", newline="") as f:
        w = csv.DictWriter(f, RACE_COLS)
        w.writeheader(); w.writerows(race_rows)
    with open(ROOT / "data" / "meets" / "team_gaps_ocr.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["team_raw_cleaned", "meet_id", "meet_type", "n_rows", "races"])
        for (t, mid), (n, rids, mt) in sorted(gaps_all.items(), key=lambda kv: (kv[0][1], -kv[1][0])):
            w.writerow([t, mid, mt, n, "|".join(sorted(rids))])
    return race_rows


EYE_CHECKS = [
    ("2014-cis-championships-M", "Rendered pages 3, 4, 5 (pypdfium2, scale 2) and compared: place 1 Ross Proudfoot 33:47.2, 2 Tristan Woodfine 33:54.8, 3 Charles Philibert-Thiboutot 34:04.2, 10 Alex Wilkie 34:29.4, 63 Matthias Mueller 36:31.1, 124 (last) Pablo Ulloa 45:45.5. All match the parsed rows (place, name, team, time). Image: png/cis2014_p3.png, cis2014_p4.png, cis2014_p5.png. The page shows Santiago Bessai (65) with team McGill U.; the first OCR passes missed that cell and a targeted re-OCR was needed."),
    ("2016-aus-cross-country-championships-F", "Rendered page 1: places 1 Colleen Wilson 21:29.00, 2 Sarah Myatt 22:37.00, 3 Liz MacDonald 22:47.00, 10 Kamylle Frenette 23:42.00, 29 Rachel Bennett 25:24.00 all match. Last place (56 Alexandra Hachey 35:53.00) was read from the plain full-page OCR pass and agrees with the parsed row; it was not rendered. png/aus2016_p1.png"),
    ("2016-aus-cross-country-championships-M", "Rendered pages 3 (top and foot): places 1 Cal Dewolfe 32:22.00, 2 Alex Cyr 32:23.00, 3 Scott Donald 32:26.00, 10 Nick Favero 33:44.00 and last (51) Lucas Clow 53:29.00 match; a middle place (26 Jeremy Thompson 36:44) was not rendered. png/aus2016_p3.png, aus2016_p3b.png"),
    ("2018-aus-championships-F", "Rendered page 1: places 1 Michelle Reddy 00:29:23.21, 2 Savanna Jordan 00:29:56.81, 3 Katie Robinson 00:30:14.69, 10 Jane Hergett 00:31:13.45, 29 Katrina Lynn Picco 00:34:22.61 match. Last place (56 Alaina Mejia 49:00.62) agrees with the full-page OCR pass but was not rendered. png/aus2018_p1.png, aus2018_p1_mid.png"),
    ("2018-aus-championships-M", "Rendered pages 3 and 4: places 1 Angus Rawling 31:33.23, 2 Andrew Peverill 31:53.89, 3 Alex Neuffer 32:24.29, 10 Levi Moulton 33:22.86, 23 Mitchell Spragg (34:44; decimals unreadable in OCR, image says 34:44.51), 26 Dawson Nancekievill 34:55.20 and last (50) Mark Bartlett 49:25.53 all match. png/aus2018_p3_top.png, aus2018_p3_mid.png, aus2018_p4_end.png"),
    ("2015-northwest-inland-classic-u-of-calgary-F-nd1", "Rendered pages 7 and 8: place 1 Emma Cook-Clarke (U. Calgary) 16:38, 2 Megan Rolland 16:47, 3 Alyssa Harmon 16:58, 10 Ruth Lewinski 17:39; place 56 Natalie Herring (Lc State) 19:32 and 57 Patryce McWilliams 19:39 match the parsed rows. This is the page that exposed the rotated-scan problem (name and place columns sat about one row away from the time column). png/nw_p7_top.png, nw_p8_top.png"),
    ("2018-st-fx-invitational-M", "Rendered page 3: places 1 Alex Neuffer 26:41.47, 2 Paul MacLellan 27:33.59, 3 Michael Colford 27:43.23, 10 Luc Gallant 28:35.62 match. png/stfx18_p3_top.png"),
    ("2016-invitation-sherbrooke-M", "Rendered page 4 foot: last place 65 Rohan Kulkarni (U. Carleton) 39:04.5 matches; the Event 11 women's 'Ouvert' race (2 rows: Anne-Marie Comeau 21:52.1, Justine Provencher 27:54.2) matches. png/sherb_p4_bot.png"),
]

PARSER_NOTES = """
## Method (what is different from the text-layer parsers)
- The 14 PDFs are image-only, so the plain `xc_data/ocr/pdf_ocr` pass (cached as `data/raw/ocr/<pdf>.jsonl`) was only the starting point: Vision silently drops whole table cells when a page has many columns (for example every first-name cell on the 2018 StFX sheet except one).
- The strip builder (`--ocr-strips`) therefore cuts every page at blank vertical gutters into column strips, cuts each strip into three overlapping y-bands, and OCRs each crop alone (`data/raw/ocr/strip_ocr`, source `strip_ocr.swift`). It runs at scales 2, 3 and 4 and the three readings of each cell are merged (`<pdf>.strips.jsonl`, `.strips2.jsonl`, `.strips4.jsonl`). A cell keeps all its candidate readings; the time reader takes the candidate that matches the expected format, then the majority.
- Rows are anchored on the finish-time cell (one per runner). Other cells join the nearest time row after a per-column vertical correction, because several scans are slightly rotated or warped (the 2015 Northwest Inland pages, for example, sat about a full row off between the name and time columns). Where the tilt was large the correction is taken from the place numbers themselves.
- A name or team cell that every pass missed is re-read from a 5x crop of just that row (`name recovered by targeted re-OCR` in the row notes). Winner or last-place rows are never silently dropped.
- Place is the printed place when it is plausible, otherwise previous + 1 (the number of such rows is in each race's parse_notes). Times: O/o to 0, l/I to 1, S to 5, '-' to '.', a leading dot dropped; if the fraction of a second is unreadable in every pass the whole second is used and the row is noted.
- Times that break the ordering (below the previous or above the next) are first tried against the other readings, then blanked with a note. Times outside 600-4000 s are blanked with a note.
- `lowconf` = rows where the mean Vision confidence over passes of the name or time cell is below 0.9.
"""


def write_log(results, race_rows):
    out = ["# parse_log_ocr: scanned (image-only) result PDFs", "",
           "Generated by `xc_data/parse/parts/ocr.py` (`xc_data/parse/run.py --part ocr --ocr-strips` builds the OCR caches, `xc_data/parse/run.py --part ocr` parses them). Rerun to regenerate this file.", ""]
    n_races = len(race_rows)
    out.append(f"- Files: {len(results)}; races: {n_races} (ok {sum(1 for r in race_rows if r['parse_status']=='ok')}, partial {sum(1 for r in race_rows if r['parse_status']=='partial')}, failed {sum(1 for r in race_rows if r['parse_status']=='failed')}, skipped {sum(1 for r in race_rows if r['parse_status']=='skipped')})")
    out.append(f"- Finishers written (ok/partial, non-skipped): {sum(int(r['n_rows']) for r in race_rows if r['parse_status'] in ('ok','partial'))}")
    out.append("- Races skipped: the US-meet races with no U SPORTS athlete (results not written, like pdfB), see per-file notes.")
    out.append(PARSER_NOTES)
    out.append("## Files")
    for res in results:
        lg = res["log"]
        out.append(f"\n### {lg['meet_id']}  (`{lg['stem']}.pdf`, {lg['pages']} pages, family: {lg['family']})")
        for r in lg["races"]:
            rr = next(x for x in race_rows if x["race_id"] == r.race_id)
            win = r.recs[0] if r.recs else None
            wtxt = f"; winner {win.name} {fmt_t(win.time_s)}s" if win else ""
            out.append(f"- **{r.race_id}**: {rr['parse_status']}, {rr['n_rows']} rows ({rr['n_finishers']} finishers), {rr['distance_km']} km{wtxt}. {rr['parse_notes']}")
        for sk in lg["skipped"]:
            out.append(f"- skipped / info: {sk}")
    out.append("\n## Eye verification (rendered PNGs under `data/raw/ocr/png/`)")
    for rid, txt in EYE_CHECKS:
        out.append(f"- **{rid}**: {txt}")
    out.append("""
## Assumptions and open points
- Distances not printed in the file were set from the usual AUS/RSEQ distances and checked against pace: 2018 StFX women 6K (pace 3:48/km) and men 8K (pace is per mile, 26:41 / 5:23 = 4.96 mi); 2015 StFX women 6K and men 8K; 2014 RSEQ/AUS interlock women 6K and men 8K (given in the team-sheet headings). Northwest Inland 2015 men 8K and women 6K (pace column). CIS 2014 men 10K and women 6K (pace column: 33:47 at 3:23/km).
- Collegial (CCAA) races: none of these 14 files has a separate collegial race, so no `-col` ids. The 2014 Mustang Open is one overall event per sex mixing high-school, college (Augustana, Humber, Lambton) and university runners; it was parsed whole and is flagged in parse_notes, with is_usports set only for university teams. Its HIGH SCHOOL DIVISION re-listing (pages 6-9) was skipped.
- Mustang and Sherbrooke times are mm:ss (Mustang) / mm:ss.d (Sherbrooke); Northwest Inland and StFX 2015 are whole seconds.
- Sherbrooke 2016 men's list: all 65 finishers present; the PDF is a 4-page excerpt (event 9 women, event 10 men, event 11 women open).
- Acadia 2019 women place 35 (Jenny Bellefontaine) has a source time of 1:31:38.07, a timing error; time_s is blank with a note. Her page-2 scan was unreadable in the strip pass, so that one page is read from the full-page OCR.
- AUS 2016: Hy-Tek truncates the school to 12 characters ('University o'). The team-score pages list the scoring and displacing runners per team, so UNB / UPEI were assigned from them wherever the runner appears there; the remaining women (4) and no men are left with team_raw 'University o', is_usports = 1 (it is the AUS championship) and a blank team_code.
- CIS 2014: 'University of' (truncated) is Saskatchewan (Robert Bigsby appears as Saskatchewan at the 2016 Cougar Trot); 'Universite du Quebec a' is one of the UQ campuses and stays uncoded (is_usports 1). MacEwan and Thompson Rivers map through `teams.py` as it stands now (it gained MACE and TRU while this ran).
- `team_code` comes from `xc_data/teams.py` `map_team` (not edited). Before calling it, team strings are cleaned (', Canada', 'X-Women', mascot names, grade prefixes, Cyrillic look-alikes) and a small local alias table turns forms like 'Dalhousie Tigers Women' or 'St. Francis' into names map_team knows. Whatever still misses is in `team_gaps_ocr.csv`.
""")
    (ROOT / "data" / "meets" / "parse_log_ocr.md").write_text("\n".join(out) + "\n")


def main():
    meets = load_meets()
    results = []
    for row in queue():
        results.append(run_file(row, meets, {}))
    rr = write_outputs(results, {})
    write_log(results, rr)
    return results, rr


def build_caches():
    """Build the strip-OCR caches that are missing (`run.py --part ocr --ocr-strips`). A normal run only reads them."""
    for r in queue():
        pdf = ROOT / r["local_path"]
        for sc in SCALES:
            out = OCR_DIR / (pdf.stem + (".strips.jsonl" if sc == 3.0 else f".strips{int(sc)}.jsonl"))
            if not out.exists():
                print("strips", pdf.name, sc, flush=True)
                build_strips(pdf, out, sc)
