"""Merge the parser parts into one clean, de-duplicated U SPORTS dataset.

    .venv/bin/python -I xc_data/merge.py      (from the repo root)
    .venv/bin/python -I xc_data/merge.py --with-test 2021-2023 | 2021-2026
        test-season merge into separate folders (xc_data/merge_test.py); a plain run never reads 2021+

Reads (read-only):
  data/meets/meets.csv
  data/meets/races_parts/{html,pdfA,pdfB,gapfill,ocr,backfill}.csv   (whichever exist; ccaa ignored)
  data/interim/results_parts/<part>/<season>/<race_id>.csv
  data/staging/{gapfill_cw,manual_r2}/{races.csv,results_parts/<race_id>.csv,team_aliases_proposed.csv}
                                       the committed Canada West / OUA 2022 / RSEQ gap-fill (part `gapfill_cw`,
                                       EXTERNAL_PARTS below); only its 2010-19 races here, 2021-23 in merge_test
  data/ref/team_aliases.csv (via xc_data/teams.py)
  data/ref/team_meet_aliases.csv       team strings that are a U SPORTS school only at one meet
  data/ref/result_overrides.csv        documented per-row corrections (applied first; a row that matches nothing
                                       stops the merge)
  data/ref/athlete_link_overrides.csv  documented athlete splits / links (xc_data/match_athletes.py)
  data/ref/athlete_link_unresolved.csv possible links held apart as ambiguous (listed in athlete_review.csv)
  data/raw/gapfill/u-sports-xc-2017-equipe-{f,m}.pdf   official 2017 Nationals team results (teams for the html copy)
  data/interim/merged/review_decisions.json            decisions on athlete_review.csv items

Writes:
  data/meets/races.csv                 final race table (contract + rated, rated_reason, chosen_source,
                                       alt_sources, n_usports, team_inferred)
  data/interim/merged/results.csv      every row of every kept race (contract + athlete_id, league,
                                       source_part, team_how)
  data/interim/merged/athletes.csv     one row per athlete_id
  data/interim/merged/athlete_review.csv   uncertain matches for a human
  data/meets/MERGE_REPORT.md

Steps: load parts -> result overrides -> clean (times, statuses) -> recompute teams from team_raw ->
find duplicate copies of a race (name + time overlap) and keep one -> fill
missing teams (other copy, then same-season name history, then US-meet
teammates) -> rated flag -> athlete matching -> write. Deterministic: the same
inputs give byte-identical outputs.
"""
from __future__ import annotations

import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(HERE))

from xc_data.columns import RACE_COLUMNS, RESULT_COLUMNS  # noqa: E402
from xc_data.teams import normalise_team, resolve_team, teams as team_info  # noqa: E402
from xc_data.parse.formats.names import tidy as tidy_name  # noqa: E402
import match_athletes as ma  # noqa: E402
from seasons import adjacent_seasons  # noqa: E402
import profiles  # noqa: E402

PARTS = ["html", "pdfA", "pdfB", "gapfill", "ocr", "backfill", "gapfill_cw", "manual_r2"]   # backfill = 2010-2013
PART_PREF = {"gapfill": 4, "gapfill_cw": 4, "manual_r2": 4, "pdfB": 3, "pdfA": 3, "backfill": 2, "html": 2, "ocr": 1}   # official PDFs > html > OCR
# Parts kept outside data/meets/races_parts + data/interim/results_parts (committed, flat results folder):
# <dir>/races.csv, <dir>/results_parts/<race_id>.csv, optional <dir>/team_aliases_proposed.csv (part-scoped team
# strings, see load_part_aliases). gapfill_cw = the Canada West / OUA 2022 / RSEQ gap-fill; its 2021-23 races are
# merged by merge_test.py into the 2021-23 block, never 2024+. manual_r2 = pages saved by hand in a browser:
# 2012 Ron Pynn and Beaver Classic, 2017 Vikes and BC XC (TFRRS copies with teams, same race_ids as the gapfill_cw
# copies so the duplicate finder groups them), 2018 UNB/STU interlock, 2022 Paul Short (2021-23 block only).
EXTERNAL_PARTS = {"gapfill_cw": "data/staging/gapfill_cw", "manual_r2": "data/staging/manual_r2"}
# Copies from these parts, when another copy of the same race is kept, give their team strings to the kept copy's
# rows that have no usable team (blank, truncated 'University o', or a stray non-team string). 2017 Sled Dog Open:
# the full-field Trackie copy is kept (all finishers, real places); the Huskies university-race copy names schools.
# 2017 BC XC: the racedaytiming full field (gapfill_cw, names only) is kept; the TFRRS copy (manual_r2) lists only
# the university-scored entrants and names their schools.
TEAM_SOURCE_PARTS = {"gapfill_cw", "manual_r2"}
# Parts whose parser set team_code for runners of a race with no team column by a same-season name match (kept,
# flagged). Rows the merge's own same-season rule leaves blank take the parser's code with
# team_how 'team_inferred'; races.csv `team_inferred` = 1 marks races whose teams come from name matching.
INFERRED_TEAM_PARTS = {"gapfill_cw"}
NAME_MATCH_HOW = ("team_inferred", "same_season", "adjacent_season")
SEASONS = range(2010, 2020)
TIME_MIN, TIME_MAX = 600.0, 4000.0
MIN_USPORTS = 5
INTRASQUAD_RE = re.compile(r"intra-?squad|inter-?squad|time-trial|purple-and-white|purple-white|blue-gold|dual-meet")
DUP_SHARE = 0.6        # share of the smaller copy's runners that must match (name + time) to call it a copy
TIME_TOL = 2.0


# ------------------------------------------------------------------ load
def load_parts(root: Path = PROJECT):
    meets = pd.read_csv(root / "data/meets/meets.csv", dtype=str, keep_default_na=False)
    races, results, problems = [], [], []
    for p in PARTS:
        ext = EXTERNAL_PARTS.get(p)
        f = root / (f"{ext}/races.csv" if ext else f"data/meets/races_parts/{p}.csv")
        if not f.exists():
            problems.append(f"part `{p}`: no race table (skipped)")
            continue
        r = pd.read_csv(f, dtype=str, keep_default_na=False)
        r["part"] = p
        races.append(r)
        known = set(r["race_id"])
        season_of = dict(zip(r["race_id"], r["season"]))
        files = (sorted((root / ext / "results_parts").glob("*.csv")) if ext
                 else sorted((root / f"data/interim/results_parts/{p}").glob("*/*.csv")))
        for rf in files:
            rid = rf.stem
            if rid not in known:
                problems.append(f"`{p}/{rf.parent.name}/{rf.name}`: results file with no race row (ignored)")
                continue
            try:
                d = pd.read_csv(rf, dtype=str, keep_default_na=False)
            except Exception as e:  # noqa: BLE001  (a part still being written)
                problems.append(f"`{p}/{rf.name}`: unreadable ({e.__class__.__name__}), ignored")
                continue
            missing = [c for c in RESULT_COLUMNS if c not in d.columns]
            if missing:
                problems.append(f"`{p}/{rf.name}`: missing columns {missing}, ignored")
                continue
            d = d[RESULT_COLUMNS].copy()
            d["race_id"] = rid
            d["part"] = p
            d["file_season"] = season_of[rid] if ext else rf.parent.name
            d["row_in_file"] = range(len(d))
            results.append(d)
    races = pd.concat(races, ignore_index=True)
    results = pd.concat(results, ignore_index=True)
    for mid in sorted(set(races["meet_id"]) - set(meets["meet_id"])):
        if races.loc[races["meet_id"] == mid, "season"].astype(int).between(2010, 2019).any():
            problems.append(f"meet `{mid}`: races but no row in meets.csv (meet_type unknown)")
    races = races.merge(meets[["meet_id", "meet_type", "meet_name", "conference"]], on="meet_id", how="left")
    races["meet_type"] = races["meet_type"].fillna("")
    races["conference"] = races["conference"].fillna("")
    races["copy"] = races["part"] + ":" + races["race_id"]
    results["copy"] = results["part"] + ":" + results["race_id"]
    with_res = set(results["copy"])
    races["has_results"] = races["copy"].isin(with_res)
    for r in races.itertuples():
        if r.parse_status in ("ok", "partial") and not r.has_results:
            problems.append(f"`{r.copy}`: parse_status {r.parse_status} but no results file")
    return meets, races, results, problems


def load_external_part(root: Path, part: str, seasons) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """An EXTERNAL_PARTS part restricted to `seasons` (for merge_test.py): (races, results, meets.csv rows).
    Same columns as load_parts / merge_test.load_block (results: RESULT_COLUMNS + part, row_in_file,
    file_season)."""
    d = root / EXTERNAL_PARTS[part]
    races = pd.read_csv(d / "races.csv", dtype=str, keep_default_na=False)
    races = races[races["season"].astype(int).isin(set(seasons))].copy()
    races["part"] = part
    out = []
    for rid, season in zip(races["race_id"], races["season"]):
        f = d / "results_parts" / f"{rid}.csv"
        if not f.exists():
            continue
        x = pd.read_csv(f, dtype=str, keep_default_na=False)
        missing = [c for c in RESULT_COLUMNS if c not in x.columns]
        if missing:
            raise ValueError(f"{f}: missing columns {missing}")
        x = x[RESULT_COLUMNS].copy()
        x["race_id"] = rid
        x["part"] = part
        x["row_in_file"] = range(len(x))
        x["file_season"] = season
        out.append(x)
    res = pd.concat(out, ignore_index=True) if out else pd.DataFrame(columns=RESULT_COLUMNS + ["part"])
    mf = d / "meets.csv"
    meets = pd.read_csv(mf, dtype=str, keep_default_na=False) if mf.exists() else pd.DataFrame()
    if len(meets):
        meets = meets[meets["meet_id"].isin(set(races["meet_id"]))].copy()
    return races, res, meets


