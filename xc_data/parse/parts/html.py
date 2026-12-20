"""Part `html`: every 2014-2019 html/txt result file in data/meets/races_stub.csv.

The 2010-2013 rows of the stub belong to part `backfill` (xc_data/parse/parts/backfill.py), which has
its own html families and spot checks. This part skips them: its 2010-13 output would be a second, weaker copy of
31 backfill races under the same race_ids (e.g. it glues the women's race onto 2012 Don Mills men).

Run from the repo root:
    .venv/bin/python -I xc_data/parse/run.py --part html

Writes (only these):
    data/interim/results_parts/html/<season>/<race_id>.csv
    data/meets/races_parts/html.csv
    data/meets/parse_log_html.md
    data/meets/team_gaps_html.csv
Idempotent: outputs are rebuilt from data/raw each run.
"""
from __future__ import annotations

import collections
import re
import shutil
import sys
from pathlib import Path

import pandas as pd
from bs4 import BeautifulSoup

from xc_data.parse.formats import html_common as C
from xc_data.parse.formats import html_tables as T
from xc_data.parse.formats import text_lines as X
from xc_data.parse.formats.html_common import Race, ROOT, COLS, SKIP_TITLE, slug, read_text
from xc_data.parse.formats.html_pages import FileOut, parse_file

PART = "html"

OUT_RES = ROOT / "data/interim/results_parts/html"
OUT_RACES = ROOT / "data/meets/races_parts/html.csv"
OUT_LOG = ROOT / "data/meets/parse_log_html.md"
OUT_GAPS = ROOT / "data/meets/team_gaps_html.csv"

SEASONS = range(2014, 2020)   # 2010-13 html pages: part backfill
MIN_USPORTS = 3        # teamed races with fewer U SPORTS athletes are dropped (nothing to rate)


NO_TEAM_SOURCES = {"2016-aus-league-meet-1-acadia-xc"}



# US meets where Canadian-sounding names are really US colleges (Carleton College MN, St. Thomas MN,
# Concordia-Moorhead, Western Washington/Michigan ...). Those aliases are NOT counted as U SPORTS there.
AMBIG_ALL = {"CONCORDIA", "WESTERN", "ST THOMAS", "STU", "ST MARY S", "ST MARY", "SAINT MARY S", "SAINT MARYS", "ST MARYS", "SMU", "STMU"}
AMBIG_MIDWEST_PNW = AMBIG_ALL | {"CARLETON", "CARLETON UNIVERSITY", "OTTAWA", "QUEENS", "QUEEN S", "MEMORIAL"}
EAST_MEETS = ("hamilton-college", "geneseo", "princeton", "buffalo", "canisius", "paul-short", "purple-valley",
              "loyola", "hoffman", "emu", "yellow-jacket", "ron-pynn")


def us_ambiguity(meet_id):
    return AMBIG_ALL if any(k in meet_id for k in EAST_MEETS) else AMBIG_MIDWEST_PNW






def pick_division(title):
    t = title.lower()
    for k in ("gold", "brown", "white", "open", "invite", "varsity", "college"):
        if k in t:
            return k
    return ""


def keep_by_title(race, default_sex=None):
    """Return (keep, reason)."""
    t = race.title
    tt = re.sub(r"\bUniversity/Collegiate\b", "", t, flags=re.I)
    if SKIP_TITLE.search(tt) and not re.search(r"\buni\b|universit", tt, re.I):
        return False, f"youth/HS/masters/alumni title: {t[:60]!r}"
    if re.search(r"\b(boys?|girls?)\b", tt, re.I) and not re.search(r"\buni\b", tt, re.I):
        return False, f"boys/girls (youth) title: {t[:60]!r}"
    if race.dist is not None and race.dist < 3.9:
        return False, f"distance {race.dist} km too short for senior XC: {t[:60]!r}"
    return True, ""


def rows_to_df(race_id, rows):
    df = pd.DataFrame(rows)
    df.insert(0, "race_id", race_id)
    for c in COLS:
        if c not in df:
            df[c] = ""
    return df[COLS]


