"""Part `manual_r2`: parse result pages saved by hand in a browser (sites that refuse scripts).

Input:  data/raw/gapfill_cw/manual/*.html|pdf   (the `*_files/` asset folders are ignored)
Output: data/staging/manual_r2/{meets.csv, races.csv, results_parts/<race_id>.csv, PARSE_LOG.md}
        (team_aliases_proposed.csv in the same folder is hand-written and read here; merge part `manual_r2`)

Reuses the shared finalize() (xc_data/parse/route.py) for the results contract, place checks and team
mapping; only the output folder is redirected. The readers (xc_data/parse/formats/saved_html.py) are for the four page families here:
TFRRS meet pages (html), athletic.net result grids (html), a Leone Timing <pre> printout (Watch Athletics page) and
a RunnerSpace/DyeStat results table. The UND Pickle Events PDF (Ron Pynn 2012 men) is a cross-check only.

Race ids. A race that is another copy of a race already in the data keeps that race's id (2017 Vikes, 2017 BC XC),
so the merge's duplicate finder groups the copies and keeps one: the merge prefers a copy with a team column at
equal size (Vikes), and keeps the bigger field when this copy is a subset (BC XC: the TFRRS page lists only the
university-scored entrants; it then gives its school names to the kept copy, part listed in TEAM_SOURCE_PARTS).

  .venv/bin/python -I xc_data/parse/run.py --part manual_r2
"""
from __future__ import annotations

import csv
import re
import shutil
import sys
from collections import Counter
from pathlib import Path

import pandas as pd
import pdfplumber
from bs4 import BeautifulSoup

from xc_data.parse.paths import ROOT as PROJ
from xc_data.parse import route as P  # finalize, map_one, aliases
from xc_data.parse.formats.saved_html import eng_athletic, eng_leone, eng_runnerspace, eng_tfrrs, tsec

PART = "manual_r2"

RAW = PROJ / "data/raw/gapfill_cw/manual"
OUT = PROJ / "data/staging/manual_r2"
RES = OUT / "results_parts"
P.RES = RES
SEASON_MAX = 2023

MEETS = [   # meet_id, season, date, name, location, meet_type ; date/location as printed in each file's own header
    dict(meet_id="2012-ron-pynn-invitational", season="2012", date="2012-10-13",
         meet_name="University of North Dakota Ron Pynn Invitational", location="Ray Richards Golf Course, Grand Forks, ND, US",
         meet_type="us_meet", conference="", trackie_url="",
         result_urls="https://tfrrs.org/results/xc/4265/University_of_North_Dakota_Ron_Pynn_Invitational",
         cross_ref="TFRRS;UND-PDF", notes="Manitoba raced; TFRRS page and UND's Pickle Events men's PDF saved by hand"),
    dict(meet_id="2012-beaver-classic", season="2012", date="2012-10-19", meet_name="Beaver Classic",
         location="Avery Park, Corvallis, OR, US", meet_type="us_meet", conference="",
         trackie_url="https://www.trackie.com/results/beaver-classic/1672/",
         result_urls="https://www.runnerspace.com (DyeStatCOLLEGE 2012 Beaver Classic info/results page)",
         cross_ref="trackie;uwaggs;RunnerSpace", notes="already in meets.csv; RunnerSpace page saved by hand"),
    dict(meet_id="2017-university-of-victoria-vikes-cross-country-invitational", season="2017", date="2017-10-14",
         meet_name="University of Victoria Vikes Cross-Country Invitational", location="Beacon Hill Park, Victoria, BC",
         meet_type="invitational", conference="", trackie_url="", result_urls="https://www.tfrrs.org/results/xc/13207/Vikes_Invitational",
         cross_ref="TFRRS", notes="already in meets.csv; TFRRS header says October 12, 2017 (see PARSE_LOG.md)"),
    dict(meet_id="2017-bc-cross-country-championships", season="2017", date="2017-10-28",
         meet_name="BC Cross Country Championships", location="Abbotsford, BC", meet_type="other", conference="",
         trackie_url="", result_urls="https://xc.tfrrs.org/results/xc/13371.html", cross_ref="TFRRS",
         notes="already in meets.csv"),
    dict(meet_id="2018-unb-stu-invitational", season="2018", date="2018-10-06", meet_name="UNB/STU Invitational (UNB AUS/RSEQ Interlock)",
         location="Fredericton, NB", meet_type="invitational", conference="", trackie_url="",
         result_urls="https://www.athletic.net/CrossCountry/meet/154142/results", cross_ref="athletic.net",
         notes="already in meets.csv; athletic.net header gives 'Moncton, NB' (see PARSE_LOG.md)"),
    dict(meet_id="2022-paul-short-run", season="2022", date="2022-09-30", meet_name="Paul Short Run (Lehigh)",
         location="Lehigh University Goodman Campus, Bethlehem, PA, US", meet_type="us_meet", conference="", trackie_url="",
         result_urls="https://results.leonetiming.com/xc.html?mid=5209", cross_ref="Watch Athletics;Leone Timing",
         notes="already in data/test_seasons/2021_2023/meets.csv; Leone printout reposted on Watch Athletics, saved by hand"),
]