# ------------------------------------------------------------------ result overrides
OVERRIDE_COLS = ["race_id", "name_raw", "field", "new_value", "reason"]
OVERRIDE_FIELDS = [c for c in RESULT_COLUMNS if c != "race_id"]


def load_result_overrides(path: Path) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame(columns=OVERRIDE_COLS)
    ov = pd.read_csv(path, dtype=str, keep_default_na=False)
    missing = [c for c in OVERRIDE_COLS if c not in ov.columns]
    if missing:
        raise ValueError(f"{path.name}: missing columns {missing}")
    bad = sorted(set(ov["field"]) - set(OVERRIDE_FIELDS))
    if bad:
        raise ValueError(f"{path.name}: unknown field(s) {bad}; allowed: {OVERRIDE_FIELDS}")
    if (ov["reason"].str.strip() == "").any():
        raise ValueError(f"{path.name}: every row needs a reason")
    return ov[OVERRIDE_COLS]


def apply_result_overrides(res: pd.DataFrame, ov: pd.DataFrame) -> pd.DataFrame:
    """In place. Each override row hits every copy of (race_id, name_raw as printed in the source).

    Matching always uses the source name, so several rows can change one runner (name and team).
    Raises ValueError when a row matches nothing. Returns the log of changes."""
    if "name_src" not in res.columns:
        res["name_src"] = res["name_raw"]
    log = []
    for o in ov.itertuples():
        m = (res["race_id"] == o.race_id) & (res["name_src"].str.strip() == o.name_raw.strip())
        if not m.any():
            raise ValueError(f"result override matches no row: race_id={o.race_id!r} name_raw={o.name_raw!r} "
                             f"field={o.field}")
        old = sorted(set(res.loc[m, o.field].astype(str)))
        res.loc[m, o.field] = o.new_value
        log.append(dict(race_id=o.race_id, name_raw=o.name_raw, field=o.field, old="/".join(old) or "(blank)",
                        new=o.new_value or "(blank)", copies=int(m.sum()), reason=o.reason))
    return pd.DataFrame(log, columns=["race_id", "name_raw", "field", "old", "new", "copies", "reason"])


