"""Part `pdfB`: the 2017-2019 result PDFs.

Run from repo root:  .venv/bin/python -I xc_data/parse/run.py --part pdfB
Writes:
  data/interim/results_parts/pdfB/<season>/<race_id>.csv
  data/meets/races_parts/pdfB.csv, parse_log_pdfB.md, team_gaps_pdfB.csv, needs_ocr_pdfB.csv
Idempotent: output directories for these files are rebuilt each run.
"""
from __future__ import annotations

import csv
import os
import re
import shutil
import sys
from collections import Counter, defaultdict
from pathlib import Path

import pdfplumber
import pandas as pd

from xc_data.parse.formats.pdf_layout_common import (COLLEGIAL_RE, COLLEGE_TEAM_RE, ROOT, TIME_RE, is_time, parse_time, tokens, split_name, YOUTH_RE, sex_from,  # noqa: E402
                         dist_from, resolve_team, expected_pace_ok, slug, STATUS_WORDS)
from xc_data.parse.formats import pdf_layout as fam  # noqa: E402
from xc_data.parse.route import NO_TEAM_TOKEN  # noqa: E402

PART = "pdfB"

SEASONS = {2017, 2018, 2019}
NO_TEAM_MAX_SEASON = 2026     # shared cap with the other parts; pdfB parses 2017-19 only, so a no-op
GRADE_WORDS = {"FR", "SO", "JR", "SR", "GR", "5Y"}


def unattached_out_of_name(x, season):
    """Finish-list rows where 'Unattached' closed the name cell ('Tanner Schwannecke Unattached' | 'JR'; 'Cailee
    Peterson Unattached' | '3:37 19:28'): the word is the team, never a surname (route.NO_TEAM_TOKEN, the rule of
    39b27c4). The cell after it held a grade (kept as the year) or split times (dropped)."""
    toks = (x.get("name") or "").split()
    team = (x.get("team") or "").strip()
    if season > NO_TEAM_MAX_SEASON or len(toks) < 3 or not NO_TEAM_TOKEN.match(toks[-1]):
        return x
    if not (team == "" or team in GRADE_WORDS or all(is_time(t) for t in team.split())):
        return x
    x = dict(x, name=" ".join(toks[:-1]), team=toks[-1])
    x.pop("first", None), x.pop("last", None)
    if team in GRADE_WORDS and not x.get("yr"):
        x["yr"] = team
    return x
MEETS = ROOT / "data" / "meets"
OUT_RES = ROOT / "data" / "interim" / "results_parts" / "pdfB"
import tempfile
from xc_data.parse.formats.pdf_pages import load_pages  # noqa: E402