def validate(race, notes):
    """Return (status, notes list). Checks places, time order, winner plausibility, duplicates."""
    rows = race.rows
    fin = [r for r in rows if r["status"] == "FIN" and r["time_s"] is not None]
    st = "ok"
    n = len(rows)
    if not fin:
        return "failed", notes + ["no finishers with times"]
    placed = [r for r in fin if r["place"] is not None]
    places = [r["place"] for r in placed]
    # places 1..n (ties in the source explain the following gap)
    if places:
        cnt = collections.Counter(places)
        explained = set()
        for p_, c_ in cnt.items():
            if c_ > 1:
                explained.update(range(p_ + 1, p_ + c_))
        exp = set(range(1, max(places) + 1))
        missing = sorted(exp - set(places) - explained)
        tied = sorted(p_ for p_, c_ in cnt.items() if c_ > 1)
        if explained & (exp - set(places)):
            notes.append(f"{len(tied)} tied place numbers in source (e.g. {tied[:3]}), following places skipped as usual for ties")
        extra_dup = [p_ for p_ in tied if len({r['time_s'] for r in placed if r['place'] == p_}) > 1]
        if missing:
            st = "partial"
            notes.append(f"place gaps: {len(missing)} missing in 1..{max(places)} (first {missing[:5]})")
        if extra_dup:
            st = "partial"
            notes.append(f"{len(extra_dup)} duplicate place numbers with different times (first {extra_dup[:3]})")
    # times non-decreasing by place
    seq = sorted(placed, key=lambda r: r["place"])
    bad = sum(1 for a, b in zip(seq, seq[1:]) if b["time_s"] < a["time_s"] - 0.05)
    if bad:
        st = "partial"
        notes.append(f"{bad} places where time decreases with place")
    # winner plausibility
    win = min(r["time_s"] for r in fin)
    d = race.dist
    sex = race.sex
    if d:
        pace = win / d
        lo, hi = (150, 290) if sex == "M" else (165, 330)
        if not (lo <= pace <= hi):
            st = "partial"
            notes.append(f"winner time {win:.1f}s for {d} km implausible ({pace:.0f} s/km)")
    else:
        lo, hi = (14 * 60, 36 * 60)
        if not (lo <= win <= hi):
            st = "partial"
            notes.append(f"winner time {win:.1f}s outside 14-36 min with unknown distance")
    # name checks
    nameless = [r for r in rows if not (r["first"] or "").strip() or not (r["last"] or "").strip()]
    if nameless:
        st = "partial" if len(nameless) < len(rows) else "failed"
        notes.append(f"{len(nameless)} rows with missing first or last name")
    keys = collections.Counter((C.normalise_team(r["first"]), C.normalise_team(r["last"])) for r in rows
                               if (r["first"] or "").strip() and (r["last"] or "").strip())
    dups = [k for k, c in keys.items() if c > 1]
    if dups:
        st = "partial" if st == "ok" else st
        notes.append(f"{len(dups)} duplicate first+last in race (first {dups[:2]}); kept both rows, source lists them twice "
                     f"(different times/bibs, probably different people with the same name)")
    # time range
    out = [r for r in fin if r["time_s"] < 600 or r["time_s"] > 4000]
    if out:
        st = "partial" if st == "ok" else st
        notes.append(f"{len(out)} times outside 600-4000 s (first {out[0]['time_s']})")
    return st, notes