# ------------------------------------------------------------------ clean
def clean_results(res: pd.DataFrame, races: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    res = res.merge(races[["copy", "season", "date", "sex", "meet_id", "meet_type"]], on="copy", how="left")
    t = pd.to_numeric(res["time_s"], errors="coerce")
    bad = t.notna() & ((t < TIME_MIN) | (t > TIME_MAX))
    stats = {"times_blanked": int(bad.sum()),
             "times_blanked_examples": res.loc[bad, ["race_id", "name_raw", "time_s"]].head(12).values.tolist()}
    res.loc[bad, "time_s"] = ""
    res["status"] = res["status"].str.upper().str.strip().replace("", "FIN")
    # name tidy: bibs, eligibility codes, trailing numbers, mis-decoded UTF-8 out of the name fields
    # (xc_data/parse/formats/names.py); after the overrides, which match the name as printed
    tidied = [tidy_name(n, f, l) for n, f, l in zip(res["name_raw"], res["first"], res["last"])]
    stats["names_tidied"] = int(sum(t != (n, f, l) for t, n, f, l in
                                    zip(tidied, res["name_raw"], res["first"], res["last"])))
    res["name_raw"], res["first"], res["last"] = ([t[i] for t in tidied] for i in range(3))
    res["name_key"] = ma.repair_garbled(
        pd.Series([ma.name_key(n, f, l) for n, f, l in zip(res["name_raw"], res["first"], res["last"])],
                  index=res.index), res["sex"])
    return res, stats


ATLANTIC = {"NS", "NB", "PE", "NL"}


def load_meet_aliases(path: Path) -> list[tuple[str, str, str]]:
    """data/ref/team_meet_aliases.csv -> [(race_id prefix, normalised alias, team_code)].
    A blank team_code means the string is NOT a U SPORTS team at those races (it beats xc_data/teams.py's meet rules,
    e.g. 'U OF C ATHLE' at the Stewart Cup = the U of C athletics club)."""
    if not path.exists():
        return []
    d = pd.read_csv(path, dtype=str, keep_default_na=False)
    codes = set(team_info()) | {""}
    bad = sorted(set(d["team_code"]) - codes)
    if bad:
        raise ValueError(f"{path.name}: unknown team codes {bad}")
    return list(zip(d["race_pattern"], d["alias_normalised"], d["team_code"]))


def recompute_teams(res: pd.DataFrame, meets: pd.DataFrame, meet_aliases=()) -> pd.DataFrame:
    prov = meets["location"].str.extract(r",\s*([A-Z]{2})\s*$")[0]
    atl = set(meets.loc[prov.isin(ATLANTIC) | (meets["conference"] == "AUS"), "meet_id"])
    out = []
    for rid, tr, mid, mt in zip(res["race_id"], res["team_raw"], res["meet_id"], res["meet_type"]):
        hit = [c for pat, a, c in meet_aliases if rid.startswith(pat) and normalise_team(tr) == a] if meet_aliases else []
        if hit:
            out.append((hit[0], 1, "meet_alias") if hit[0] else ("", 0, "meet_alias_nonus"))
        elif rid.endswith("-col"):
            # collegial race: 'Sherbrooke', 'Trois-Rivieres' ... are cegeps here (CCAA deferred)
            out.append(("", 0, "collegial_race"))
        else:
            out.append(resolve_team(tr, mid, mt, "ATL" if mid in atl else ""))
    res["old_code"], res["old_isu"] = res["team_code"], res["is_usports"]
    res["team_code"] = [o[0] for o in out]
    res["isu"] = [o[1] for o in out]          # 1 / 0 / None (ambiguous)
    res["team_how"] = [o[2] for o in out]
    return res


# ------------------------------------------------------------------ part-scoped team strings
def load_part_aliases(root: Path = PROJECT) -> dict[str, list[dict]]:
    """EXTERNAL_PARTS' team_aliases_proposed.csv -> {part: [{alias, code, isu, regex, row}]} (rows with apply = 1).

    Columns team_raw, team_code, is_usports, meet_regex (re.search on the meet_id; blank = every race of the part),
    apply (1 = use; 0 = not applied, e.g. club strings such as UVic Track Club / U of C Athletics), evidence.
    The rules touch only that part's rows."""
    codes = set(team_info())
    out = {}
    for part, ext in EXTERNAL_PARTS.items():
        f = root / ext / "team_aliases_proposed.csv"
        if not f.exists():
            continue
        d = pd.read_csv(f, dtype=str, keep_default_na=False)
        rules = []
        for i, r in d.iterrows():
            if r["apply"].strip() != "1":
                continue
            isu = int(r["is_usports"])
            code = r["team_code"] if isu == 1 else ""
            if isu == 1 and code not in codes:
                raise ValueError(f"{f.name} row {i + 2}: unknown team code {code!r}")
            rules.append(dict(alias=normalise_team(r["team_raw"]), code=code, isu=isu,
                              regex=re.compile(r["meet_regex"]) if r["meet_regex"].strip() else None, row=i + 2))
        out[part] = rules
    return out


def apply_part_aliases(res: pd.DataFrame, rules: dict[str, list[dict]]) -> Counter:
    """In place, after recompute_teams: the part's own team rules (first matching rule wins)."""
    stats = Counter()
    for part, rr in rules.items():
        for i in res.index[res["part"] == part]:
            if res.at[i, "race_id"].endswith("-col"):
                continue
            key = normalise_team(res.at[i, "team_raw"])
            for r in rr:
                if r["alias"] == key and (r["regex"] is None or r["regex"].search(res.at[i, "meet_id"])):
                    res.at[i, "team_code"], res.at[i, "isu"], res.at[i, "team_how"] = r["code"], r["isu"], "proposed_alias"
                    stats[f"{part}_proposed_alias_isu{r['isu']}"] += 1
                    break
    return stats


def apply_inferred_teams(res: pd.DataFrame, races: pd.DataFrame, team_log: pd.DataFrame | None = None) -> dict:
    """In place, after fill_teams: INFERRED_TEAM_PARTS rows with no team string that the merge's same-season rule
    left non-U SPORTS keep the parser's name-matched team (team_how 'team_inferred'). The parser's code is never
    used against the merge: a row the merge resolved to another school is counted (and keeps the merge's school).
    team_log rows of the filled rows with status weak (one other race, same school) become 'team_inferred'; a
    conflict stays on the review list."""
    kept = set(races.loc[races["copy"] == races["chosen"], "copy"])
    base = (res["part"].isin(INFERRED_TEAM_PARTS) & res["copy"].isin(kept)
            & (res["team_raw"].map(normalise_team) == "") & (res["old_isu"].astype(str) == "1") & (res["old_code"] != ""))
    agree = base & (res["isu"] == 1) & (res["team_code"] == res["old_code"])
    disagree = base & (res["isu"] == 1) & (res["team_code"] != res["old_code"])
    fill = base & (res["isu"] == 0)
    res.loc[fill, "team_code"] = res.loc[fill, "old_code"]
    res.loc[fill, "isu"] = 1
    res.loc[fill, "team_how"] = "team_inferred"
    stats = dict(parser_inferred_rows=int(base.sum()), merge_rule_same_school=int(agree.sum()),
                 merge_rule_other_school=int(disagree.sum()), filled_team_inferred=int(fill.sum()))
    if team_log is not None and len(team_log):
        filled = set(res.index[fill])
        m = team_log["row"].isin(filled) & (team_log["status"] == "weak")
        same = pd.Series([r in filled and res.at[r, "team_code"] == c
                          for r, c in zip(team_log["row"], team_log["team_code"])], index=team_log.index, dtype=bool)
        m &= same
        team_log.loc[m, "status"] = "team_inferred"
        stats["review_weak_items_cleared"] = int(m.sum())
        stats["review_conflicts_kept"] = int((team_log["row"].isin(filled)
                                              & team_log["status"].isin(["conflict", "conflict_adjacent"])).sum())
    return stats


def team_inferred_flags(tbl: pd.DataFrame, out: pd.DataFrame) -> pd.Series:
    """races.csv `team_inferred`: 1 when the race has no team column (under half the rows carry a team string) and
    at least one U SPORTS runner's school comes from a name match (team_how team_inferred / same_season /
    adjacent_season)."""
    share = out.groupby("race_id")["team_raw"].apply(lambda x: (x.map(normalise_team) != "").mean())
    nm = out[(out["is_usports"] == 1) & out["team_how"].isin(NAME_MATCH_HOW)].groupby("race_id").size()
    return pd.Series([int(share.get(r, 1.0) < 0.5 and nm.get(r, 0) > 0) for r in tbl["race_id"]], index=tbl.index)


# ------------------------------------------------------------------ duplicates
def _copy_stats(res: pd.DataFrame) -> pd.DataFrame:
    g = res.groupby("copy")
    fin = res[res["status"] == "FIN"]
    s = pd.DataFrame({
        "c_rows": g.size(),
        "n_fin": fin.groupby("copy").size(),
        "team_share": g["team_raw"].apply(lambda x: (x.str.strip() != "").mean()),
        "time_share": g["time_s"].apply(lambda x: (x != "").mean()),
    }).fillna(0)
    return s


def find_duplicates(races: pd.DataFrame, res: pd.DataFrame):
    """Pairs of copies that hold the same runners with the same times."""
    sub = res[(res["name_key"] != "") & (res["status"] == "FIN")]
    times = {c: dict(zip(g["name_key"], pd.to_numeric(g["time_s"], errors="coerce")))
             for c, g in sub.groupby("copy")}
    idx = defaultdict(set)
    for c, d in times.items():
        for k in d:
            idx[k].add(c)
    shared = Counter()
    for k, cs in idx.items():
        if len(cs) > 40:
            continue
        cs = sorted(cs)
        for i in range(len(cs)):
            for j in range(i + 1, len(cs)):
                shared[(cs[i], cs[j])] += 1
    info = races.set_index("copy")
    pairs = []
    for (a, b), n in sorted(shared.items()):
        if n < 5 or info.at[a, "sex"] != info.at[b, "sex"]:
            continue
        da, db = times[a], times[b]
        small = min(len(da), len(db))
        common = set(da) & set(db)
        both_t = [k for k in common if pd.notna(da[k]) and pd.notna(db[k])]
        if both_t:
            match = sum(abs(da[k] - db[k]) <= TIME_TOL for k in both_t) + (len(common) - len(both_t))
        else:
            match = len(common)
        share = match / small
        if share < DUP_SHARE:
            continue
        ddays = abs((pd.Timestamp(info.at[a, "date"]) - pd.Timestamp(info.at[b, "date"])).days)
        pairs.append(dict(a=a, b=b, shared=len(common), matched=match, share=round(share, 3),
                          n_a=len(da), n_b=len(db), days_apart=ddays, timed=bool(both_t),
                          season_a=info.at[a, "season"], season_b=info.at[b, "season"]))
    return pd.DataFrame(pairs, columns=["a", "b", "shared", "matched", "share", "n_a", "n_b", "days_apart",
                                        "timed", "season_a", "season_b"])


def compare_copies(res: pd.DataFrame, chosen: str, alt: str, top: int = 20) -> dict:
    a = res[(res["copy"] == chosen) & (res["status"] == "FIN")].copy()
    b = res[(res["copy"] == alt) & (res["status"] == "FIN")].copy()
    for d in (a, b):
        d["pl"] = pd.to_numeric(d["place"], errors="coerce")
        d["t"] = pd.to_numeric(d["time_s"], errors="coerce")
    a = a.sort_values("pl").head(top)
    bb = b.drop_duplicates("name_key").set_index("name_key")
    missing, place_diff, time_diff, ex = 0, 0, 0, []
    for r in a.itertuples():
        if r.name_key not in bb.index:
            missing += 1
            ex.append(f"{r.name_raw} (#{r.place}) not in alt")
            continue
        o = bb.loc[r.name_key]
        if pd.notna(r.pl) and pd.notna(o["pl"]) and r.pl != o["pl"]:
            place_diff += 1
            if len(ex) < 4:
                ex.append(f"{r.name_raw} place {int(r.pl)} vs {int(o['pl'])}")
        if pd.notna(r.t) and pd.notna(o["t"]) and abs(r.t - o["t"]) > 1.0:
            time_diff += 1
            if len(ex) < 4:
                ex.append(f"{r.name_raw} time {r.t:.1f} vs {o['t']:.1f}")
    return dict(top=len(a), missing=missing, place_diff=place_diff, time_diff=time_diff, examples="; ".join(ex[:4]))


def resolve_duplicates(races, res, pairs):
    """Group copies (union-find over same-race pairs), choose one per group."""
    st = _copy_stats(res)
    races = races.join(st, on="copy")
    for c in ("c_rows", "n_fin", "team_share", "time_share"):
        races[c] = races[c].fillna(0)
    same_race = pairs[pairs["days_apart"] <= 3] if len(pairs) else pairs
    cross = pairs[pairs["days_apart"] > 3] if len(pairs) else pairs
    parent = {c: c for c in races["copy"]}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for r in same_race.itertuples():
        parent[find(r.a)] = find(r.b)
    races["group"] = races["copy"].map(find)
    info = races.set_index("copy")
    decisions = []
    chosen_of = {}
    for g, gr in races.groupby("group", sort=True):
        if len(gr) == 1:
            chosen_of[gr["copy"].iat[0]] = gr["copy"].iat[0]
            continue
        biggest = gr["n_fin"].max()
        full = gr[gr["n_fin"] >= 0.8 * biggest]          # smaller copies are division re-listings
        def score(r):
            return ({"ok": 2, "partial": 1}.get(r.parse_status, 0), r.team_share >= 0.5, r.time_share >= 0.5,
                    r.n_fin, PART_PREF.get(r.part, 0), r.copy)
        best = max(full.itertuples(), key=score)
        for r in gr.itertuples():
            chosen_of[r.copy] = best.copy
        alts = [c for c in gr["copy"] if c != best.copy]
        for c in alts:
            cmp = compare_copies(res, best.copy, c)
            why = ("division re-listing (subset)" if info.at[c, "n_fin"] < 0.8 * biggest else "same race, other copy")
            decisions.append(dict(chosen=best.copy, dropped=c, reason=why,
                                  chosen_status=best.parse_status, dropped_status=info.at[c, "parse_status"],
                                  chosen_n=int(best.n_fin), dropped_n=int(info.at[c, "n_fin"]), **cmp))
    races["chosen"] = races["copy"].map(chosen_of)
    return races, pd.DataFrame(decisions), cross


# ------------------------------------------------------------------ team filling
def build_evidence(good: pd.DataFrame) -> dict:
    """(sex, name_key, season) -> {team_code: set(race_id)} from rows whose team came from the alias table."""
    ev: dict = defaultdict(lambda: defaultdict(set))
    for s, k, season, c, rid in zip(good["sex"], good["name_key"], good["season"], good["team_code"], good["race_id"]):
        if k:
            ev[(s, k, str(season))][c].add(rid)
    return ev


def same_season_team(evidence: dict, sex: str, key: str, season, race_id: str, champ_races: set):
    """Same-season team rule. Returns (team_code, status, evidence text).

    resolved: one school, seen in >= 2 other races that season or in that season's conference final / Nationals;
    weak:     one school, but only one other (non-championship) race -> left blank, flagged;
    conflict: the name is on more than one school that season (two people, or bad data) -> left blank, flagged;
    none:     no other race that season.
    Only the same season is ever used (transfers make other seasons unsafe).
    """
    got = evidence.get((sex, key, str(season)), {})
    got = {c: {r for r in rs if r != race_id} for c, rs in got.items()}
    got = {c: rs for c, rs in got.items() if rs}
    if not got:
        return "", "none", ""
    text = "; ".join(f"{c}: {', '.join(sorted(rs))}" for c, rs in sorted(got.items()))
    if len(got) > 1:
        return "", "conflict", text
    code, rs = next(iter(got.items()))
    if len(rs) >= 2 or rs & champ_races:
        return code, "resolved", text
    # A single same-season race is confirmed by the season before or after.
    # Same school next door -> resolved; a different school next door -> conflict_adjacent; nothing -> weak.
    adj = {}
    for s in adjacent_seasons(season):          # 2019 and 2021 are adjacent (no 2020 season)
        for c, rs2 in evidence.get((sex, key, str(s)), {}).items():
            adj.setdefault(c, set()).update(rs2)
    if adj:
        text += " | adjacent seasons: " + "; ".join(f"{c}: {', '.join(sorted(r))}" for c, r in sorted(adj.items()))
        if set(adj) == {code}:
            return code, "resolved_adjacent", text
        return "", "conflict_adjacent", text
    return code, "weak", text


def adjacent_only(evidence: dict, sex: str, key: str, season) -> set:
    """Schools the name raced for in the season before or after (alias-mapped rows only)."""
    out = set()
    for s in adjacent_seasons(season):
        out |= set(evidence.get((sex, key, str(s)), {}))
    return out


def fill_teams(res: pd.DataFrame, races: pd.DataFrame, decisions: pd.DataFrame,
               extra_evidence: pd.DataFrame | None = None) -> dict:
    """In place: fill blank / ambiguous / US-unsafe teams. Returns stats.

    extra_evidence: alias-mapped rows from another merge (the 2010-19 merge, for the 2021+ merge),
    used only as evidence (never changed); columns sex, name_key, season, team_code, race_id.
    team_how 'hc' (test seasons: an RSEQ 'HC' hors-concours row with no school) goes through the same-season rule
    like an ambiguous string, but an unresolved one stays non-U SPORTS (no championship-entrant fallback)."""
    stats = Counter()
    kept = set(races.loc[races["copy"] == races["chosen"], "copy"])
    # 1) from another copy of the same race
    if len(decisions):
        for d in decisions.itertuples():
            alt = res[(res["copy"] == d.dropped) & (res["isu"] == 1) & (res["team_code"] != "")]
            if alt.empty:
                continue
            m = dict(zip(alt["name_key"], zip(alt["team_raw"], alt["team_code"])))
            no_team = res["team_raw"].str.strip() == ""
            if d.dropped.split(":", 1)[0] in TEAM_SOURCE_PARTS:     # a full-name copy also fixes truncated strings
                no_team |= (res["isu"] != 1) & res["team_how"].isin(["blank", "ambiguous", "none"])
            tgt = res.index[(res["copy"] == d.chosen) & no_team & res["name_key"].isin(m)]
            for i in tgt:
                tr, code = m[res.at[i, "name_key"]]
                res.at[i, "team_raw_filled"] = tr
                res.at[i, "team_code"], res.at[i, "isu"], res.at[i, "team_how"] = code, 1, "other_copy"
                stats["other_copy"] += 1
    # 2) same-season name history: the athlete's other races in the SAME season,
    #    mapped by the alias table, must point to one school; never borrow from another season.
    kept_mask = res["copy"].isin(kept)
    good = res[kept_mask & (res["isu"] == 1) & (res["team_code"] != "") & (res["meet_type"] != "us_meet")
               & res["team_how"].isin(["alias", "variant", "prefix", "override", "other_copy", "guest_prefix",
                                            "class_tag", "meet_alias", "official_team_pdf", "proposed_alias"])]
    ev_rows = good if extra_evidence is None else pd.concat([extra_evidence, good])
    evidence = build_evidence(ev_rows)
    champ_races = set(res.loc[res["meet_type"].isin(["conference", "nationals"]), "race_id"])
    # share of rows with a real team string (a bare number is a bib in the team column, not a team)
    copy_team_share = res.groupby("copy")["team_raw"].apply(lambda x: (x.map(normalise_team) != "").mean())
    champs = res["meet_type"].isin(["conference", "nationals"])
    log = []
    for i in res.index[kept_mask & (res["meet_type"] != "us_meet") & res["team_how"].isin(["blank", "ambiguous", "hc"])]:
        how = res.at[i, "team_how"]
        if how == "blank" and not (champs[i] or copy_team_share[res.at[i, "copy"]] < 0.5):
            continue      # a blank team inside a race that has teams: unattached
        code, status, ev = same_season_team(evidence, res.at[i, "sex"], res.at[i, "name_key"], res.at[i, "season"],
                                            res.at[i, "race_id"], champ_races)
        log.append(dict(row=i, race_id=res.at[i, "race_id"], athlete=res.at[i, "name_raw"],
                        team_raw=res.at[i, "team_raw"], status=status, team_code=code, evidence=ev))
        if status in ("resolved", "resolved_adjacent"):
            res.at[i, "team_code"], res.at[i, "isu"], res.at[i, "team_how"] = code, 1, ("same_season" if status == "resolved" else "adjacent_season")
            stats[f"same_season_{how}"] += 1
        elif champs[i] and how != "hc":
            # every entrant of a conference final / Nationals is a U SPORTS athlete; team stays unknown
            res.at[i, "isu"], res.at[i, "team_how"] = 1, f"champs_entrant_{how}"
            stats[f"champs_unknown_{how}"] += 1
        else:
            stats[f"unresolved_{how}_{status}"] += 1
    # 3) US meets: unsafe aliases confirmed by the athletes themselves (same season) or by co-occurring teammates.
    #    Evidence here also counts US-meet rows whose string is explicit and safe ('Carleton University' at
    #    St. Lawrence), which the Canadian-only evidence above leaves out.
    us_safe = res[kept_mask & (res["isu"] == 1) & (res["team_code"] != "") & (res["meet_type"] == "us_meet")
                  & res["team_how"].isin(["alias", "variant", "meet_alias"])]
    evidence = build_evidence(pd.concat([ev_rows, us_safe]))
    unsafe = res.index[kept_mask & (res["team_how"] == "unsafe")]
    grp = defaultdict(list)
    for i in unsafe:
        grp[(res.at[i, "copy"], normalise_team(res.at[i, "team_raw"]))].append(i)
    for (copy, key), idx in sorted(grp.items()):
        cand = res.at[idx[0], "team_code"]
        found, against, adj_only = {}, 0, 0
        for i in idx:
            code, status, ev = same_season_team(evidence, res.at[i, "sex"], res.at[i, "name_key"], res.at[i, "season"],
                                                res.at[i, "race_id"], champ_races)
            if status in ("resolved", "resolved_adjacent", "weak") and code == cand:
                found[i] = (status, ev)
            elif status in ("resolved", "resolved_adjacent", "weak", "conflict", "conflict_adjacent"):
                against += 1
            elif status == "none" and adjacent_only(evidence, res.at[i, "sex"], res.at[i, "name_key"],
                                                     res.at[i, "season"]) == {cand}:
                adj_only += 1
        # The base rule (>= 2 and >= half confirmed) misses uOttawa at the NY meets and Victoria at
        # the 2013 Charles Bowles, where many runners were first-years with no other race. Also accept >= 3
        # same-season confirmations when no runner points to another school and at least a third of the
        # string's runners are this school in the same or an adjacent season (adjacent seasons only support:
        # they never confirm a team on their own).
        old_rule = len(found) >= 2 and len(found) >= 0.5 * len(idx)
        new_rule = len(found) >= 3 and against == 0 and (len(found) + adj_only) >= len(idx) / 3
        if old_rule or new_rule:
            for i in idx:
                res.at[i, "isu"], res.at[i, "team_how"] = 1, "teammates"
                st, ev = found.get(i, ("teammate", f"{len(found)}/{len(idx)} '{res.at[i, 'team_raw']}' runners in this "
                                                    f"race are {cand} in Canadian races this season"))
                log.append(dict(row=i, race_id=res.at[i, "race_id"], athlete=res.at[i, "name_raw"],
                                team_raw=res.at[i, "team_raw"], status="resolved_us_teammates", team_code=cand,
                                evidence=ev))
            stats["us_unsafe_resolved_teammates"] += len(idx)
            if not old_rule:
                stats["us_unsafe_resolved_teammates_new_rule"] += len(idx)
        else:
            for i in idx:
                st, ev = found.get(i, ("none", ""))
                if st in ("resolved", "resolved_adjacent"):
                    res.at[i, "isu"], res.at[i, "team_how"] = 1, "same_season"
                    stats["us_unsafe_resolved_same_season"] += 1
                    log.append(dict(row=i, race_id=res.at[i, "race_id"], athlete=res.at[i, "name_raw"],
                                    team_raw=res.at[i, "team_raw"], status="resolved_us", team_code=cand, evidence=ev))
                else:
                    res.at[i, "team_code"] = ""
                    stats["us_unsafe_left_unmapped"] += 1
    stats["log"] = pd.DataFrame(log, columns=["row", "race_id", "athlete", "team_raw", "status", "team_code", "evidence"])
    res["isu"] = res["isu"].fillna(0).astype(int)
    res.loc[res["isu"] == 0, "team_code"] = ""
    return dict(stats)


# ------------------------------------------------------------------ official team PDFs (2017 Nationals)
TEAM_PDFS = {   # race_id -> racedaytiming team-results PDF: the html copy has no team column
    "2017-usports-cross-country-championship-F": "data/raw/gapfill/u-sports-xc-2017-equipe-f.pdf",
    "2017-usports-cross-country-championship-M": "data/raw/gapfill/u-sports-xc-2017-equipe-m.pdf",
}
_TEAM_HDR = re.compile(r"^\d+\.\s+\d+\s+(.+?)\s+\(\s*\d")
_TEAM_RUNNER = re.compile(r"^\d+\s+(?:\(\s*\d+\)|\d+)\s+(.+?)\s+(\d{1,2}):(\d{2}(?:\.\d+)?)$")
PDF_TIME_TOL = 2.0     # the html copy rounds up to whole seconds


def parse_team_text(text: str) -> list[dict]:
    """Team blocks of a racedaytiming team-results printout -> [{team, name, time_s}]."""
    out, team = [], None
    for line in text.splitlines():
        line = line.strip()
        h = _TEAM_HDR.match(line)
        if h:
            team = h.group(1).strip()
            continue
        r = _TEAM_RUNNER.match(line)
        if r and team:
            out.append(dict(team=team, name=r.group(1).strip(), time_s=int(r.group(2)) * 60 + float(r.group(3))))
    return out


def parse_team_pdf(path: Path) -> list[dict]:
    import pdfplumber
    with pdfplumber.open(path) as pdf:
        return parse_team_text("\n".join(p.extract_text() or "" for p in pdf.pages))


def fill_from_team_pdfs(res: pd.DataFrame, root: Path = PROJECT, pdfs: dict | None = None,
                        parsed: dict | None = None) -> tuple[pd.DataFrame, list[str]]:
    """In place: give rows of the races in `pdfs` the team their official team-results PDF lists.

    A PDF runner matches a row of the race with the same name key and a time within PDF_TIME_TOL s; failing
    that, the one row within the time tolerance whose name is a close typo (edit distance <= 2) or shares the
    surname. Runners not on a scoring team are not in the PDF and keep whatever the other rules give them.
    `parsed` ({race_id: [rows]}) skips reading the PDF (tests)."""
    pdfs = TEAM_PDFS if pdfs is None else pdfs
    log, problems = [], []
    for rid, rel in pdfs.items():
        idx = res.index[res["race_id"] == rid]
        if not len(idx):
            continue
        if parsed is not None and rid in parsed:
            runners = parsed[rid]
        else:
            f = root / rel
            if not f.exists():
                problems.append(f"`{rel}`: team PDF missing; `{rid}` teams left to the same-season rule")
                continue
            runners = parse_team_pdf(f)
        sub = res.loc[idx]
        t = pd.to_numeric(sub["time_s"], errors="coerce")
        used = set()
        for r in runners:
            k = ma.name_key(r["name"])
            near = (t - r["time_s"]).abs() <= PDF_TIME_TOL
            hit = sub.index[(sub["name_key"] == k) & (near | t.isna())]
            how = "name+time"
            if len(hit) != 1:
                last = ma.name_parts(r["name"])[1]
                fuzzy = [i for i in sub.index[near] if i not in used and (
                    ma.lev(sub.at[i, "name_key"], k, 3) <= 2 or ma.name_parts(sub.at[i, "name_raw"], sub.at[i, "first"],
                                                                                sub.at[i, "last"])[1] == last)]
                hit, how = (fuzzy, "time+close name") if len(fuzzy) == 1 else ([], "")
            if len(hit) != 1:
                log.append(dict(race_id=rid, pdf_name=r["name"], pdf_team=r["team"], pdf_time=round(r["time_s"], 2),
                                row_name="", status="not matched"))
                continue
            i = hit[0]
            used.add(i)
            code, isu, _ = resolve_team(r["team"], res.at[i, "meet_id"], res.at[i, "meet_type"])
            if isu != 1:
                log.append(dict(race_id=rid, pdf_name=r["name"], pdf_team=r["team"], pdf_time=round(r["time_s"], 2),
                                row_name=res.at[i, "name_raw"], status="team string not in the alias table"))
                continue
            res.at[i, "team_raw"] = r["team"]
            res.at[i, "team_code"], res.at[i, "isu"], res.at[i, "team_how"] = code, 1, "official_team_pdf"
            log.append(dict(race_id=rid, pdf_name=r["name"], pdf_team=r["team"], pdf_time=round(r["time_s"], 2),
                            row_name=res.at[i, "name_raw"], status=f"matched ({how})", team_code=code, row=i))
    cols = ["race_id", "pdf_name", "pdf_team", "pdf_time", "row_name", "status", "team_code", "row"]
    return pd.DataFrame(log, columns=cols), problems


# ------------------------------------------------------------------ review decisions
def load_decisions(path: Path) -> dict:
    import json
    if not path.exists():
        return {}
    d = json.loads(path.read_text() or "{}")
    return {k: v for k, v in d.items() if isinstance(v, dict) and v.get("choice")}


PAIR_KINDS_PREFIX = ("fuzzy_", "auto_merged_")
TEAM_KINDS = ("team_unresolved_conflict", "team_unresolved_conflict_adjacent", "team_unresolved_weak",
              "team_unknown_ambiguous")


def plan_decisions(decisions: dict, review: pd.DataFrame) -> dict:
    """Turn {item_id: {choice, team?}} into actions, using the pre-decision review list.

    team: [(kind, sex, key, target, team_code)]; same / different: frozensets of person ids;
    split_transfer: (sex, key, season, team); unsure: set of item ids; log rows for the report."""
    by_id = review.set_index("item_id")
    codes = set(team_info())
    plan = dict(team=[], same=set(), different=set(), split_transfer=set(), unsure=set(), log=[])
    for iid, d in sorted(decisions.items()):
        choice = d.get("choice")
        if iid not in by_id.index:
            plan["log"].append(dict(item_id=iid, kind="", choice=choice, applied="orphaned: no such review item"))
            continue
        r = by_id.loc[iid]
        kind, applied = r["kind"], ""
        if choice == "unsure":
            plan["unsure"].add(iid)
            applied = "kept automatic result, athlete flagged unverified"
        elif choice == "unknown":
            applied = "team left blank"
        elif choice == "team":
            code = d.get("team", "")
            if kind not in TEAM_KINDS:
                applied = "not applied: team choice on a link item"
            elif code not in codes:
                applied = f"not applied: unknown team code {code!r}"
            else:
                plan["team"].append((kind, r["sex"], r["key"], r["target"], code))
                applied = f"team set to {code}"
        elif choice in ("same", "different"):
            if kind.startswith(PAIR_KINDS_PREFIX) and r["pair"]:
                pair = frozenset(x.strip() for x in r["pair"].split("|"))
                plan[choice].add(pair)
                applied = "linked" if choice == "same" else "kept apart"
            elif kind == "transfer_after_gap" and choice == "different":
                m = re.search(r"-> (\d{4}):(\S+)$", r["evidence"])
                plan["split_transfer"].add((r["sex"], r["key"], int(m.group(1)), m.group(2)))
                applied = "split at the transfer"
            elif choice == "same" and kind in ("transfer_after_gap",):
                applied = "already linked"
            else:
                applied = (f"recorded only: '{choice}' on a {kind} item has no automatic action "
                           "(add a row to data/ref/athlete_link_overrides.csv)")
        else:
            applied = f"not applied: unknown choice {choice!r}"
        plan["log"].append(dict(item_id=iid, kind=kind, choice=choice + (f" {d.get('team')}" if choice == "team" else ""),
                                applied=applied))
    return plan


def apply_team_decisions(out: pd.DataFrame, plan: dict) -> int:
    """In place on the merged rows: set the decided team on the runner's blank-team U SPORTS rows."""
    n = 0
    names = team_info()
    for kind, sex, key, target, code in plan["team"]:
        m = (out["sex"] == sex) & (out["name_key"] == key) & (out["team_code"] == "")
        if target.startswith("race:"):
            m &= out["race_id"] == target[5:]
        elif target.startswith("season:"):
            m &= (out["season"].astype(str) == target[7:]) & (out["is_usports"] == 1)
        else:
            continue
        out.loc[m, "team_code"] = code
        out.loc[m, ["is_usports", "isu"]] = 1
        out.loc[m, "league"] = "USPORTS"
        out.loc[m, "team_how"] = "review_decision"
        n += int(m.sum())
    return n


def review_targets(rv: pd.DataFrame) -> pd.Series:
    """Machine target of each review row (what a team decision applies to)."""
    tgt = []
    for k, e in zip(rv["kind"], rv["evidence"]):
        if k.startswith("team_unresolved_"):
            tgt.append("race:" + e.split(":", 1)[0])
        elif k == "team_unknown_ambiguous":
            tgt.append("season:" + e[:4])
        else:
            tgt.append("")
    return pd.Series(tgt, index=rv.index)


# ------------------------------------------------------------------ rated flag
def rated_flags(races: pd.DataFrame, res: pd.DataFrame) -> pd.DataFrame:
    fin = res[(res["status"] == "FIN") & (res["is_usports"] == 1)]
    n_us = fin.groupby("race_id")["athlete_id"].nunique()
    n_teams = fin[fin["team_code"] != ""].groupby("race_id")["team_code"].nunique()
    rated, reason = [], []
    for r in races.itertuples():
        n = int(n_us.get(r.race_id, 0))
        nt = int(n_teams.get(r.race_id, 0))
        if r.parse_status not in ("ok", "partial") or not r.has_results:
            rated.append(0); reason.append(f"no results ({r.parse_status})")
        elif INTRASQUAD_RE.search(r.meet_id):
            rated.append(0); reason.append("single-team intrasquad / time trial")
        elif n < MIN_USPORTS:
            rated.append(0); reason.append(f"fewer than {MIN_USPORTS} U SPORTS finishers ({n})")
        else:
            rated.append(1); reason.append("")
    races = races.copy()
    races["rated"], races["rated_reason"] = rated, reason
    races["n_usports"] = [int(n_us.get(r, 0)) for r in races["race_id"]]
    return races


# ------------------------------------------------------------------ main
def run(root: Path = PROJECT, write: bool = True) -> dict:
    meets, races, res, problems = load_parts(root)
    races = races[races["season"].astype(int).isin(SEASONS)].copy()
    res = res[res["copy"].isin(set(races["copy"]))].copy()
    ov = load_result_overrides(root / "data/ref/result_overrides.csv")
    ov = ov[ov["race_id"].isin(set(races["race_id"]))]       # rows for 2021-23 races are applied by merge_test.py
    override_log = apply_result_overrides(res, ov)
    res, clean_stats = clean_results(res, races)
    res = recompute_teams(res, meets, load_meet_aliases(root / "data/ref/team_meet_aliases.csv"))
    part_alias_stats = apply_part_aliases(res, load_part_aliases(root))
    res["team_raw_filled"] = ""
    pdf_log, pdf_problems = fill_from_team_pdfs(res, root)
    problems = problems + pdf_problems

    # season sanity
    season_issues = []
    for r in races.itertuples():
        if not r.race_id.startswith(f"{r.season}-"):
            season_issues.append(f"`{r.copy}`: race_id does not start with season {r.season}")
        if r.date[:4] != str(r.season):
            season_issues.append(f"`{r.copy}`: date {r.date} outside season {r.season}")
    fs = res.groupby("copy")["file_season"].first()
    for c, s in fs.items():
        if str(races.set_index("copy").at[c, "season"]) != s:
            season_issues.append(f"`{c}`: results file filed under {s}")

    pairs = find_duplicates(races, res)
    races, decisions, cross = resolve_duplicates(races, res, pairs)
    if len(cross):
        for r in cross.itertuples():
            season_issues.append(f"`{r.a}` and `{r.b}` share {r.matched} runners with matching times but are "
                                 f"{r.days_apart} days apart (seasons {r.season_a}/{r.season_b})")
    fill_stats = fill_teams(res, races, decisions)
    team_log = fill_stats.pop("log")
    fill_stats.update(part_alias_stats)
    fill_stats["inferred"] = apply_inferred_teams(res, races, team_log)

    kept = races[races["copy"] == races["chosen"]].copy()
    dropped = races[races["copy"] != races["chosen"]]
    assert kept["race_id"].is_unique, "two kept copies share a race_id"
    out = res[res["copy"].isin(set(kept["copy"]))].copy()
    out["is_usports"] = out["isu"].astype(int)
    out["league"] = out["is_usports"].map({1: "USPORTS", 0: "other"})
    out["source_part"] = out["part"]

    # team-change stats per part
    changed = out.assign(chg=(out["team_code"] != out["old_code"]) | (out["is_usports"].astype(str) != out["old_isu"]))
    change_stats = changed.groupby("part").agg(rows=("chg", "size"), changed=("chg", "sum"),
                                               to_usports=("is_usports", lambda s: int(((s == 1) & (changed.loc[s.index, "old_isu"] != "1")).sum())),
                                               to_other=("is_usports", lambda s: int(((s == 0) & (changed.loc[s.index, "old_isu"] == "1")).sum())))

    # athlete matching
    out["orig_index"] = out.index
    out = out.sort_values(["season", "date", "race_id", "row_in_file"], kind="mergesort").reset_index(drop=True)
    link_ov = ma.load_link_overrides(root / "data/ref/athlete_link_overrides.csv")
    m = ma.match(out, link_overrides=link_ov)
    out["athlete_id"] = m["athlete_id"].values

    rv = m["review"]
    tl = team_log.copy()
    tl["athlete_id"] = tl["row"].map(dict(zip(out["orig_index"], out["athlete_id"])))
    flag = tl[tl["status"].isin(["conflict", "conflict_adjacent", "weak"])]
    extra = pd.DataFrame(dict(kind="team_unresolved_" + flag["status"], sex=flag["row"].map(res["sex"]),
                              key=flag["row"].map(res["name_key"]), athlete_id=flag["athlete_id"].fillna(""),
                              evidence=flag["race_id"] + ": '" + flag["team_raw"] + "' left blank; same-season races: "
                              + flag["evidence"], needs_check=1))
    extra["pair"] = ""
    held = ma.unresolved_items(root / "data/ref/athlete_link_unresolved.csv", "dev", out["athlete_id"])
    rv_all = pd.concat([rv, extra, held], ignore_index=True).sort_values(
        ["needs_check", "kind", "sex", "key", "athlete_id"], ascending=[False, True, True, True, True],
        kind="mergesort").reset_index(drop=True)
    for c in ("kind", "sex", "key", "athlete_id", "evidence", "pair"):
        rv_all[c] = rv_all[c].fillna("").astype(str)
    rv_all["target"] = review_targets(rv_all)
    rv_all["item_id"] = [ma.item_id(*x) for x in zip(rv_all["kind"], rv_all["sex"], rv_all["key"],
                                                     rv_all["athlete_id"], rv_all["evidence"])]
    # review decisions: the review list above is the pre-decision one, so item ids stay stable;
    # decisions are applied on top and the matcher is rerun. No decisions -> nothing below changes the output.
    decisions = load_decisions(root / "data/interim/merged/review_decisions.json")
    plan, n_team_dec, unverified = None, 0, set()
    if decisions:
        plan = plan_decisions(decisions, rv_all)
        aid1 = out["athlete_id"].copy()
        n_team_dec = apply_team_decisions(out, plan)
        m = ma.match(out, link_overrides=link_ov, decisions=plan)
        out["athlete_id"] = m["athlete_id"].values
        by_id = rv_all.set_index("item_id")
        for iid in plan["unsure"]:
            r = by_id.loc[iid]
            ids = {x.strip() for f in (r["athlete_id"], r["pair"]) for x in f.split("|") if x.strip()}
            hit = out.loc[aid1.isin(ids), "athlete_id"]
            if hit.empty and r["target"].startswith("race:"):
                hit = out.loc[(out["race_id"] == r["target"][5:]) & (out["name_key"] == r["key"]), "athlete_id"]
            unverified |= set(hit)
    m["athletes"]["unverified"] = m["athletes"]["athlete_id"].isin(unverified).astype(int)
    rv_all["decision"] = rv_all["item_id"].map(lambda i: decisions.get(i, {}).get("choice", "") +
                                               (f" {decisions[i].get('team', '')}" if decisions.get(i, {}).get("choice") == "team" else ""))
    m["review"] = rv_all
    kept = rated_flags(kept, out)
    tbl = kept.copy()
    tbl["chosen_source"] = tbl["part"]
    alt = defaultdict(list)
    for d in dropped.itertuples():
        alt[d.chosen].append(d.copy)
    tbl["alt_sources"] = tbl["copy"].map(lambda c: "|".join(sorted(alt.get(c, []))))
    nrows = out.groupby("race_id").size()
    nfin = out[out["status"] == "FIN"].groupby("race_id").size()
    tbl["n_rows"] = tbl["race_id"].map(nrows).fillna(0).astype(int)
    tbl["n_finishers"] = tbl["race_id"].map(nfin).fillna(0).astype(int)
    tbl["team_inferred"] = team_inferred_flags(tbl, out)
    tbl = tbl.sort_values(["season", "date", "race_id"], kind="mergesort")
    race_cols = RACE_COLUMNS + ["rated", "rated_reason", "chosen_source", "alt_sources", "n_usports", "team_inferred"]

    res_cols = RESULT_COLUMNS + ["athlete_id", "league", "source_part", "team_how"]
    final = out.copy()
    final["season_sort"] = final["season"].astype(int)
    final = final[res_cols]
    # display-only profile_id (xc_data/profiles.py): athletes.csv only; athlete_id and results untouched
    m["athletes"], profile_counts = profiles.add_profile_ids(final, m["athletes"])

    result = dict(races=tbl[race_cols], results=final, athletes=m["athletes"], review=m["review"],
                  match_stats=m["stats"], problems=problems, season_issues=season_issues, decisions=decisions,
                  pairs=pairs, clean_stats=clean_stats, fill_stats=fill_stats, change_stats=change_stats,
                  all_races=races, out=out, team_log=team_log, meets=meets, usports_ids=m["usports_ids"],
                  override_log=override_log, pdf_log=pdf_log, decision_plan=plan, n_team_decisions=n_team_dec,
                  n_decisions=len(decisions), unverified=unverified, profile_counts=profile_counts)
    if write:
        mdir = root / "data/interim/merged"
        mdir.mkdir(parents=True, exist_ok=True)
        tbl[race_cols].to_csv(root / "data/meets/races.csv", index=False, lineterminator="\n")
        final.to_csv(mdir / "results.csv", index=False, lineterminator="\n")
        m["athletes"].to_csv(mdir / "athletes.csv", index=False, lineterminator="\n")
        m["review"].to_csv(mdir / "athlete_review.csv", index=False, lineterminator="\n")
        import hashlib
        md5 = hashlib.md5((mdir / "results.csv").read_bytes()).hexdigest()
        result["results_md5"] = md5
        (root / "data/meets/MERGE_REPORT.md").write_text(report(result) + f"\nresults.csv md5: `{md5}`\n"
                                                         + f"\nprofile_id (display only): {profile_counts}\n")
    return result


def backfill_links(out: pd.DataFrame, races: pd.DataFrame) -> pd.DataFrame:
    """Per season 2014-2016: U SPORTS athletes in rated races, and how many also raced 2010-2013."""
    rated = set(races.loc[races["rated"] == 1, "race_id"])
    u = out[(out["is_usports"] == 1) & (out["status"] == "FIN") & out["race_id"].isin(rated)].copy()
    u["s"] = u["season"].astype(int)
    first = u.groupby("athlete_id")["s"].min()
    tg = set(races.loc[races["race_type"].isin(["conference", "nationals"]) & (races["rated"] == 1), "race_id"])
    rows = []
    for s in (2014, 2015, 2016):
        ids = set(u.loc[u["s"] == s, "athlete_id"])
        tids = set(u.loc[(u["s"] == s) & u["race_id"].isin(tg), "athlete_id"])
        rows.append(dict(season=s, athletes=len(ids), with_2010_13_history=int((first[list(ids)] < 2014).sum()),
                         championship_entrants=len(tids),
                         entrants_with_2010_13_history=int((first[list(tids)] < 2014).sum())))
    return pd.DataFrame(rows)


# ------------------------------------------------------------------ report
def _md(df: pd.DataFrame) -> str:
    if df is None or len(df) == 0:
        return "(none)"
    cols = list(df.columns)
    lines = ["| " + " | ".join(map(str, cols)) + " |", "|" + "---|" * len(cols)]
    for r in df.itertuples(index=False):
        lines.append("| " + " | ".join(str(v).replace("|", "/") for v in r) + " |")
    return "\n".join(lines)


def report(R: dict) -> str:
    races, out, ath, rv = R["races"], R["out"], R["athletes"], R["review"]
    L = ["# MERGE_REPORT: U SPORTS XC 2010-2019", "",
         "Generated by `xc_data/merge.py` (rerun to regenerate; output is deterministic).", ""]
    parts = R["all_races"].groupby("part").size()
    L += ["## Inputs", "", "Race copies per part: " + ", ".join(f"{p} {n}" for p, n in parts.items()) + ".", ""]
    if R["problems"]:
        L += ["Input problems:", ""] + [f"- {p}" for p in R["problems"]] + [""]
    L += overrides_section(R)

    # races per season
    L += ["## Races per season", ""]
    g = races.groupby("season").agg(races=("race_id", "size"), rated=("rated", "sum"),
                                    rows=("n_rows", "sum"), usports_finishers=("n_usports", "sum")).reset_index()
    g["not_rated"] = g["races"] - g["rated"]
    L += [_md(g[["season", "races", "rated", "not_rated", "rows", "usports_finishers"]]), ""]
    rr = races[races["rated"] == 0].groupby(races["rated_reason"].str.replace(r"\(\d+\)", "(n)", regex=True)).size()
    L += ["Not-rated reasons: " + "; ".join(f"{k}: {v}" for k, v in rr.items()) + ".", ""]
    intr = races[races["rated_reason"].str.contains("intrasquad")]
    L += ["Intrasquads / time trials (kept, rated=0): " + ", ".join(f"`{r}`" for r in intr["race_id"]) + ".", ""]

    L += ["## Target races (conference champs and Nationals)", ""]
    meets = R["meets"].set_index("meet_id")
    tg = races[races["race_type"].isin(["conference", "nationals"]) |
               races["meet_id"].map(meets["meet_type"]).isin(["conference", "nationals"])].copy()
    tg["meet_type"] = tg["meet_id"].map(meets["meet_type"])
    tg["conf"] = tg["meet_id"].map(meets["conference"]).replace("", "-")
    tg = tg[["season", "meet_type", "conf", "race_id", "sex", "n_finishers", "n_usports", "rated", "chosen_source"]]
    L += [_md(tg.sort_values(["season", "meet_type", "conf", "sex"])), ""]
    exp = {(s, c) for s in SEASONS for c in ["AUS", "OUA", "RSEQ", "CW", "NAT"]}
    have = {(int(r.season), r.conf if r.meet_type == "conference" else "NAT") for r in tg.itertuples()}
    miss = sorted(exp - have)
    L += ["Missing target meets: " + ", ".join(f"{s} {c}" for s, c in miss) + ".", ""]

    # duplicates
    d = R["decisions"]
    L += ["## Duplicate resolution", "",
          f"Copies are the same race when at least {DUP_SHARE:.0%} of the smaller copy's finishers match the other "
          f"by name and time (within {TIME_TOL:.0f} s) and the dates are at most 3 days apart. One copy is kept: "
          "full copies before division re-listings, then ok over partial, then the copy with team names and "
          "times, then more finishers, then official PDF > html > OCR. The top 20 of the kept copy are compared "
          "with each dropped copy.", ""]
    if len(d):
        dd = d[["chosen", "dropped", "reason", "chosen_status", "dropped_status", "chosen_n", "dropped_n", "top",
                "missing", "place_diff", "time_diff", "examples"]]
        L += [_md(dd), ""]
    else:
        L += ["No duplicate copies found.", ""]
    L += ["## Season checks", ""]
    L += ([f"- {s}" for s in R["season_issues"]] or ["- No race appears under two seasons: every race_id, date and "
                                                      "results folder agrees with its season, and no two races in "
                                                      "different seasons share runners with matching times."]) + [""]
    rseq = races[races["meet_id"].str.contains("championnats-provinciaux") & races["season"].astype(str).isin(["2016", "2017"])]
    L += ["RSEQ 2016/2017 check (the known trap): " + "; ".join(
        f"`{r.race_id}` from {r.chosen_source} ({r.n_finishers} finishers)" for r in rseq.itertuples()) +
        ". The 2016 university races come from gapfill (official 2016 PDF, 2016 header, different winners from "
        "2017); the 2016-filed `5-unif`/`6-unih`/`sen` files were never parsed, and no 2016 race shares runners "
        "with matching times with a 2017 race.", ""]

    # cleaning
    cs = R["clean_stats"]
    L += ["## Cleaning", "", f"- time_s outside {TIME_MIN:.0f}-{TIME_MAX:.0f} s blanked: {cs['times_blanked']} rows "
          f"(e.g. {', '.join(f'{a} {b} {c}' for a, b, c in cs['times_blanked_examples'][:6])}).", ""]

    # teams
    tb = pd.read_csv(PROJECT / "data/ref/team_aliases.csv", dtype=str, keep_default_na=False)
    L += ["## Team table", "",
          f"`data/ref/team_aliases.csv`: {len(tb)} aliases for {tb.loc[tb.is_usports == '1', 'team_code'].nunique()} "
          f"U SPORTS codes; {int((tb.is_usports == '0').sum())} non-U SPORTS look-alikes (clubs, alumni, colleges); "
          f"{int((tb.is_usports == '').sum())} ambiguous strings resolved per athlete; "
          f"{int((tb.context == 'us_meet_unsafe').sum())} aliases marked us_meet_unsafe.", ""]
    how = out.groupby("team_how").size().sort_values(ascending=False)
    L += ["How each kept row's team was resolved: " + ", ".join(f"{k} {v}" for k, v in how.items()) + ".", ""]
    L += ["Filling: " + ", ".join(f"{k} {v}" for k, v in sorted(R["fill_stats"].items())) + ".", ""]
    tl = R["team_log"]
    L += ["### Truncated / blank / US-ambiguous teams resolved from the same season", "",
          "A truncated or ambiguous team string ('University o', 'University of', "
          "'Universite d', 'University d', 'U de M' ...), a blank team in a championship or a no-team-column "
          "race, or a US-meet alias like 'Western' is resolved per athlete from the same athlete's other races "
          "**in the same season** (rows mapped by the alias table). It is assigned when they point to one school "
          "in at least 2 other races, or in that season's conference final / Nationals. One non-championship "
          "race only = `weak`, two schools = `conflict`: both are left blank and listed in athlete_review.csv. "
          "Other seasons are never used. At a US meet, a team string is also confirmed when at least 2 and at "
          "least half of its runners are that school in Canadian races the same season (`resolved_us_teammates`).",
          ""]
    if len(tl):
        cnt = tl.groupby(["status"]).size().reset_index(name="rows")
        L += [_md(cnt), ""]
        n_res = int(tl["status"].str.startswith("resolved").sum())
        L += [f"Resolved rows: {n_res}; left unresolved: {int((~tl['status'].str.startswith('resolved')).sum())} "
              "(championship entrants among them keep is_usports=1 with a blank code).", ""]
        for title, pat in [("2016 AUS women ('University o', UNB or UPEI)", "2016-aus-cross-country-championships-F"),
                           ("2014 CIS men ('University of', the OCR parser assumed Saskatchewan)", "2014-cis-championships-M")]:
            sub = tl[tl["race_id"].str.startswith(pat)][["race_id", "athlete", "team_raw", "status", "team_code", "evidence"]]
            L += [f"**{title}:**", "", _md(sub), ""]
        full = tl[["race_id", "athlete", "team_raw", "status", "team_code", "evidence"]].sort_values(
            ["race_id", "athlete"], kind="mergesort")
        L += ["<details><summary>Full resolution log (every row)</summary>", "", _md(full), "", "</details>", ""]
    cst = R["change_stats"].reset_index()
    L += ["Rows whose team_code or is_usports changed when recomputed from team_raw (kept races):", "",
          _md(cst), ""]
    uk = out[(out["is_usports"] == 1) & (out["team_code"] == "")]
    L += [f"U SPORTS rows with unknown team: {len(uk)} (" + ", ".join(
        f"{k} {v}" for k, v in uk.groupby("race_id").size().sort_values(ascending=False).head(12).items()) + ").", ""]
    unm = out[(out["is_usports"] == 0) & (out["team_raw"].str.strip() != "")]
    top = unm.groupby(unm["team_raw"].map(normalise_team)).agg(
        rows=("race_id", "size"), meet_types=("meet_type", lambda s: "/".join(sorted(set(s))))).sort_values(
        "rows", ascending=False).head(40).reset_index().rename(columns={"team_raw": "team (normalised)"})
    L += ["### Unmapped team strings (top 40 by rows; is_usports=0)", "", _md(top), ""]

    # athletes
    ms = R["match_stats"]
    o = out.copy()
    o["season"] = o["season"].astype(int)
    us = o[o["is_usports"] == 1]
    per = us.groupby(["season", "sex"])["athlete_id"].nunique().unstack(fill_value=0)
    L += ["## Athletes", "", "Distinct U SPORTS athletes per season:", "", _md(per.reset_index()), ""]
    ns = us.groupby("athlete_id")["season"].nunique()
    L += [f"U SPORTS athletes: {len(ns)}; seen in 2+ seasons: {(ns >= 2).sum()} ({(ns >= 2).mean():.1%}); "
          f"in 4+ seasons: {(ns >= 4).sum()}; in more than 5 seasons: {(ns > 5).sum()}.",
          f"All athlete ids (incl. non-U SPORTS): {len(R['athletes'])}.", "",
          f"Matching: {ms['n_people_exact']} people after exact name linking; {ms['transfers']} transfers "
          f"(same name, new team, one candidate); {ms['within_race_dups']} same-race duplicate listings given their "
          f"own id; {ms['garbled_fixed']} rows with garbled characters repaired; auto-merged fuzzy pairs "
          f"{ms['n_auto']} ({', '.join(f'{k} {v}' for k, v in sorted(ms['auto_merged'].items()))}).", ""]
    rk = rv.groupby(["kind", "needs_check"]).size().reset_index(name="n")
    L += [f"Review list (`data/interim/merged/athlete_review.csv`): {int(rv['needs_check'].sum())} items need a check, "
          f"{int((rv['needs_check'] == 0).sum())} are logged auto-merges.", "", _md(rk), ""]
    ov = rv[rv["kind"] == "over_5_seasons"]
    n_consec = int(ov["evidence"].str.contains("consecutive seasons, one school").sum())
    L += [f"Over-5-seasons flags: {len(ov)} ({n_consec} are a run of consecutive seasons at one school, most likely "
          "real long careers; the rest have a gap or a school change: transfers, or two people sharing a name).", ""]
    L += backfill_section(R)
    L += ["## Known gaps", ""] + [f"- {x}" for x in known_gaps(R, miss)] + [""]
    return "\n".join(L)


def overrides_section(R) -> list[str]:
    """Result overrides, team-PDF fills, matching changes and review decisions applied in this run."""
    ol = R["override_log"]
    L = ["## Overrides and review decisions", "", "### Result overrides (`data/ref/result_overrides.csv`)", "",
          f"{len(ol)} changes applied, every one to the row as printed in the source (race_id + name_raw). "
          "A row that matches nothing stops the merge. Runners behind a DNF keep their source places.", "",
          _md(ol), ""]
    pl = R["pdf_log"]
    if len(pl):
        mt = pl[pl["status"].str.startswith("matched")]
        L += ["### 2017 Nationals teams from the official team-results PDFs", "",
              f"The html copy of the 2017 U SPORTS championships has no team column. The racedaytiming team "
              f"results (`{', '.join(TEAM_PDFS.values())}`) list each scoring team's runners with their times. "
              f"{len(mt)} of {len(pl)} PDF runners matched a result row (name key + time within "
              f"{PDF_TIME_TOL:.0f} s) and got that team (`team_how = official_team_pdf`). Runners not on a "
              "scoring team aren't in the PDFs and go through the same-season rule.", "",
              _md(pl.groupby(["race_id", "status"]).size().reset_index(name="rows")), ""]
        bad = pl[~pl["status"].str.startswith("matched")]
        if len(bad):
            L += ["Unmatched PDF runners:", "", _md(bad.drop(columns=["row"])), ""]
    ms = R["match_stats"]
    L += ["### Athlete matching", "",
          f"Candidate kinds (same or adjacent seasons, and a shared team, an unknown team or overlapping "
          f"team lists): sent to review {ms.get('new_kind_review', {})}; skipped as unrelated "
          f"{ms.get('new_kind_skipped', {})}. Auto-merged pairs by kind: {ms['auto_merged']}. "
          "`truncated` auto-merges need a shared team in the same season; `typo2` and `initial` are never "
          "auto-merged. Class tags glued with a hyphen ('Cassidy-FR') are stripped from names.", ""]
    rv = R["review"]
    tr = rv[rv["kind"] == "auto_merged_truncated"][["key", "athlete_id", "evidence"]]
    if len(tr):
        L += ["Truncated-surname auto-merges (all listed for checking):", "", _md(tr), ""]
    lo = pd.DataFrame(ms.get("link_override_log", []))
    L += ["### Athlete link overrides (`data/ref/athlete_link_overrides.csv`)", "", _md(lo), ""]
    plan = R.get("decision_plan")
    L += ["### Review decisions (`data/interim/merged/review_decisions.json`)", ""]
    if not plan:
        L += ["No decisions saved yet: nothing applied (the merge output is the automatic result).", ""]
    else:
        L += [f"{R['n_decisions']} decisions; team decisions set {R['n_team_decisions']} rows; "
              f"{len(R['unverified'])} athletes flagged unverified. The review list itself is built before the "
              "decisions are applied, so item ids stay the same between runs.", "",
              _md(pd.DataFrame(plan["log"])), "", _md(pd.DataFrame(ms.get("decision_log", []))), ""]
    return L


def backfill_section(R) -> list[str]:
    L = ["## 2010-2013 backfill", "",
         "The `backfill` part (xc_data/parse/parts/backfill.py) covers 2010-2013. Its team strings go through the "
         "same shared table as every other part (data/ref/team_aliases.csv). Rules in xc_data/teams.py: a 'Z ' guest prefix (2012 CIS) and rookie / class tags ('DAL-R', 'R York', 'FR U. of "
         "Victoria') are stripped when the rest maps exactly to a school; a bare number in the team column is a "
         "bib, so the team is blank (2011 Vic Matthews printed bibs there, so its runners are resolved by the "
         "same-season rule).", ""]
    tl = R["team_log"]
    early = tl[tl["race_id"].str[:4].astype(int) < 2014]
    if len(early):
        L += ["Same-season / adjacent-season team resolution in 2010-2013 rows:", "",
              _md(early.groupby("status").size().reset_index(name="rows")), ""]
    L += ["U SPORTS athletes in 2014-2016 rated races who also raced in 2010-2013 (same athlete_id):", "",
          _md(backfill_links(R["out"], R["races"])), ""]
    return L


def known_gaps(R, miss):
    races = R["races"]
    g = [f"Target meets with no results in any part: {', '.join(f'{s} {c}' for s, c in miss)}. Canada West held "
         "no separate XC championship in 2010-2018 in this inventory (Stewart Cup / provincial meets stood in, "
         "typed `other`), so CW targets exist for 2019 only."]
    small = races[races["meet_id"].str.contains("oua") & (races["race_type"] == "conference") & (races["n_finishers"] < 60)]
    for r in small.itertuples():
        g.append(f"`{r.race_id}` has only {r.n_finishers} finishers (the source file lists a partial field).")
    uk = R["out"][(R["out"]["is_usports"] == 1) & (R["out"]["team_code"] == "")]
    nat17 = uk[uk["race_id"].str.startswith("2017-usports")]
    g.append(f"2017 Nationals: no second copy exists; teams filled from same-season races by name; "
             f"{len(nat17)} runners still have no team (is_usports=1, team_code blank).")
    g.append("Partial races are kept (place gaps, squished names, no times); see parse_notes.")
    g.append("UQAR and UQO (not U SPORTS members) are counted as U SPORTS; MRU (Mount Royal) is a Canada West code.")
    g.append("2016 RSEQ university race includes 12 Ottawa hors-concours guests per sex; kept as U SPORTS (OTTA).")
    return g


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--with-test", choices=["2021-2023", "2021-2026"],
                    help="also build a test-season merge (xc_data/merge_test.py) into its own folders; the "
                         "2010-19 outputs (data/meets/races.csv, data/interim/merged/) are not written")
    args = ap.parse_args(argv)
    if args.with_test:
        import merge_test
        T = merge_test.run_test(args.with_test)
        p = merge_test.out_paths(args.with_test)
        c = T["counts"]
        print(f"test merge {args.with_test}: test races {c['races']} ({c['rated_races']} rated, "
              f"{c['championship_targets']} championship targets); U SPORTS rows {c['usports_rows']}; "
              f"review {c['review_items']}")
        print(f"profile_id: {T['profile_counts']}")
        print(f"wrote {p['dir']}/, {p['races']}, {p['meets']}")
        return 0
    R = run()
    races = R["races"]
    print(f"races: {len(races)} ({int(races['rated'].sum())} rated); rows: {len(R['results'])}; "
          f"athletes: {len(R['athletes'])}; review: {int(R['review']['needs_check'].sum())}")
    print(f"profile_id: {R['profile_counts']}")
    print("wrote data/meets/races.csv, data/interim/merged/*.csv, data/meets/MERGE_REPORT.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
