"""Part `gapfill_cw`: the Canada West (2010-2023) and OUA 2022 gap-fill files, to the results contract (staging).

Reuses the format router and race finisher of xc_data/parse/route.py (pdf_columns, pdf_layout, html tables, OCR
line parsers) and the extra readers in formats/timing_pages.py; only the output folder is redirected.
Per-meet choices: parts/gapfill_cw_config.py.
Writes data/staging/gapfill_cw/{races.csv, results_parts/<race_id>.csv, team_gaps.csv, _work/parse_log.json}.
Must run after the six 2010-19 parts and test_2021_2023 (team inference uses an in-memory merge of those parts).

  .venv/bin/python -I xc_data/parse/run.py --part gapfill_cw            # full run
  .venv/bin/python -I xc_data/parse/run.py --part gapfill_cw --probe    # list races per file, write nothing
"""
from __future__ import annotations
import csv, json, os, re, shutil, sys
from collections import Counter, defaultdict
from pathlib import Path

from xc_data.parse.paths import ROOT as PROJ, RAW_GAPFILL_CW as RAW, STAGE_GAPFILL_CW as STAGE
from xc_data.parse import route as P                     # the shared router and finisher
from xc_data.parse.formats import ocr_strips as O
from xc_data.parse.formats import timing_pages as E      # readers written for this gap-fill
from xc_data.parse.parts.gapfill_cw_config import CFG

PART = "gapfill_cw"
SEASON_MAX = 2023
OUT = STAGE
RES = OUT / "results_parts"
P.RES = RES                                             # redirect finalize() output
O.OCR_DIR = RAW / "ocr"                                 # OCR cache inside the gap-fill raw folder


def guard_season(season):
    if int(season) > SEASON_MAX:
        raise SystemExit(f"refusing season {season}: gapfill_cw covers seasons up to {SEASON_MAX}")


RACE_COLS = P.RACE_COLS
CW_CODES = {"ALBE", "CALG", "LETH", "MANI", "REGI", "SASK", "TRIN", "VICT", "UBC", "UBCO", "MACE", "TRU", "MRU", "WINN"}
_NAME_IDX = {}


def _norm(s):
    import unicodedata
    s = unicodedata.normalize("NFKD", s if isinstance(s, str) else "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z]", "", s)


BASE_PARTS = ["html", "pdfA", "pdfB", "gapfill", "ocr", "backfill"]      # the 2010-19 parts parsed before this one


def base_merge():
    """The merge of the parts parsed before this one, built in memory (nothing is read from or written to
    data/interim/merged*): the six 2010-19 parts and the 2021-23 block, without gapfill_cw and manual_r2.
    Same code and reference files as xc_data/merge.py, so the result depends only on data/raw (through those
    parts), data/ref and the review decisions. Result overrides for races outside the base parts are left out.
    Returns (race ids of the base parts, results DataFrame: 2010-19 and 2021-23 rows)."""
    import pandas as pd
    sys.path.insert(0, str(PROJ / "xc_data"))
    import merge as M
    import merge_test as MT
    ids = set()
    for part in BASE_PARTS:
        ids |= set(pd.read_csv(PROJ / f"data/meets/races_parts/{part}.csv", dtype=str)["race_id"])
    ids |= set(pd.read_csv(PROJ / "data/test_seasons/2021_2023/races.csv", dtype=str)["race_id"])
    import match_athletes as MA
    keep = M.PARTS, MT.EXTRA_PARTS, M.load_result_overrides
    M.PARTS, MT.EXTRA_PARTS = BASE_PARTS, {}
    MA.STRICT_LINK_OVERRIDES = False         # link overrides may name rows of gapfill_cw / manual_r2
    M.load_result_overrides = lambda path: (lambda ov: ov[ov["race_id"].isin(ids)])(keep[2](path))
    try:
        dev = M.run(PROJ, write=False)
        test = MT.run_test("2021-2023", PROJ, write=False, dev=dev)
    finally:
        M.PARTS, MT.EXTRA_PARTS, M.load_result_overrides = keep
        MA.STRICT_LINK_OVERRIDES = True
    return ids, test["results"].astype(str)