# ------------------------------------------------------------------ main
def main():
    stub = pd.read_csv(ROOT / "data/meets/races_stub.csv")
    meets = pd.read_csv(ROOT / "data/meets/meets.csv").set_index("meet_id")
    h = stub[stub.file_format.isin(["html", "txt"]) & stub.season.isin(SEASONS)].reset_index(drop=True)
    if OUT_RES.exists():
        shutil.rmtree(OUT_RES)
    OUT_RES.mkdir(parents=True, exist_ok=True)

    file_log = []        # dicts per stub row
    pending = collections.defaultdict(list)    # meet_id -> list of (Race, file row)
    for _, r in h.iterrows():
        mt = meets.loc[r.meet_id, "meet_type"] if r.meet_id in meets.index else ""
        try:
            fo = parse_file(r, mt)
        except Exception as e:      # keep going; record the failure
            fo = FileOut("failed", f"exception {type(e).__name__}: {e}")
        file_log.append(dict(season=r.season, meet_id=r.meet_id, local_path=r.local_path, status=fo.status,
                             reason=fo.reason, kind=fo.kind, n_races_found=len(fo.races), races_kept=0,
                             skipped_races=[]))
        for rc in fo.races:
            rc.src = r.local_path
            pending[r.meet_id].append((rc, len(file_log) - 1, r))

    race_rows, team_counter, usteam_counter = [], collections.Counter(), collections.Counter()
    partial_failed = []
    skipped_races = []
    for mid, items in pending.items():
        mt = meets.loc[mid, "meet_type"] if mid in meets.index else ""
        date = meets.loc[mid, "date"] if mid in meets.index else ""
        ambig = us_ambiguity(mid) if mt == "us_meet" else set()
        kept = []
        for rc, fi, r in items:
            fl = file_log[fi]
            # sex fallback
            if rc.sex is None:
                rc.sex = {"M": "M", "F": "F"}.get(str(r.sexes_guess))
            # US ambiguity: strip false U SPORTS matches
            if ambig:
                for x in rc.rows:
                    if x["is_usports"] and C.normalise_team(x["team_raw"]) in ambig:
                        x["is_usports"], x["team_code"] = 0, ""
            ok, why = keep_by_title(rc)
            has_team = mid not in NO_TEAM_SOURCES and not any("no team column" in n or "no team" in n for n in rc.notes)
            n_us = sum(x["is_usports"] for x in rc.rows)
            if rc.sex not in ("M", "F"):
                ok, why = False, f"could not determine sex: {rc.title[:60]!r}"
            if ok and mt == "other" and base_is_bc(r.local_path):
                divs = getattr(rc, "src_divs", set())
                if not any(re.search(r"SR|SEN", d) for d in divs):
                    ok, why = False, "BC provincial race with no senior division (age-class/youth)"
            teamed = [x for x in rc.rows if x["team_raw"]]
            n_col = sum(1 for x in teamed if C.COLLEGE_TEAM.search(x["team_raw"]) and not x["is_usports"])
            rc.collegial = bool(C.COLLEGIAL_TITLE.search(rc.title)) or (
                mt != "us_meet" and len(teamed) > 0 and n_col >= max(3, 0.5 * len(teamed)))
            if ok and has_team and n_us < MIN_USPORTS and not (rc.collegial and (n_col >= MIN_USPORTS or C.COLLEGIAL_TITLE.search(rc.title))):
                ok, why = False, f"only {n_us} U SPORTS athletes (need {MIN_USPORTS}); nothing to rate"
            if not ok:
                fl["skipped_races"].append(f"{rc.title[:70]!r} ({len(rc.rows)} rows): {why}")
                skipped_races.append((mid, rc.title, why))
                continue
            if not has_team and mt == "nationals":
                for x in rc.rows:
                    x["is_usports"] = 1
                rc.notes.append("no team column in source: is_usports=1 for all because Nationals entries are U SPORTS athletes; "
                                "team_code blank (fill from the PDF copy of this race when merging)")
            elif not has_team:
                rc.notes.append("no team info: U SPORTS status unknown, is_usports=0 for all; infer from other meets by name")
            kept.append((rc, fi, r, has_team))
        # race ids
        by_sex = collections.defaultdict(list)
        for k in kept:
            by_sex[k[0].sex].append(k)
        for sx, lst in by_sex.items():
            has_uni = any(not getattr(q[0], "collegial", False) for q in lst)
            for idx, (rc, fi, r, has_team) in enumerate(lst):
                rid = f"{mid}-{sx}"
                if getattr(rc, "collegial", False) and has_uni:
                    rid = f"{mid}-{sx}-col"
                elif len(lst) > 1:
                    dv = slug(pick_division(rc.title)) or (f"{rc.dist:g}k" if rc.dist else str(idx + 1))
                    rid = f"{mid}-{sx}-{dv}"
                    if rid in {x["race_id"] for x in race_rows}:
                        rid = f"{rid}-{idx + 1}"
                notes = list(rc.notes)
                if getattr(rc, "collegial", False):
                    notes.insert(0, "collegial (CCAA/college) race; league tagging at merge from team_raw")
                if rc.dist is None:
                    notes.append("distance not stated in source")
                status, notes = validate(rc, notes)
                # fill places for rows missing them is NOT done; DNF rows keep blank place
                n_us = sum(x["is_usports"] for x in rc.rows)
                n_fin = sum(1 for x in rc.rows if x["status"] == "FIN" and x["time_s"] is not None)
                mapped = n_us / max(1, sum(1 for x in rc.rows if x["team_raw"]))
                if has_team:
                    notes.append(f"{n_us} of {len(rc.rows)} rows mapped to U SPORTS teams "
                                 f"({100 * mapped:.0f}% of rows with a team string)")
                else:
                    status = "partial" if status == "ok" else status
                df = rows_to_df(rid, rc.rows)
                outdir = OUT_RES / str(r.season)
                outdir.mkdir(parents=True, exist_ok=True)
                df.to_csv(outdir / f"{rid}.csv", index=False)
                srcfmt = "txt" if str(r.local_path).endswith(".txt") else "html"
                race_rows.append(dict(
                    race_id=rid, meet_id=mid, season=r.season, date=date, sex=sx,
                    distance_km=rc.dist if rc.dist is not None else "", race_type=mt,
                    source_url=r.result_url, source_format=srcfmt, n_rows=len(rc.rows), n_finishers=n_fin,
                    parse_status=status, parse_notes="; ".join(notes + [f"source: {Path(r.local_path).name}", f"title: {rc.title[:80]}"])))
                file_log[fi]["races_kept"] += 1
                if status != "ok":
                    partial_failed.append((rid, status, notes))
                for x in rc.rows:
                    if x["team_raw"]:
                        if x["is_usports"]:
                            usteam_counter[(mt, x["team_raw"], x["team_code"])] += 1
                        else:
                            team_counter[(mt, x["team_raw"])] += 1

    races_df = pd.DataFrame(race_rows)
    cols = ["race_id", "meet_id", "season", "date", "sex", "distance_km", "race_type", "source_url", "source_format",
            "n_rows", "n_finishers", "parse_status", "parse_notes"]
    OUT_RACES.parent.mkdir(parents=True, exist_ok=True)
    (races_df[cols] if len(races_df) else pd.DataFrame(columns=cols)).sort_values("race_id").to_csv(OUT_RACES, index=False)

    # team gaps: unmapped team strings in Canadian-looking meets (non-US), most frequent first
    gaps = [dict(meet_type=k[0], team_raw=k[1], n_rows=v) for k, v in team_counter.items() if k[0] != "us_meet"]
    gaps_df = pd.DataFrame(gaps, columns=["meet_type", "team_raw", "n_rows"])
    gaps_df = gaps_df.groupby("team_raw", as_index=False).agg(n_rows=("n_rows", "sum"), meet_types=("meet_type", lambda s: "|".join(sorted(set(s)))))
    gaps_df["note"] = ""
    gaps_df.sort_values("n_rows", ascending=False).to_csv(OUT_GAPS, index=False)

    write_log(file_log, races_df, partial_failed, skipped_races, usteam_counter)
    print(f"{len(races_df)} races written; {len(file_log)} files; "
          f"status {races_df.parse_status.value_counts().to_dict() if len(races_df) else {}}")


