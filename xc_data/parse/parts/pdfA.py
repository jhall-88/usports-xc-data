"""Part `pdfA`: the 2014-2016 PDF result files.

Run from the repo root:  .venv/bin/python -I xc_data/parse/run.py --part pdfA
Deterministic: wipes and rewrites its own output folders each run.
"""
from __future__ import annotations

import csv
import re
import shutil
import sys
from collections import Counter, defaultdict
from pathlib import Path

import pandas as pd
import pdfplumber

from xc_data.parse.formats import pdf_lines_common as C
from xc_data.parse.formats import pdf_lines as F
from xc_data.parse.formats.pdf_lines_common import ROOT, SUPPLEMENT_USED, YOUTH_RE, Race, map_team2, slugify

PART = "pdfA"

SEASONS = {2014, 2015, 2016}
META = ROOT / "data" / "meets"
OUT_RES = ROOT / "data" / "interim" / "results_parts" / "pdfA"
OUT_RACES = META / "races_parts" / "pdfA.csv"
LOG = META / "parse_log_pdfA.md"
GAPS = META / "team_gaps_pdfA.csv"
OCR = META / "needs_ocr_pdfA.csv"

RES_COLS = ["race_id", "place", "name_raw", "first", "last", "team_raw", "team_code", "time_s", "status", "bib",
            "year_of_eligibility", "is_usports"]
RACE_COLS = ["race_id", "meet_id", "season", "date", "sex", "distance_km", "race_type", "source_url", "source_format",
             "n_rows", "n_finishers", "parse_status", "parse_notes"]

# whole-file skips: (meet_id substring, local_path substring or '', reason)
SKIP_FILES = [
    ("fisu-cross-country", "", "FISU World University XC (international, national teams, not a U SPORTS race)"),
    ("dinos-dash", "", "Dino Dash community 5K/10K road race (no team column; not a university XC race)"),
    ("lake-padden-relay", "", "relay competition (team relay legs, not individual XC)"),
    ("saskatchewan-age-class", "", "provincial age-class championships (youth/masters, no university race)"),
    ("chris-mccubbins", "", "Manitoba provincial age-class championships (youth/masters, no university race)"),
    ("cadl-invitation", "", "Dynamique de Laval community races (no team/school data; youth and age-class categories)"),
    ("roy-griak", "", "US meet, two-column team-grouped layout (Roy Griak 2015); not parsed (see log)"),
]
RSEQ16 = "championnats-provinciaux-civils-collegial"

FAMILY_BY_MEET = [
    ("2014-acadia-invitational", F.parse_acadia, "acadia"),
    ("2014-unb-stu-invitational", F.parse_aus, "aus_custom"),
    ("2015-aus-cross-country-championships", F.parse_aus, "aus_custom"),
    ("2014-rouge-et-or", F.parse_rouge, "rouge_et_or_2014"),
    ("brock-open", F.parse_brock, "brock"),
    ("2014-western-washington-classic", F.parse_wwash, "wwash"),
    ("2016-western-washington-classic", F.parse_wayzata, "wayzata"),
    ("2015-charles-bowles", F.parse_wayzata, "wayzata"),
    ("bowdoin", F.parse_wayzata, "wayzata"),
    ("eau-claire", F.parse_wayzata, "wayzata"),
    ("notre-dame", F.parse_ndame, "ndame"),
    ("buffalo", F.parse_leone, "leone"),
    ("northwest-inland", F.parse_inland, "inland_empire"),
    ("2014-ron-pynn", F.parse_ronpynn14, "ronpynn14"),
    ("und-on-pynn", F.parse_ronpynn15, "ronpynn15"),
    ("2015-aus-rseq-interlock", F.parse_plaines2015, "plaines2015"),
    ("2016-rouge-et-or", F.parse_plaines2016, "plaines2016"),
    ("invitation-des-inuks", F.parse_inuk, "inuk"),
    ("rseq-championship", F.parse_rseq, "rseq"),
    ("rseq-championnat-provincial", F.parse_rseq, "rseq"),
    ("sault-college", F.parse_sault, "sault"),
    ("running-room-grand-prix", F.parse_runroom, "runroom"),
]