FILES = [   # file, meet_id, engine, source url, format, extra
    ("TFRRS _ University of North Dakota Ron Pynn Invitational - Meet Results.html", "2012-ron-pynn-invitational", "tfrrs",
     "https://tfrrs.org/results/xc/4265/University_of_North_Dakota_Ron_Pynn_Invitational", "html", {}),
    ("2012 Oregon State Beaver Cross Country Classic - info_results - 10_19_12.html", "2012-beaver-classic", "runnerspace",
     "https://www.runnerspace.com/eprofile.php?event_id=522 (2012 Beaver Classic results)", "html", {}),
    ("TFRRS _ Vikes Invitational - Meet Results.html", "2017-university-of-victoria-vikes-cross-country-invitational", "tfrrs",
     "https://www.tfrrs.org/results/xc/13207/Vikes_Invitational", "html", dict(label=True)),
    ("TFRRS _ 2017 BC X-COUNTRY CHAMPIONSHIPS - Meet Results.html", "2017-bc-cross-country-championships", "tfrrs",
     "https://xc.tfrrs.org/results/xc/13371.html", "html", {}),
    ("UNB AUS_RSEQ Interlock 2018 - Mens 8,000 Meters Varsity Results - Cross Country Meet.html", "2018-unb-stu-invitational",
     "athletic", "https://www.athletic.net/CrossCountry/meet/154142/results/642193", "html", dict(sex="M", dist=8.0)),
    ("UNB AUS_RSEQ Interlock 2018 - Womens 6,000 Meters Varsity Results - Cross Country Meet.html", "2018-unb-stu-invitational",
     "athletic", "https://www.athletic.net/CrossCountry/meet/154142/results", "html", dict(sex="F", dist=6.0)),
    ("Results_ Paul Short Run 2022 _ Watch Athletics.html", "2022-paul-short-run", "leone",
     "https://results.leonetiming.com/xc.html?mid=5209 (Watch Athletics repost of the Leone printout)", "html", {}),
]
PYNN_PDF = "PynnMen_Combined.pdf"
















def pynn_pdf_rows():
    """UND's Pickle Events men's printout: 'Place Tea/Tot No. Name Yr Team Time' (pace on the next line)."""
    out = []
    with pdfplumber.open(RAW / PYNN_PDF) as pdf:
        for pg in pdf.pages:
            for ln in (pg.extract_text() or "").splitlines():
                m = re.match(r"^(\d+) \d+/\d+ (\d+) (.+?) (\d{1,2}:\d{2}\.\d)$", ln.strip())
                if m:
                    out.append(dict(place=int(m.group(1)), bib=m.group(2), rest=m.group(3), time_s=tsec(m.group(4))))
    return out


ENGINES = dict(tfrrs=eng_tfrrs, athletic=eng_athletic, leone=eng_leone, runnerspace=eng_runnerspace)


# ------------------------------------------------------------------ main
def load_aliases():
    P.load_proposed()
    for r in csv.DictReader(open(OUT / "team_aliases_proposed.csv", encoding="utf-8")):
        P.PROPOSED.insert(0, dict(r, key=P.normalise_team(r["team_raw"])))


def race_ids(meet_id, races):
    """Ids: <meet>-<sex> for one race per sex; with more, a label (Vikes: distance; Paul Short: race colour)."""
    by = Counter(r["sex"] for r in races)
    for r in races:
        if by[r["sex"]] == 1:
            r["race_id"] = f"{meet_id}-{r['sex']}"
        elif r.get("label"):
            r["race_id"] = f"{meet_id}-{r['sex']}-{r['label']}"
        else:
            r["race_id"] = f"{meet_id}-{r['sex']}-{int(r['dist_km'])}k"
    return races