def base_is_bc(p):
    return "BCXC" in str(p)


SPOT_CHECK = """## Spot-check (places 1, 2, 3, 10 and last vs the source file)

| race | source | checked | result |
|---|---|---|---|
| 2015-cis-xc-championships-F (Nationals) | cis15wt.htm table | 1 Inglis 19:49.9, 2 Stafford 20:09.7, 3 Smith 20:25.4, 10 Yee 20:50.3, last Ellis-Durity 28:05.3 | times and names match. Last runner is derived place 144 but printed overall place 126: 18 runners (incomplete teams / non-scorers) have no printed place |
| 2018-u-sports-championships-M (Nationals) | usxc18mt.htm table | 1 Black 31:13.0, 2 Desgagnes 31:13.6, 3 Pennock 31:16.2, 10 Daniel 31:36.7, last Cassan 39:27.7 | all match, last printed place 158 equals derived 158 |
| 2016-oua-championship-M (OUA champs, Trackie stacked text) | Trackie page text | 1 Bellemore 30:35.8, 2 Tree 30:43.2, 3 Sheffar 30:48.5, 10 Wynands 31:12.2, 101 Luciani 41:36.8 | all match |
| 2017-oua-xc-championships-F (OUA champs, RaceDay) | OUACross.html table 3 | 1 MacDougall 27:19.5, 2 Popadich 27:22.8, 3 Gollish 27:36.3, 10 Steer 28:35.2, 96 Lee 48:09.5 | all match |
| 2015-udem-invitational-M (AUS invitational, HY-TEK text) | Trackie page text | 1 Donald 25:55.10, 2 Cyr 26:04.60, 3 Dewolfe 26:18.70, 10 Johnston 26:49.50, 68 Doucette 47:16.40 | all match. Two 'Unknown' rows (bib-less, places 61 and 65 duplicated real runners) were dropped |
| 2017-usports-cross-country-championship-F (Nationals, Startline) | 2017USPORTSXCWomen.html | 1 Gollish 27:37, 2 Sumner 27:46, 3 MacDougall 27:51, last Johnson 35:36 (gun time, whole seconds) | names, order and field size (151) match the page header |
"""