_BASE = []


def _base():
    if not _BASE:
        _BASE.extend(base_merge())
    return _BASE


def name_index():
    """(season, sex, normalised first+last) -> {team_code} for the U SPORTS rows of base_merge(). Rebuilt on every
    run from the parts parsed before this one, never from a merged file on disk (which would already hold this
    part's own rows)."""
    if _NAME_IDX:
        return _NAME_IDX
    df = _base()[1]
    df = df[(df["is_usports"] == "1") & (df["team_code"] != "")]
    sex = df["race_id"].str.extract(r"-(M|F)(?:-|$)")[0]
    for season, sx, f, l, code in zip(df["race_id"].str[:4], sex, df["first"], df["last"], df["team_code"]):
        _NAME_IDX.setdefault((season, sx, _norm(f) + "|" + _norm(l)), set()).add(code)
    return _NAME_IDX


def infer_teams(race_row):
    """Names-only results: give a row a team_code when its name matches exactly one U SPORTS athlete of the same sex
    racing in the same season (either name order). team_raw stays blank (the source has no team)."""
    import pandas as pd
    p = RES / f"{race_row['race_id']}.csv"
    if not p.exists():
        return
    df = pd.read_csv(p, dtype=str, keep_default_na=False)
    idx = name_index()
    season, sx = race_row["season"], race_row["sex"]
    hit = amb = 0
    for i, r in df.iterrows():
        if r["team_code"]:
            continue
        keys = {_norm(r["first"]) + "|" + _norm(r["last"]), _norm(r["last"]) + "|" + _norm(r["first"])}
        toks = str(r["name_raw"]).split()
        if len(toks) >= 3:                     # 'First Last City' / 'First Middle Last' (racedaytiming name cells)
            keys |= {_norm(toks[0]) + "|" + _norm(toks[1]), _norm(toks[0]) + "|" + _norm(" ".join(toks[1:3])),
                     _norm(" ".join(toks[:2])) + "|" + _norm(toks[2])}
        codes = set()
        for k in keys:
            codes |= idx.get((season, sx, k), set())
        if len(codes) == 1:
            df.at[i, "team_code"], df.at[i, "is_usports"] = codes.pop(), "1"
            hit += 1
        elif len(codes) > 1:
            amb += 1
    df.to_csv(p, index=False)
    nus = int((df.is_usports == "1").sum())
    race_row["parse_notes"] = re.sub(r"is_usports \d+/\d+", f"is_usports {nus}/{len(df)}", race_row["parse_notes"])
    race_row["parse_notes"] += (f"; TEAM INFERRED: source has no team column; team_code set for {hit} rows by exact name match "
                                f"to one U SPORTS athlete of the same sex in the same season ({amb} ambiguous left blank); "
                                "team_raw left blank")
    if hit:
        race_row["parse_notes"] = race_row["parse_notes"].replace("; no U SPORTS team resolved", "")


def existing_race_ids():
    """race_ids of the parts parsed before this one (the six 2010-19 parts and the 2021-23 block), so an id this part
    would reuse gets a -gf suffix. Not the merged race table, which already lists this part's own races."""
    return set(_base()[0])


def file_list(meets):
    raw = json.load(open(OUT / "_work/meet_rawdirs.json"))
    out = defaultdict(list)
    for mid, d in raw.items():
        p = RAW / d / "_files.csv"
        for f in csv.DictReader(open(p)):
            if f["status"] == "ok" and f["local_path"]:
                f = dict(f, meet_id=mid)
                out[mid].append(f)
    return out