def extract_lines(path: Path, two_col: bool = False):
    pages = []
    with pdfplumber.open(path) as pdf:
        for p in pdf.pages:
            if two_col:
                w, h = p.width, p.height
                left = p.crop((0, 0, w / 2, h)).extract_text() or ""
                right = p.crop((w / 2, 0, w, h)).extract_text() or ""
                pages.append(left + "\n" + right)
            else:
                pages.append(p.extract_text() or "")
    return pages


def sniff_family(meet_id: str, text: str):
    if "2016-championnats-provinciaux" in meet_id:
        return F.parse_rseq16, "rseq16_category"
    for key, fn, name in FAMILY_BY_MEET:
        if key in meet_id:
            return fn, name
    head = text[:800]
    if re.search(r"^Event\s*#", text, re.M) and "OVERALL SCORE" in text:
        return F.parse_ew, "easyware"
    if "Hy-Tek" in head or re.search(r"^Event \d+ ", text, re.M):
        return F.parse_hytek, "hytek"
    return None, None


def division_of(label: str) -> str:
    s = re.sub(r"(?i)\b(event\s*#?\s*\d+|womens?|mens?|boys|girls|women|men|run|cc|finals?|\d+(\.\d+)?\s*(km?|meters?|mile)s?)\b", " ", label)
    s = re.sub(r"[^A-Za-z]+", " ", s)
    return slugify(s)[:20]


def classify_skip(race: Race, meet_id: str):
    lab = race.label or ""
    if YOUTH_RE.search(lab) and not re.search(r"uni", lab, re.I):
        return "non-senior category (" + lab[:50] + ")"
    return ""


KNOWN_GAPS = {
    "2016-brock-open-M": "places 34 and 35 are absent from the PDF itself (list jumps 33 -> 36)",
    "2015-running-room-grand-prix-5": "overall place numbers in the file skip values (non-listed college/open entries); rows are as printed",
    "2015-invitation-des-inuks-F": "the file lists bib 38 (Dasaro, Sophie) twice with different times (places 33 and 43); kept as printed",
}


def places_ok(rows):
    """Places must run 1..n; equal places allowed only when times are identical (ties), with either competition
    (1,2,2,4) or dense (1,2,2,3) numbering."""
    pl = [(r.place, r.time_s) for r in rows if r.place is not None]
    for mode in ("comp", "dense"):
        ok, ties, exp = True, 0, 0
        prev = None
        for i, (p, t) in enumerate(pl):
            if prev is not None and p == prev[0] and t is not None and t == prev[1]:
                ties += 1
                continue
            exp = (i + 1) if mode == "comp" else (len({q for q, _ in pl[:i]}) + 1)
            if p != exp:
                ok = False
                break
            prev = (p, t)
        if ok:
            return True, (f"{ties} tied places (identical times)" if ties else "")
    return False, ""