def main():
    for m in MEETS:
        assert int(m["season"]) <= SEASON_MAX, "manual_r2 covers seasons up to SEASON_MAX"
    load_aliases()
    shutil.rmtree(RES, ignore_errors=True)
    RES.mkdir(parents=True)
    meets = {m["meet_id"]: m for m in MEETS}
    gaps, race_rows, checks = Counter(), [], {}
    by_meet = {}
    for fname, mid, eng, url, fmt, extra in FILES:
        rs = ENGINES[eng](RAW / fname, extra)
        for r in rs:
            r["file"] = dict(url=url, format=fmt, local_path=str((RAW / fname).relative_to(PROJ)))
            r["family"] = eng
        by_meet.setdefault(mid, []).extend(rs)
    for mid, rs in by_meet.items():
        if mid == "2017-university-of-victoria-vikes-cross-country-invitational":
            for r in rs:
                r["label"] = f"{int(r['dist_km'])}k"
        for r in race_ids(mid, rs):
            if mid == "2017-bc-cross-country-championships":
                r["notes"].append("TFRRS lists only the university-scored entrants (places re-ranked 1..N): another copy of "
                                  "the full-field racedaytiming race with the same race_id (gapfill_cw); the merge keeps the "
                                  "full field and takes school names from this copy")
            if mid == "2017-university-of-victoria-vikes-cross-country-invitational":
                r["notes"].append("same race as the racedaytiming copy (gapfill_cw, same race_id, names only): this copy has "
                                  "the team column; the merge keeps it")
            row_ = P.finalize(r, meets[mid], r["file"], gaps)
            if row_["parse_status"] != "skipped" and re.search(r"is_usports 0/", row_["parse_notes"]):
                (RES / f"{row_['race_id']}.csv").unlink(missing_ok=True)
                row_["parse_status"] = "skipped"
                row_["parse_notes"] += "; no U SPORTS athlete in this race: results not written"
            race_rows.append(row_)
            checks[row_["race_id"]] = r
    race_rows.sort(key=lambda x: x["race_id"])
    assert len({r["race_id"] for r in race_rows}) == len(race_rows)
    with open(OUT / "races.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, P.RACE_COLS)
        w.writeheader()
        w.writerows(race_rows)
    with open(OUT / "meets.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, list(MEETS[0]))
        w.writeheader()
        w.writerows(MEETS)
    write_log(race_rows, checks, gaps)
    print(pd.DataFrame(race_rows)[["race_id", "n_rows", "n_finishers", "parse_status"]].to_string())


def write_log(race_rows, checks, gaps):
    L = ["# Manual pull round 2: parse log (29 Nov 2026)", "",
         "Generated by `xc_data/parse/parts/manual_r2.py` from the pages saved by hand into "
         "`data/raw/gapfill_cw/manual/`. `rows` = parsed rows; `last place` = highest place printed in the parsed rows; "
         "`U SPORTS` = rows the parser mapped to a U SPORTS school (the merge recomputes teams). Races with no U SPORTS "
         "runner are listed as skipped, with no results file.", "",
         "| race_id | km | rows | finishers | last place | U SPORTS | status | notes |", "|---|---|---|---|---|---|---|---|"]
    for r in race_rows:
        p = RES / f"{r['race_id']}.csv"
        lastp, nus = "", ""
        if p.exists():
            d = pd.read_csv(p, dtype=str, keep_default_na=False)
            pl = pd.to_numeric(d["place"], errors="coerce")
            lastp, nus = (int(pl.max()) if pl.notna().any() else ""), int((d["is_usports"] == "1").sum())
        L.append(f"| {r['race_id']} | {r['distance_km']} | {r['n_rows']} | {r['n_finishers']} | {lastp} | {nus} | "
                 f"{r['parse_status']} | {r['parse_notes'][:400]} |")
    L += ["", "## Team strings left non-U SPORTS by the parser (top 40)", "", "| team_raw | how | rows |", "|---|---|---|"]
    for (t, how), n in gaps.most_common(40):
        L.append(f"| {t} | {how} | {n} |")
    (OUT / "PARSE_LOG.md").write_text("\n".join(L) + "\n")