def races_for(f, meet, cfg):
    eng = cfg.get("engine")
    fname = Path(f["local_path"]).name
    if isinstance(eng, dict):                            # per-file engine
        eng = next((v for k, v in eng.items() if re.search(k, fname)), None)
    if eng and hasattr(E, "eng_" + eng):
        return eng, getattr(E, "eng_" + eng)(PROJ / f["local_path"], meet, cfg)
    if f["format"] == "xlsx" and fname.endswith(".xls"):
        return "xls", E.eng_xls(PROJ / f["local_path"], meet, cfg)
    return P.races_for_file(f, meet, dict(cfg, engine=eng) if eng else cfg)


def load_aliases():
    """2021-23 proposed aliases (P.load_proposed) plus this gap-fill's team_aliases_proposed.csv (apply=1 rows used)."""
    P.load_proposed()
    for row in csv.DictReader(open(OUT / "team_aliases_proposed.csv", encoding="utf-8")):
        P.PROPOSED.insert(0, dict(row, key=P.normalise_team(row["team_raw"])))


def fix_times(r, cfg):
    """mm:ss:00 typed as h:mm:ss (2018 UBCO release tables): 26:31:00 -> 26:31."""
    if cfg.get("mmss00"):
        for x in r["rows"]:
            t = x.get("time_s")
            if t and t > 4000 and t % 60 == 0:
                x["time_s"] = t / 60
        r.setdefault("notes", []).append("times typed mm:ss:00 in the source, read as mm:ss")


def fix_bib_in_name(r, cfg):
    """'#353 Weikum, Jamie 89' (2010 Stewart Cup, Hy-Tek columns read together): the bib goes to `bib`, the
    two-digit birth year after the first name is dropped (it is not the year of eligibility)."""
    if not cfg.get("bib_in_name"):
        return
    n = 0
    for x in r["rows"]:
        nm = x.get("name") or ""
        m = re.match(r"^#(\d+)\s+(.*)$", nm)
        if not m:
            continue
        n += 1
        x["bib"] = x.get("bib") or m.group(1)
        x["name"] = re.sub(r"\s+\d{2}$", "", m.group(2)).strip()
        if x.get("last") is not None:
            x["last"] = re.sub(r"^#\d+\s+", "", x["last"] or "").strip()
        if x.get("first") is not None:
            x["first"] = re.sub(r"\s+\d{2}$", "", x["first"] or "").strip()
    if n:
        r.setdefault("notes", []).append(f"bib number moved out of the name and birth year dropped ({n} rows)")