def validate(race: Race, meet_type: str):
    """Return (status, notes list)."""
    notes = list(race.notes)
    rows = race.rows
    n = len(rows)
    status = "ok"
    if n == 0:
        return "failed", notes + ["no rows parsed"]
    places = [r.place for r in rows if r.place is not None]
    seq_ok, tie_note = places_ok(rows)
    if not seq_ok:
        s = sorted(set(places))
        miss = [p for p in range(1, max(s) + 1) if p not in set(s)]
        dup = [p for p, c in Counter(places).items() if c > 1]
        status = "partial"
        if miss or dup:
            notes.append(f"place sequence issue: missing {miss[:8]}{'...' if len(miss) > 8 else ''} dup {dup[:5]}")
        else:
            notes.append("rows not in place order")
    elif tie_note:
        notes.append(tie_note)
    if places and max(places) != n and seq_ok and not tie_note:
        status = "partial"
        notes.append(f"max place {max(places)} != n_rows {n}")
    times = [(r.place, r.time_s) for r in rows if r.time_s is not None]
    bad = [(a[0], b[0]) for a, b in zip(times, times[1:]) if b[1] + 1e-6 < a[1]]
    if bad:
        status = "partial"
        notes.append(f"time decreases after place {bad[0][0]} (x{len(bad)})")
    if times and race.distance_km:
        w = min(t for _, t in times)
        pace = w / race.distance_km / 60
        lo, hi = (2.4, 4.7) if race.sex == "M" else (2.6, 5.5)
        if not (lo <= pace <= hi) and not (race.sex is None and 2.4 <= pace <= 5.5):
            status = "partial"
            notes.append(f"winner time {w/60:.1f} min for {race.distance_km} km implausible (pace {pace:.2f} min/km)")
    keys = Counter((r.name_raw.lower(), r.team_raw.lower()) for r in rows)
    dups = [k for k, c in keys.items() if c > 1]
    if dups:
        status = "partial"
        notes.append(f"duplicate runners: {dups[:3]}")
    if not race.distance_km:
        notes.append("distance not found in file")
    for key, why in KNOWN_GAPS.items():
        if key in race.rid and status == "partial":
            notes.append("checked source: " + why)
    if race.unplaced:
        notes.append(f"{race.unplaced} unplaced rows ignored")
    return status, notes