def main():
    stub = pd.read_csv(ROOT / "data/meets/races_stub.csv")
    meets = pd.read_csv(ROOT / "data/meets/meets.csv").set_index("meet_id")
    files = stub[(stub.file_format == "pdf") & stub.season.isin(SEASONS)].reset_index(drop=True)

    for s in SEASONS:
        shutil.rmtree(OUT_RES / str(s), ignore_errors=True)
        (OUT_RES / str(s)).mkdir(parents=True, exist_ok=True)

    log = defaultdict(lambda: defaultdict(list))   # season -> key -> list of strings
    race_rows = []
    gap_counter = Counter()
    gap_info = {}
    ocr = []
    allraces = []        # for validation after id assignment

    # group files per meet (some meets have several files)
    for fr in files.itertuples():
        season = int(fr.season)
        L = log[season]
        L["seen"].append(f"{fr.meet_id} :: {os.path.basename(fr.local_path)}")
        path = ROOT / fr.local_path
        if not path.exists():
            L["skipped"].append(f"{fr.meet_id} ({os.path.basename(fr.local_path)}): file missing")
            continue
        plain, lay = load_pages(path)
        nchars = sum(len(p.strip()) for p in plain[:3])
        if nchars < 50 * min(3, len(plain)):
            ocr.append(dict(meet_id=fr.meet_id, local_path=fr.local_path, pages=len(plain),
                            notes="image-only PDF (almost no extractable text)"))
            L["ocr"].append(f"{fr.meet_id} ({os.path.basename(fr.local_path)}, {len(plain)} pages)")
            continue
        meet = meets.loc[fr.meet_id]
        try:
            result = fam.parse_file(fr.meet_id, os.path.basename(fr.local_path), plain, lay)
        except Exception as e:  # keep going, log
            import traceback
            L["failed"].append(f"{fr.meet_id} ({os.path.basename(fr.local_path)}): parser exception {e!r}")
            traceback.print_exc()
            continue
        family, races, skipped = result
        L["parsed_files"].append(f"{fr.meet_id} :: {os.path.basename(fr.local_path)} [{family}]")
        for s in skipped:
            L["skipped_races"].append(f"{fr.meet_id}: {s}")
        if not races:
            L["skipped"].append(f"{fr.meet_id} ({os.path.basename(fr.local_path)}) [{family}]: no university/open races kept")
        for r in races:
            r["file_text"] = "\n".join(plain)
            r.update(meet_id=fr.meet_id, season=season, date=str(fr.date), url=fr.result_url, family=family,
                     race_type=meet["meet_type"], file=os.path.basename(fr.local_path))
            allraces.append(r)

    # ---------------- collegial flag (title/section says so, or most team strings are colleges)
    for r in allraces:
        t = r["title"] + " " + (r.get("division") or "")
        teams = [x.get("team") or "" for x in r["rows"]]
        share = sum(1 for x in teams if COLLEGE_TEAM_RE.search(x)) / max(1, len(teams))
        r["collegial"] = bool(COLLEGIAL_RE.search(t)) or share >= 0.9
        if r["collegial"]:
            r.setdefault("notes", []).append("collegial")
    # ---------------- assign race ids
    by_key = defaultdict(list)
    for r in allraces:
        by_key[(r["meet_id"], r["sex"], r["collegial"])].append(r)
    for (mid, sx, col), rs in by_key.items():
        sfx = "-col" if col else ""
        if sx is None:
            for r in rs:
                r["race_id"] = f"{mid}-X{sfx}"
            continue
        if len(rs) == 1:
            rs[0]["race_id"] = f"{mid}-{sx}{sfx}"
        else:
            seen = Counter()
            for r in rs:
                d = division_label(r)
                seen[d] += 1
                r["race_id"] = f"{mid}-{sx}{sfx}-{d}" + (f"-{seen[d]}" if seen[d] > 1 else "")

    # ---------------- resolve squished names using names seen elsewhere
    lk = build_name_lookup(allraces)
    for r in allraces:
        unres = 0
        for x in r["rows"]:
            if x.get("squished"):
                hit = lk.get(re.sub(r"[^a-z]", "", x["name"].lower()))
                if hit:
                    x["first"], x["last"] = hit
                else:
                    x["first"], x["last"] = "", x["name"].title()
                    unres += 1
        if any(x.get("squished") for x in r["rows"]):
            r.setdefault("notes", []).append(f"squished names: {unres} could not be split into first/last")
    # ---------------- finalise, validate, write
    for r in allraces:
        finalize(r, race_rows, gap_counter, gap_info, log[r["season"]])

    # ---------------- outputs
    cols = ["race_id", "meet_id", "season", "date", "sex", "distance_km", "race_type", "source_url",
            "source_format", "n_rows", "n_finishers", "parse_status", "parse_notes"]
    race_rows.sort(key=lambda x: x["race_id"])
    with open(MEETS / "races_parts" / "pdfB.csv", "w", newline="") as f:
        w = csv.DictWriter(f, cols)
        w.writeheader()
        w.writerows(race_rows)
    with open(MEETS / "needs_ocr_pdfB.csv", "w", newline="") as f:
        w = csv.DictWriter(f, ["meet_id", "local_path", "pages", "notes"])
        w.writeheader()
        w.writerows(ocr)
    with open(MEETS / "team_gaps_pdfB.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["team_raw", "n_rows", "resolved_by", "resolved_code", "example_meet", "note"])
        for (raw, how, code), n in sorted(gap_counter.items(), key=lambda kv: -kv[1]):
            w.writerow([raw, n, how, code, gap_info[(raw, how, code)], ""])
    write_log(log, race_rows, ocr, gap_counter)
    print("races written:", Counter((r["season"], r["parse_status"]) for r in race_rows))


def division_label(r):
    d = (r.get("division") or "").strip()
    if not d:
        t = re.sub(r"(?i)\b(event|[ée]preuve)\s*#?\s*\d+", " ", r["title"])
        t = re.sub(r"(?i)\b(men'?s?|women'?s?|womens|mens|hommes|femmes|run|cc|race|m[ée]lang[ée]|mixed|meter|results?|overall)\b", " ", t)
        t = re.sub(r"(?i)\b\d+(\.\d+)?\s*(km|k|m|mile)?\b", " ", t)
        d = t
    d = slug(d)
    if not d:
        d = f"{r['dist_km']:g}k" if r.get("dist_km") else "race"
    return d


def build_name_lookup(allraces):
    lk = {}
    for r in allraces:
        for x in r["rows"]:
            if x.get("squished"):
                continue
            f, l = (x.get("first"), x.get("last"))
            if f is None and l is None:
                f, l = split_name(x["name"])
            if f and l:
                for k in (re.sub(r"[^a-z]", "", (f + l).lower()),):
                    lk.setdefault(k, (f, l))
    return lk


def finalize(r, race_rows, gap_counter, gap_info, L):
    rid = r["race_id"]
    rows = r["rows"]
    notes = list(r.get("notes", []))
    slugm = r["meet_id"][5:]
    if "intrasquad" in slugm and "western" in slugm:
        slugm = "western-intrasquad"
    out = []
    # ties: rows without a place inherit previous finisher place
    last = None
    rows = [unattached_out_of_name(x, int(rid[:4])) for x in rows]
    for x in rows:
        st = x.get("status") or ("FIN" if x.get("time_s") is not None else "DNF")
        if x.get("place") is None and st == "FIN" and x.get("time_s") is not None and last is not None:
            x["place"] = last
            x["_tie"] = True
        if st == "FIN" and x.get("place") is not None:
            last = x["place"]
        first, lastn = (x.get("first"), x.get("last"))
        if first is None and lastn is None:
            first, lastn = split_name(x["name"])
        team = (x.get("team") or "").strip()
        code, us, how = resolve_team(team, slugm) if team else ("", 0, "none")
        if how != "map_team" and (team or True):
            if team:
                gap_counter[(team, how, code if how in ("prefix", "variant") else "")] += 1
                gap_info.setdefault((team, how, code if how in ("prefix", "variant") else ""), r["meet_id"])
        out.append(dict(race_id=rid, place=x.get("place"), name_raw=x["name"], first=first, last=lastn,
                        team_raw=team, team_code=code, time_s=x.get("time_s"), status=st,
                        bib=x.get("bib") or "", year_of_eligibility=x.get("yr") or "", is_usports=int(us), _tie=x.get("_tie")))
    # sort: places ascending, unplaced at end
    out.sort(key=lambda d: (d["place"] is None, d["place"] if d["place"] is not None else 0))
    fin = [d for d in out if d["status"] == "FIN"]
    status = "ok"
    # --- checks
    if not out:
        status = "failed"
        notes.append("no rows parsed")
    else:
        places = [d["place"] for d in fin if d["place"] is not None]
        if places:
            mx = max(places)
            cnt = Counter(places)
            # tie-aware: place p is expected when exactly p-1 finishers rank ahead of it
            missing, ahead = [], 0
            for p_ in sorted(cnt):
                if p_ != ahead + 1:
                    missing.append(p_)
                ahead += cnt[p_]
            if missing:
                status = "partial"
                notes.append(f"place sequence breaks at {len(missing)} places (e.g. {missing[:8]}; max place {mx}, {len(places)} placed finishers)")
            ties = sum(1 for d in fin if d.get("_tie"))
            if ties:
                notes.append(f"{ties} unnumbered tie rows given the previous place")
        else:
            status = "partial"
            notes.append("no numeric places")
        # time monotonic
        tprev = None
        bad = 0
        for d in fin:
            if d["time_s"] is None:
                continue
            if tprev is not None and d["time_s"] < tprev - 1e-6:
                bad += 1
            tprev = d["time_s"]
        if bad:
            status = "partial"
            notes.append(f"times decrease with place at {bad} rows")
        # winner plausibility
        if fin and fin[0]["time_s"] is not None:
            ok = expected_pace_ok(r.get("dist_km"), fin[0]["time_s"])
            if ok is False:
                status = "partial"
                notes.append(f"winner time {fin[0]['time_s']:.1f}s implausible for {r.get('dist_km')} km")
        if r.get("dist_km") is None:
            notes.append("distance not found in file")
        # completeness: highest printed place and any "N finishers" line in the file
        if places:
            n_pl = len(places)
            if n_pl < max(places) - sum(cnt[k] - 1 for k in cnt):
                pass
            mf = [int(x) for x in re.findall(r"(\d{2,4})\s+(?:finishers|runners finished|participants)", r.get("file_text", ""), re.I)]
            if mf and n_pl not in mf and not any(abs(n_pl - x) <= 0 for x in mf):
                close = [x for x in mf if x > n_pl]
                if close and r["meet_id"] and len(fin) < max(close) and max(close) <= 3 * len(fin):
                    notes.append(f"COMPLETENESS: file mentions {max(close)} finishers, parsed {len(fin)}")
                    status = "partial"
            if len(fin) < max(places) - (len(fin) - len(set(places))):
                notes.append(f"COMPLETENESS: {len(fin)} finishers parsed but highest place printed {max(places)}")
                status = "partial"
        # duplicates
        keyc = Counter((d["name_raw"].lower(), d["team_raw"].lower()) for d in out)
        dups = [k for k, v in keyc.items() if v > 1]
        if dups:
            status = "partial"
            notes.append(f"{len(dups)} duplicate name+team (e.g. {dups[0][0]})")
        # mapping share
        n_team = sum(1 for d in out if d["team_raw"])
        n_us = sum(1 for d in out if d["is_usports"])
        notes.append(f"is_usports {n_us}/{len(out)}")
        if not fin:
            status = "failed"
            notes.append("no finishers")
        elif all(d["time_s"] is None for d in fin):
            status = "partial"
            notes.append("no finish times in source (places only)")
        if n_us == 0 and out and not r.get("collegial") and r["race_type"] == "us_meet":
            status = "skipped"
            notes.append("no U SPORTS athletes in race (all team strings non-U SPORTS); results not written")
        elif n_us == 0 and out:
            notes.append("WARNING: no team string mapped to U SPORTS by map_team; likely mapping gap (see team_gaps_pdfB.csv)")
    for d in out:
        d.pop("_tie", None)
    df = pd.DataFrame(out, columns=["race_id", "place", "name_raw", "first", "last", "team_raw", "team_code",
                                    "time_s", "status", "bib", "year_of_eligibility", "is_usports"])
    if len(df) and status != "skipped":
        df["place"] = df["place"].astype("Int64")
        df.to_csv(OUT_RES / str(r["season"]) / f"{rid}.csv", index=False)
    race_rows.append(dict(race_id=rid, meet_id=r["meet_id"], season=r["season"], date=r["date"], sex=r["sex"] or "",
                          distance_km=r.get("dist_km") if r.get("dist_km") is not None else "",
                          race_type=r["race_type"], source_url=r["url"], source_format="pdf",
                          n_rows=len(out), n_finishers=len(fin), parse_status=status,
                          parse_notes="; ".join(notes + [f"family={r['family']}"])))
    if status == "skipped":
        L["skipped_races"].append(f"{rid}: no U SPORTS athletes among {len(out)} rows")
    if status in ("partial", "failed"):
        L["problem"].append(f"{rid} [{status}]: " + "; ".join(notes))
    if r["sex"] is None:
        L["problem"].append(f"{rid}: sex undetermined")


def write_log(log, race_rows, ocr, gap_counter):
    lines = ["# parse_log_pdfB: 2017-2019 PDF result files", "",
             "Generated by `xc_data/parse/parts/pdfB.py` (rerun reproduces this file).", ""]
    for s in sorted(SEASONS):
        L = log[s]
        rr = [r for r in race_rows if r["season"] == s]
        c = Counter(r["parse_status"] for r in rr)
        lines += [f"## {s}", "",
                  f"- Files seen: {len(L['seen'])}; files parsed: {len(L['parsed_files'])}; "
                  f"files needing OCR: {len(L['ocr'])}; files with no race kept/failed: {len(L['skipped']) + len(L['failed'])}",
                  f"- Races written: {len(rr)} ({dict(c)})", ""]
        for title, key in [("Files parsed", "parsed_files"), ("Files skipped / nothing kept", "skipped"),
                           ("Parser failures", "failed"), ("Needs OCR (see needs_ocr_pdfB.csv)", "ocr"),
                           ("Partial / failed races", "problem"), ("Races skipped inside parsed files", "skipped_races")]:
            if L[key]:
                lines.append(f"### {title}")
                lines += [f"- {x}" for x in L[key]]
                lines.append("")
    lines += ["## Collegial races parsed (scope change: kept, suffix -col when separate)", ""]
    lines += [f"- {r['race_id']} ({r['n_rows']} rows, {r['parse_status']})" for r in race_rows if "collegial" in r["parse_notes"]]
    lines += ["", "Youth/age-class (benjamin, cadet, juvenile, pee wee...), junior, masters and civil races remain skipped; each is listed under 'Races skipped inside parsed files'.", ""]
    lines += ["## Team mapping", ""]
    tot = sum(gap_counter.values())
    lines.append(f"Distinct team strings not resolved by `map_team` (incl. prefix-resolved): {len(gap_counter)}, covering {tot} rows. See team_gaps_pdfB.csv.")
    tot = us = 0
    for f_ in OUT_RES.rglob("*.csv"):
        d_ = pd.read_csv(f_, usecols=["is_usports", "team_raw"])
        tot += len(d_)
        us += int(d_.is_usports.sum())
    lines.append(f"Rows written: {tot}; rows with is_usports=1: {us} ({100 * us / max(1, tot):.1f}%). Unmapped strings are mostly NCAA/NAIA/club teams; the real gaps are listed in team_gaps_pdfB.csv (resolved_by = none) and include Canadian short forms such as 'U of M', 'UofC', 'UofS', 'University o' (truncated), 'Una'. Rows resolved by variant/prefix rules inside the parser (not by map_team) are marked in team_gaps_pdfB.csv and still carry is_usports=1.")
    lines.append("")
    lines.append("## Spot checks (parsed CSV vs PDF text)")
    lines.append("")
    from xc_data.parse.parts import pdfB_spotchecks
    lines += pdfB_spotchecks.run(OUT_RES, load_pages, ROOT / "data" / "raw" / "results")
    lines.append("")
    (MEETS / "parse_log_pdfB.md").write_text("\n".join(lines))