def main(probe=False):
    load_aliases()
    meets = {m["meet_id"]: m for m in csv.DictReader(open(OUT / "meets.csv", encoding="utf-8"))}
    for m in meets.values():
        guard_season(m["season"])
    files = file_list(meets)
    taken = existing_race_ids()
    if not probe:
        shutil.rmtree(RES, ignore_errors=True)
        RES.mkdir(parents=True)
    race_rows, gaps, log = [], Counter(), defaultdict(list)
    for mid, fs in sorted(files.items()):
        meet = meets[mid]
        cfg = CFG.get(mid, {})
        if cfg.get("skip"):
            log[mid].append("not parsed: " + cfg["skip"])
            continue
        kept, seen_sig = [], set()
        for f in fs:
            fname = Path(f["local_path"]).name
            if cfg.get("files") and not re.search(cfg["files"], fname):
                log[mid].append(f"file not used: {fname}")
                continue
            try:
                eng, races = races_for(f, meet, cfg)
            except Exception as e:
                import traceback
                traceback.print_exc()
                log[mid].append(f"parser exception on {fname}: {e!r}")
                continue
            if probe:
                print(f"\n## {mid} :: {fname} [{eng}] {len(races)} races")
            if not races:
                log[mid].append(f"{eng}: no races found in {fname}")
            for r in races:
                r.setdefault("family", eng)
                fix_times(r, cfg)
                fix_bib_in_name(r, cfg)
                if cfg.get("label_by_title"):
                    for pat, lab in cfg["label_by_title"].items():
                        if re.search(pat, r.get("title") or "", re.I):
                            r["label"] = lab
                for pat, sx in (cfg.get("sex_by_file") or {}).items():
                    if re.search(pat, fname):
                        r["sex"] = sx
                if cfg.get("sex_by_title"):
                    for pat, sx in cfg["sex_by_title"].items():
                        if re.search(pat, r.get("title") or "", re.I):
                            r["sex"] = sx
                if cfg.get("dist_force") and r.get("sex") in cfg["dist"]:
                    r["dist_km"] = None
                if cfg.get("max_place"):
                    r["rows"] = [x for x in r["rows"] if (x.get("place") or 0) <= cfg["max_place"]]
                if cfg.get("dist") and r.get("sex") in cfg["dist"] and not r.get("dist_km"):
                    r["dist_km"] = cfg["dist"][r["sex"]]
                    if cfg.get("dist_note"):
                        r.setdefault("notes", []).append(cfg["dist_note"])
                ok, why = P.keep_race(r, cfg)
                if probe:
                    nus = sum(1 for x in r["rows"] if x.get("team") and P.map_one(x["team"], mid[5:], meet["meet_type"], "")[1] == 1)
                    print(f"   {'KEEP' if ok and r.get('sex') else 'drop'} sex={r.get('sex')} km={r.get('dist_km')} rows={len(r['rows'])} usports={nus} "
                          f"title={(r.get('title') or '')[:80]!r}")
                if not ok:
                    log[mid].append(f"race dropped ({why}): {(r.get('title') or '')[:70]!r} {len(r['rows'])} rows")
                    continue
                if not r.get("sex"):
                    log[mid].append(f"race dropped (sex unknown): {(r.get('title') or '')[:70]!r} {len(r['rows'])} rows")
                    continue
                sig = (r.get("sex"), r.get("dist_km"), len(r["rows"]))
                if sig in seen_sig:
                    log[mid].append(f"duplicate race dropped (same rows as an earlier list): {(r.get('title') or '')[:60]!r}")
                    continue
                seen_sig.add(sig)
                r["file"] = f
                for n in cfg.get("notes", []) + ([cfg["note"]] if cfg.get("note") else []):
                    r.setdefault("notes", []).append(n)
                kept.append(r)
        if probe:
            continue
        bysex = defaultdict(list)
        for r in kept:
            bysex[r["sex"]].append(r)
        for sx, rs in bysex.items():
            for r in rs:
                base = f"{mid}-{sx}" if len(rs) == 1 else f"{mid}-{sx}-{r.get('label') or P.division_label(r)}"
                rid, k = base, 1
                while rid in taken:
                    k += 1
                    rid = f"{base}-gf" if k == 2 else f"{base}-gf{k}"
                if rid != base:
                    r.setdefault("notes", []).append(f"race_id suffixed: {base} already exists in an earlier part "
                                                     "(this is another copy/division of that meet)")
                taken.add(rid)
                r["race_id"] = rid
        for r in kept:
            row = P.finalize(r, meet, r["file"], gaps)
            if cfg.get("infer_team") and row["parse_status"] != "skipped":
                infer_teams(row)
            if row["parse_status"] != "skipped" and re.search(r"is_usports 0/", row["parse_notes"]):
                (RES / f"{row['race_id']}.csv").unlink(missing_ok=True)
                row["parse_status"] = "skipped"
                row["parse_notes"] += "; no U SPORTS athlete in this race: results not written"
            race_rows.append(row)
    if probe:
        return
    race_rows.sort(key=lambda x: x["race_id"])
    with open(OUT / "races.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, RACE_COLS)
        w.writeheader()
        w.writerows(race_rows)
    with open(OUT / "_work/team_gaps.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["team_raw", "how", "n_rows"])
        for (t, how), n in sorted(gaps.items(), key=lambda kv: -kv[1]):
            w.writerow([t, how, n])
    (OUT / "_work/parse_log.json").write_text(json.dumps(log, indent=1, ensure_ascii=False))
    print(Counter((r["season"], r["parse_status"]) for r in race_rows))