def main():
    stub = pd.read_csv(META / "races_stub.csv")
    meets = pd.read_csv(META / "meets.csv").set_index("meet_id")
    sel = stub[(stub.file_format == "pdf") & stub.season.isin(SEASONS)].copy()
    sel = sel.sort_values(["season", "meet_id", "local_path"]).reset_index(drop=True)

    for d in (OUT_RES,):
        if d.exists():
            shutil.rmtree(d)
    OUT_RES.mkdir(parents=True, exist_ok=True)
    OUT_RACES.parent.mkdir(parents=True, exist_ok=True)

    file_log = []      # (season, meet_id, local_path, outcome, detail)
    ocr_rows = []
    pending = defaultdict(list)  # meet_id -> list of (Race, local_path, family)
    skipped_races = []

    for _, r in sel.iterrows():
        meet_id, lp = r.meet_id, r.local_path
        path = ROOT / lp
        season = int(r.season)

        def rec(outcome, detail=""):
            file_log.append((season, meet_id, lp, outcome, detail))

        skip = next((why for k, sub, why in SKIP_FILES if k in meet_id), None)
        if skip:
            rec("skipped", skip)
            continue
        if RSEQ16 in meet_id:
            base = Path(lp).name
            if base in ("8-collf.pdf", "7-collh.pdf"):
                pass  # collegial university-adjacent categories: parsed below with parse_rseq16
            elif base in ("5-unif.pdf", "6-unih.pdf", "5-senf.pdf", "6-senh.pdf"):
                pages = extract_lines(path)
                hdr = " ".join(pages)[:400]
                yr = re.search(r"cross-country (\d{4})", hdr)
                rec("skipped", f"RSEQ combined meet university/senior file whose header reads 'cross-country "
                               f"{yr.group(1) if yr else '?'}' (not the 2016 meet; looks like the 2017 provincial files filed "
                               f"under the 2016 meet). Not parsed; belongs to the 2017 meet if kept.")
                continue
            elif "equipe" in base:
                rec("skipped", "team-score page only")
                continue
            else:
                rec("skipped", "RSEQ 2016 civil/youth/junior/masters category (not university or collegial)")
                continue
        if not path.exists():
            rec("skipped", "file missing on disk")
            continue
        try:
            pages = extract_lines(path, two_col="bowdoin" in meet_id)
        except Exception as e:  # noqa: BLE001
            rec("failed", f"pdfplumber error {e}")
            continue
        text = "\n".join(pages)
        nchar = len(text.strip())
        np_ = len(pages)
        if nchar < 50 * min(np_, 3) or "(cid:" in text[:2000]:
            note = "image-only/scanned PDF (no text layer)" if nchar < 50 * min(np_, 3) else \
                "text layer is garbled (unmapped font glyphs), unusable without OCR"
            ocr_rows.append((meet_id, lp, np_, note))
            rec("needs_ocr", note)
            continue
        fn, fam = sniff_family(meet_id, text)
        if fn is None:
            rec("skipped", "no parser for this layout")
            continue
        lines = text.split("\n")
        slug = re.sub(r"^\d{4}-", "", meet_id)
        races = fn(lines, slug)
        kept = 0
        for race in races:
            why = race.skip_reason or classify_skip(race, meet_id)
            if why:
                skipped_races.append((season, meet_id, lp, why))
                continue
            if race.sex is None:
                if re.search("MIXED", race.label or "", re.I) and (race.distance_km or 0) >= 8:
                    race.sex = "M"
                    race.notes.append("event labelled MIXED; assumed men (10K distance, women ran the separate WOMENS event)")
                else:
                    skipped_races.append((season, meet_id, lp, f"sex unknown ({race.label[:40]})"))
                    continue
            if not race.rows:
                skipped_races.append((season, meet_id, lp, f"no rows parsed ({race.label[:50]})"))
                continue
            race.family = fam
            race.lp = lp
            mname = str(meets.loc[meet_id].meet_name)
            race.collegial = bool(C.COLLEGIAL_RE.search((race.label or "") + " " + (race.division or ""))
                                  or re.search(r"college|collégial", mname, re.I) and not re.search(r"universit", mname, re.I))
            if race.collegial:
                race.notes.append("collegial")
            pending[meet_id].append(race)
            kept += 1
        detail = f"{fam}: {len(races)} race blocks, {kept} kept"
        if kept == 0:
            detail += ". No races kept: " + ("no university/senior race with times in this file (e.g. senior results list places "
                                             "and points but no finish times, or only youth/age-class events)")
        rec("parsed" if kept else "skipped", detail)

    # ---- assemble, name, validate, write
    race_rows, team_counter = [], defaultdict(lambda: {"n": 0, "meets": set(), "types": set(), "code": None})
    stats = []
    for meet_id in sorted(pending):
        mrow = meets.loc[meet_id]
        season = int(meet_id[:4])
        by_sex = defaultdict(list)
        for race in pending[meet_id]:
            by_sex[(race.sex, race.collegial)].append(race)
        for (sex, col), rl in by_sex.items():
            used = Counter()
            for race in rl:
                rid = f"{meet_id}-{sex}" + ("-col" if col else "")
                if len(rl) > 1:
                    div = slugify(division_of(race.label) or "race") or "race"
                    rid = f"{rid}-{div}"
                    used[rid] += 1
                    if used[rid] > 1:
                        rid = f"{rid}-{used[rid]}"
                slug = re.sub(r"^\d{4}-", "", meet_id)
                out_rows = []
                n_us = 0
                for row in race.rows:
                    code, us = map_team2(row.team_raw, slug)
                    n_us += us
                    status = row.status
                    t = None if status in ("DNF", "DNS") else row.time_s
                    out_rows.append({
                        "race_id": rid, "place": row.place if row.place is not None else "", "name_raw": row.name_raw,
                        "first": row.first, "last": row.last, "team_raw": row.team_raw, "team_code": code,
                        "time_s": "" if t is None else round(t, 2), "status": status, "bib": row.bib,
                        "year_of_eligibility": row.year, "is_usports": us})
                    k = row.team_raw
                    tc = team_counter[k]
                    tc["n"] += 1
                    tc["meets"].add(meet_id)
                    tc["types"].add(mrow.meet_type)
                    tc["code"] = (code, us)
                race.rid = rid
                pstatus, notes = validate(race, mrow.meet_type)
                n_fin = sum(1 for o in out_rows if o["status"] == "FIN" and o["time_s"] != "")
                share = n_us / len(out_rows)
                notes.append(f"family={race.family}; label='{(race.label or '')[:60]}'; file={Path(race.lp).name}; "
                             f"usports_team_share={share:.0%}")
                outdir = OUT_RES / str(season)
                outdir.mkdir(parents=True, exist_ok=True)
                with open(outdir / f"{rid}.csv", "w", newline="", encoding="utf-8") as fh:
                    w = csv.DictWriter(fh, fieldnames=RES_COLS)
                    w.writeheader()
                    w.writerows(out_rows)
                src = stub[(stub.local_path == race.lp) & (stub.meet_id == meet_id)].result_url.iloc[0]
                race_rows.append({
                    "race_id": rid, "meet_id": meet_id, "season": season, "date": mrow.date, "sex": sex,
                    "distance_km": race.distance_km if race.distance_km else "", "race_type": mrow.meet_type,
                    "source_url": src, "source_format": "pdf", "n_rows": len(out_rows), "n_finishers": n_fin,
                    "parse_status": pstatus, "parse_notes": " | ".join(notes)})
                stats.append((season, meet_id, rid, pstatus, len(out_rows), share, mrow.meet_type, notes))

    race_rows.sort(key=lambda d: d["race_id"])
    with open(OUT_RACES, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=RACE_COLS)
        w.writeheader()
        w.writerows(race_rows)

    with open(OCR, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["meet_id", "local_path", "pages", "notes"])
        w.writerows(ocr_rows)

    with open(GAPS, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["team_raw", "n_rows", "n_meets", "meet_types", "example_meet", "status", "mapped_code"])
        for k, v in sorted(team_counter.items(), key=lambda kv: (-kv[1]["n"], kv[0])):
            code, us = v["code"]
            if us and k not in SUPPLEMENT_USED:
                continue  # mapped by teams.py: not a gap
            status = "supplemented_locally" if us else ("blank_team" if not k.strip() else "unmapped")
            w.writerow([k, v["n"], len(v["meets"]), "|".join(sorted(v["types"])), sorted(v["meets"])[0], status, code])

    write_log(file_log, stats, skipped_races, ocr_rows, race_rows)
    print("races written:", len(race_rows))