def write_log(file_log, races_df, partial_failed, skipped_races, usteam_counter):
    L = ["# html/txt parse log", "",
         "Generated by `xc_data/parse/parts/html.py`. Every html/txt row of `data/meets/races_stub.csv` is listed below.", ""]
    fl = pd.DataFrame(file_log)
    L += ["## Totals", "", "| season | files seen | files parsed | files skipped/failed | races written | ok | partial | failed |",
          "|---|---|---|---|---|---|---|---|"]
    for s, g in fl.groupby("season"):
        rr = races_df[races_df.season == s] if len(races_df) else races_df
        c = rr.parse_status.value_counts().to_dict() if len(rr) else {}
        L.append(f"| {s} | {len(g)} | {(g.status == 'parsed').sum()} | {(g.status != 'parsed').sum()} | {len(rr)} | "
                 f"{c.get('ok', 0)} | {c.get('partial', 0)} | {c.get('failed', 0)} |")
    c = races_df.parse_status.value_counts().to_dict() if len(races_df) else {}
    L.append(f"| all | {len(fl)} | {(fl.status == 'parsed').sum()} | {(fl.status != 'parsed').sum()} | {len(races_df)} | "
             f"{c.get('ok', 0)} | {c.get('partial', 0)} | {c.get('failed', 0)} |")
    L.append("")
    L += ["`files parsed` counts files from which at least one race was extracted (a parsed file can still yield "
          "zero kept races: see its skipped-race notes).", ""]
    for s, g in fl.groupby("season"):
        L += [f"## {s}", ""]
        for _, x in g.iterrows():
            nm = Path(x.local_path).name
            if x.status == "parsed":
                L.append(f"- PARSED `{nm}` ({x.meet_id}) [{x.kind}]: {x.n_races_found} races found, {x.races_kept} kept")
                for sk in x.skipped_races:
                    L.append(f"    - skipped race: {sk}")
            else:
                L.append(f"- {x.status.upper()} `{nm}` ({x.meet_id}): {x.reason}")
        L.append("")
    L += ["## Partial / failed races", ""]
    if partial_failed:
        for rid, st, notes in partial_failed:
            L.append(f"- `{rid}` **{st}**: " + "; ".join(n for n in notes if not n.startswith(('places derived', 'divisions:'))))
    else:
        L.append("(none)")
    L.append("")
    L += ["## Team mapping share (kept races)", ""]
    if len(races_df):
        tot = races_df.n_rows.sum()
        L.append(f"- rows in kept races: {tot}")
    L.append("- see `team_gaps_html.csv` for unmapped team strings in Canadian meets, and the per-race notes in "
             "`races_parts/html.csv` for the mapped share of each race.")
    L.append("")
    L.append(SPOT_CHECK)
    L.append("""## Collegial (CCAA) scope change
Collegial races are no longer skipped (title words collegial/cegep/CCAA no longer in the skip list) and a race with
at least 3 college-team rows is kept even with under 3 U SPORTS athletes. `-col` is added to the race_id when a meet
also has a university race for that sex, and the note 'collegial' goes in parse_notes. Result: **no separate collegial
races exist in the html/txt files**, so none were added (the earlier skips were HS/youth/masters/alumni, NCAA-only
fields and fields with under 3 U SPORTS athletes). College runners (St. Clair, Conestoga, Sheridan, Cambrian, Redeemer
...) do appear inside mixed university/open fields (Don Mills, Laurentian Open, St. Clair/Windsor Open, Vic Matthews,
TRU, BC champs) and stay in those races with is_usports as map_team returns it. 'Civil' (open) races are still skipped
as non-student; none of those are in the html/txt set.
""")
    OUT_LOG.write_text("\n".join(L))