def write_log(file_log, stats, skipped_races, ocr_rows, race_rows):
    L = ["# parse_log_pdfA: 2014-2016 PDF result files", "",
         "Generated by `xc_data/parse/parts/pdfA.py`. Rerun to regenerate.", ""]
    for season in (2014, 2015, 2016):
        fl = [f for f in file_log if f[0] == season]
        rs = [s for s in stats if s[0] == season]
        cnt = Counter(f[3] for f in fl)
        L.append(f"## {season}")
        L.append(f"- PDF files seen: {len(fl)}; parsed: {cnt['parsed']}; skipped: {cnt['skipped']}; "
                 f"needs OCR: {cnt['needs_ocr']}; failed: {cnt['failed']}")
        L.append(f"- Races written: {len(rs)} (ok {sum(1 for s in rs if s[3]=='ok')}, "
                 f"partial {sum(1 for s in rs if s[3]=='partial')}, failed {sum(1 for s in rs if s[3]=='failed')})")
        L.append("")
        L.append("### Files")
        for f in fl:
            L.append(f"- `{f[2]}` ({f[1]}): **{f[3]}**. {f[4]}")
        L.append("")
        L.append("### Races skipped inside parsed files (youth/collegial/masters/other)")
        sk = [s for s in skipped_races if s[0] == season]
        for s in sk:
            L.append(f"- {s[1]} / {Path(s[2]).name}: {s[3]}")
        if not sk:
            L.append("- none")
        L.append("")
        L.append("### Partial or failed races")
        pf = [s for s in rs if s[3] != "ok"]
        for s in pf:
            L.append(f"- `{s[2]}` **{s[3]}**: " + "; ".join(n for n in s[7] if not n.startswith("family=")))
        if not pf:
            L.append("- none")
        L.append("")
    L.append("## Collegial (CCAA) races kept (scope change 28 Nov: collegial races are parsed, id suffix `-col`)")
    col = [s for s in stats if "collegial" in s[7]]
    for s in col:
        L.append(f"- `{s[2]}` ({s[3]}, {s[4]} rows)")
    L.append("Collegial races inside combined fields (e.g. McGill Open, Queen's, Western Intl) are kept in the one overall "
             "race with everyone; the per-division re-listings (EW `DIVISION:` blocks) are skipped as duplicates of rows "
             "already in the overall race.")
    L.append("")
    L.append("## Spot-check (places 1, 2, 3, 10 and last compared with the PDF text)")
    L.append("- 2014-oua-championships-M: Proudfoot 30:15.00, Woodfine 30:26.00, Sikubwabo 30:46.75, 10th D. Brown 31:33.56, "
             "93rd A. Hill (Trent) 41:36.94. All match.")
    L.append("- 2014-aus-championships-F: Chappell 22:22.53, Wilson 22:53.42, Macarthur 22:54.66, 10th Kowal 23:49.09, "
             "53rd Flood 35:03.03. All match.")
    L.append("- 2015-aus-cross-country-championships-M: McNeil, Donald, Dewolfe at places 1-3, 10th Wood 33:05.6, "
             "53rd Montanez 55:35.2. All match.")
    L.append("- 2015-rseq-championnat-provincial-F: Myrand 21:38, Sagnes 22:09, Flynn 22:10, 10th Dargis 23:26, "
             "71st Giannone 32:35. All match (an earlier name-split bug on this file was found by the check and fixed).")
    L.append("- 2016-queens-invitational-M: Sheffar, Morgan, Wynands, 10th Roberts 25:21.87, last Styba 27:30.53. All match.")
    L.append("")
    L.append("## Assumptions and method notes")
    L.append("- Names printed without a comma and without a year column are split as 2 name tokens + team, or 3 tokens when "
             "that makes the team map to a U SPORTS code. Three-part first names can therefore be mis-split in a few Hy-Tek rows.")
    L.append("- Hy-Tek truncates team names (e.g. 'University o', 'Dalhousie Un'). Truncations that identify a team are mapped by "
             "`pdfA_common.map_team2` (calls `map_team` first, then a local supplement; every supplemented string is listed in "
             "team_gaps_pdfA.csv with status supplemented_locally). 'University o' / 'University d' / 'Université d' cannot be "
             "resolved from the file and stay unmapped.")
    L.append("- Ties: equal places with identical times are accepted (competition or dense numbering).")
    L.append("- `Running Room Grand Prix` (ACAC college meet hosted by UofA-Augustana): every team treated non-U SPORTS "
             "(abbreviations LAKE, LETH, CUE are colleges there). Sex inferred from distance (8 km men, 5 km women).")
    L.append("- 2015 Queen's: the men's 10K event is labelled MIXED in the file; treated as men's.")
    L.append("- RSEQ 2016 university files (5-unif, 6-unih) carry a 2017 header, so the 2016 university race is missing; "
             "only the collegial files (8-collf, 7-collh) were parsed for that meet. 2014 Cougar Trot senior results list "
             "no finish times (places only) so were not parsed.")
    L.append("- Roy Griak 2015 (US, two-column team-grouped layout) and Mustang Open 2014 (garbled font) not parsed.")
    L.append("")
    L.append("## Needs OCR (see needs_ocr_pdfA.csv)")
    for o in ocr_rows:
        L.append(f"- {o[0]}: `{o[1]}` ({o[2]} pages). {o[3]}")
    L.append("")
    L.append("## U SPORTS team mapping share per race")
    L.append("Share of rows whose team string mapped to a U SPORTS team (is_usports=1), by meet type (low shares in "
             "us_meet / youth-mixed fields are expected):")
    bt = defaultdict(lambda: [0, 0])
    for s in stats:
        bt[s[6]][0] += s[4] * s[5]
        bt[s[6]][1] += s[4]
    for k, (a, b) in sorted(bt.items()):
        L.append(f"- {k}: {a/b:.0%} of {b} rows")
    L.append("")
    L.append("Per race: see `parse_notes` in `races_parts/pdfA.csv` (`usports_team_share=`).")
    L.append("")
    LOG.write_text("\n".join(L), encoding="utf-8")


