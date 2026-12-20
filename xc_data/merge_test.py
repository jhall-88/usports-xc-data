"""2021+ merge: the 2010-19 merge plus the 2021-23 and 2024-26 blocks, linked across the 2020 COVID gap.

    .venv/bin/python -I xc_data/merge.py --with-test 2021-2023
    .venv/bin/python -I xc_data/merge.py --with-test 2021-2026

Data only: nothing here rates or predicts, and the report it writes holds counts only (no names, places or
times).

| mode      | blocks read                                   | writes |
|-----------|-----------------------------------------------|--------|
| 2021-2023 | data/test_seasons/2021_2023 + gapfill_cw / manual_r2 2021-23 | data/interim/merged_test_2021_2023/, data/meets/races_2010_2023.csv, data/meets/meets_2010_2023.csv |
| 2021-2026 | data/test_seasons/2021_2023 + 2024_2026       | data/interim/merged_test_2021_2026/, data/meets/races_2010_2026.csv, data/meets/meets_2010_2026.csv |

The 2021-2023 mode never reads a 2024+ file, so 2024-26 runners can't influence its matching.

Design (2010-19 rows are kept as the plain merge writes them; "dev" below = that 2010-19 merge):
1. `merge.run(write=False)` builds the dev merge exactly as a plain run does. Its rows are copied unchanged
   (team fields and athlete_id), so the 2010-19 part of results.csv is the dev results.csv row for row.
2. 2021+ rows go through the same steps as the dev parts: result overrides, cleaning, teams recomputed from
   team_raw (xc_data/teams.py + data/ref/team_meet_aliases.csv), then each block's `team_aliases_proposed.csv`
   (scoped by meet / season; in 2021_2023 only rows with applied_in_test_data = 1), then
   `data/ref/team_season_rules.csv` (Trinity Western is non-U SPORTS in 2025-26), duplicate copies, and the
   same-season team rule. Its evidence is the test rows plus the dev 2019 rows (2019 and 2021 are adjacent,
   see xc_data/seasons.py). RSEQ 'HC' (hors concours) rows with no school are resolved by that rule from the
   runner's other races that season, else they stay non-U SPORTS. From 2024 the 2024-26 parser writes status `HC` for hors-concours rows; after athlete matching (so the row
   stays on the runner's athlete_id) every 2024+ HC row is made non-U SPORTS (is_usports 0, no team code), since
   hors-concours runners are not part of the scored field. The 2021-23 rows are untouched.
3. Athlete matching runs once over dev + test rows with the dev rules, overrides and review decisions
   (`data/ref/athlete_link_overrides_test.csv` in both modes; `athlete_link_overrides_2024_2026.csv` only in the
   2021-2026 mode, since its rows name 2024-26 rows and a link override that matches nothing stops the merge). The
   2010-19 ids are then pinned: each combined cluster takes the dev id of its dev rows, so test rows attach
   to existing ids. Where the combined run would join two dev ids (a test runner links two dev people) the
   test rows go to the dev id seen most recently and the case is put on the review list; where it would
   split a dev id, every part keeps the dev id. A pin that would put one id twice in a race is refused (the
   test row keeps its own id, review item). How many 2010-19 rows the combined run would have changed is
   reported (`dev_id_effects`); the written 2010-19 ids are never changed.
"""
from __future__ import annotations

import hashlib
import sys
from collections import Counter, defaultdict
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(HERE))

from xc_data.columns import MEET_COLUMNS, RACE_COLUMNS, RESULT_COLUMNS  # noqa: E402
from xc_data.teams import normalise_team, teams as team_info  # noqa: E402
import match_athletes as ma  # noqa: E402
import merge  # noqa: E402
from seasons import season_gap  # noqa: E402
import profiles  # noqa: E402

BLOCKS = {"2021_2023": range(2021, 2024), "2024_2026": range(2024, 2027)}
# merge.EXTERNAL_PARTS read into a block (their races of the block's seasons only). The Canada West / OUA 2022 /
# RSEQ gap-fill has 2010-23 races: 2010-19 go into the dev merge, 2021-23 here. Nothing is added to 2024-26.
EXTRA_PARTS = {"2021_2023": ("gapfill_cw", "manual_r2")}   # manual_r2: 2022 Paul Short
MODES = {"2021-2023": ("2021_2023",), "2021-2026": ("2021_2023", "2024_2026")}
TEST_DIR = "data/test_seasons"
SEASON_RULES = "data/ref/team_season_rules.csv"
TARGET_TYPES = ("conference", "nationals")
LINK_OVERRIDES_BLOCK = {"2024_2026": "data/ref/athlete_link_overrides_2024_2026.csv"}   # loaded only with that block
HC_FROM_SEASON = 2024           # status HC -> non-U SPORTS after matching
RES_COLS = RESULT_COLUMNS + ["athlete_id", "league", "source_part", "team_how"]
RACE_COLS = RACE_COLUMNS + ["rated", "rated_reason", "chosen_source", "alt_sources", "n_usports", "team_inferred"]
EVIDENCE_HOW = ["alias", "variant", "prefix", "override", "other_copy", "guest_prefix", "class_tag", "meet_alias",
                "official_team_pdf", "proposed_alias"]


def out_paths(mode: str) -> dict:
    tag = mode.replace("-", "_")
    last = mode.split("-")[1]
    return dict(dir=f"data/interim/merged_test_{tag}", races=f"data/meets/races_2010_{last}.csv",
                meets=f"data/meets/meets_2010_{last}.csv")


# ------------------------------------------------------------------ load
def load_block(root: Path, block: str):
    d = root / TEST_DIR / block
    races = pd.read_csv(d / "races.csv", dtype=str, keep_default_na=False)
    meets = pd.read_csv(d / "meets.csv", dtype=str, keep_default_na=False)
    seasons = set(BLOCKS[block])
    bad = sorted(set(races["season"].astype(int)) - seasons)
    if bad:
        raise ValueError(f"{block}: races outside the block's seasons {bad}")
    part = f"test_{block}"
    races["part"] = part
    results, problems = [], []
    known = set(races["race_id"])
    for rf in sorted((d / "results_parts").glob("*.csv")):
        if rf.stem not in known:
            problems.append(f"`{block}/{rf.name}`: results file with no race row (ignored)")
            continue
        x = pd.read_csv(rf, dtype=str, keep_default_na=False)
        missing = [c for c in RESULT_COLUMNS if c not in x.columns]
        if missing:
            raise ValueError(f"{rf}: missing columns {missing}")
        x = x[RESULT_COLUMNS].copy()
        x["race_id"] = rf.stem
        x["part"] = part
        x["row_in_file"] = range(len(x))
        results.append(x)
    res = pd.concat(results, ignore_index=True)
    season_of = dict(zip(races["race_id"], races["season"]))
    res["file_season"] = res["race_id"].map(season_of)
    return races, meets, res, problems


def load_proposed(root: Path, block: str) -> list[dict]:
    """team_aliases_proposed.csv -> [{alias, code, isu, meets, meet_substr, seasons, row}].

    2021_2023: columns meet_scope (meet_id substrings, '|'), applied_in_test_data (only 1 is used).
    2024_2026: columns meets (exact meet_ids, '|'), seasons ('|'). Blank scope = every race of the block."""
    f = root / TEST_DIR / block / "team_aliases_proposed.csv"
    d = pd.read_csv(f, dtype=str, keep_default_na=False)
    codes = set(team_info())
    out = []
    for i, r in d.iterrows():
        if "applied_in_test_data" in d.columns and r["applied_in_test_data"].strip() != "1":
            continue
        isu = int(r["is_usports"])
        code = r["team_code"] if isu == 1 else ""
        if isu == 1 and code not in codes:
            raise ValueError(f"{f.name} row {i + 2}: unknown team code {code!r}")
        split = lambda s: {x.strip() for x in s.split("|") if x.strip()}   # noqa: E731
        out.append(dict(alias=normalise_team(r["team_raw"]), code=code, isu=isu,
                        meets=split(r.get("meets", "")), meet_substr=split(r.get("meet_scope", "")),
                        seasons={int(x) for x in split(r.get("seasons", ""))}, row=i + 2, block=block))
    return out


def proposed_hit(rules: list[dict], key: str, meet_id: str, season: int):
    for r in rules:
        if r["alias"] != key:
            continue
        if r["meets"] and meet_id not in r["meets"]:
            continue
        if r["meet_substr"] and not any(s in meet_id for s in r["meet_substr"]):
            continue
        if r["seasons"] and season not in r["seasons"]:
            continue
        return r
    return None


def load_season_rules(root: Path) -> pd.DataFrame:
    f = root / SEASON_RULES
    d = pd.read_csv(f, dtype=str, keep_default_na=False)
    for c in ("team_code", "seasons", "is_usports", "reason"):
        if c not in d.columns:
            raise ValueError(f"{f.name}: missing column {c}")
    return d


def apply_season_rules(res: pd.DataFrame, rules: pd.DataFrame) -> int:
    """In place: a team that is not U SPORTS in some seasons (team_season_rules.csv) -> is_usports 0 there."""
    n = 0
    for r in rules.itertuples():
        ss = {x for x in r.seasons.split("|") if x}
        m = (res["team_code"] == r.team_code) & res["season"].astype(str).isin(ss)
        if r.is_usports == "0":
            res.loc[m, ["team_code", "team_how"]] = ["", "season_rule"]
            res.loc[m, "isu"] = 0
        n += int(m.sum())
    return n


# ------------------------------------------------------------------ teams for the test rows
def test_teams(res: pd.DataFrame, meets: pd.DataFrame, proposed: dict, root: Path) -> dict:
    """In place: recompute teams like the dev merge, then the block's proposed aliases and the HC rule."""
    res = merge.recompute_teams(res, meets, merge.load_meet_aliases(root / "data/ref/team_meet_aliases.csv"))
    stats = Counter()
    for i in res.index:
        rid = res.at[i, "race_id"]
        if rid.endswith("-col"):
            continue                                    # collegial race: never U SPORTS
        key = normalise_team(res.at[i, "team_raw"])
        hit = proposed_hit(proposed.get(res.at[i, "part"], []), key, res.at[i, "meet_id"], int(res.at[i, "season"]))
        if hit:
            res.at[i, "team_code"], res.at[i, "isu"], res.at[i, "team_how"] = hit["code"], hit["isu"], "proposed_alias"
            stats[f"proposed_alias_isu{hit['isu']}"] += 1
        elif key == "HC":
            # RSEQ hors-concours: no school printed; same-season rule decides, else non-U SPORTS
            res.at[i, "team_code"], res.at[i, "isu"], res.at[i, "team_how"] = "", None, "hc"
            stats["hc_rows"] += 1
    stats.update(merge.apply_part_aliases(res, {p: r for p, r in merge.load_part_aliases(root).items()
                                                 if p in set(res["part"])}))
    return res, dict(stats)


# ------------------------------------------------------------------ main
def run_test(mode: str, root: Path = PROJECT, write: bool = True, dev: dict | None = None) -> dict:
    blocks = MODES[mode]
    R = dev if dev is not None else merge.run(root, write=False)
    dev_final = R["results"].reset_index(drop=True)
    dev_out = R["out"].reset_index(drop=True)
    assert list(dev_final["race_id"]) == list(dev_out["race_id"])
    dev_ids = set(dev_final["athlete_id"])

    # ---- load the test blocks
    races, meets, res, problems = [], [], [], list()
    proposed = {}
    for b in blocks:
        r, m, x, p = load_block(root, b)
        races.append(r)
        meets.append(m)
        res.append(x)
        problems += p
        proposed[f"test_{b}"] = load_proposed(root, b)
        for part in EXTRA_PARTS.get(b, ()):
            r, x, m = merge.load_external_part(root, part, BLOCKS[b])
            races.append(r)
            res.append(x)
            known = set(R["meets"]["meet_id"]) | set(pd.concat(meets)["meet_id"])
            if len(m):
                meets.append(m[~m["meet_id"].isin(known)][MEET_COLUMNS])
    races = pd.concat(races, ignore_index=True)
    meets_t = pd.concat(meets, ignore_index=True)
    res = pd.concat(res, ignore_index=True)
    if not races["race_id"].is_unique:
        raise ValueError("test race_ids repeat across blocks")
    if set(races["race_id"]) & set(R["races"]["race_id"]):
        raise ValueError("a test race_id is also a dev race_id")
    max_season = max(max(BLOCKS[b]) for b in blocks)
    assert races["season"].astype(int).max() <= max_season

    races = races.merge(meets_t[["meet_id", "meet_type", "meet_name", "conference"]], on="meet_id", how="left")
    for c in ("meet_type", "conference"):
        races[c] = races[c].fillna("")
    races["copy"] = races["part"] + ":" + races["race_id"]
    res["copy"] = res["part"] + ":" + res["race_id"]
    races["has_results"] = races["copy"].isin(set(res["copy"]))
    for r in races.itertuples():
        if r.parse_status in ("ok", "partial") and not r.has_results:
            problems.append(f"`{r.copy}`: parse_status {r.parse_status} but no results file")

    # ---- same steps as the dev merge
    ov = merge.load_result_overrides(root / "data/ref/result_overrides.csv")
    ov = ov[ov["race_id"].isin(set(races["race_id"]))]
    override_log = merge.apply_result_overrides(res, ov)
    res, clean_stats = merge.clean_results(res, races)
    parsed_team = res[["team_code", "is_usports"]].copy()
    res, team_stats = test_teams(res, meets_t, proposed, root)
    rules = load_season_rules(root)
    team_stats["season_rule_rows_before_fill"] = apply_season_rules(res, rules)
    res["team_raw_filled"] = ""

    season_issues = []
    for r in races.itertuples():
        if not r.race_id.startswith(f"{r.season}-"):
            season_issues.append(f"`{r.copy}`: race_id does not start with season {r.season}")
        if r.date[:4] != str(r.season):
            season_issues.append(f"`{r.copy}`: date {r.date} outside season {r.season}")
    pairs = merge.find_duplicates(races, res)
    races, decisions, cross = merge.resolve_duplicates(races, res, pairs)
    for r in cross.itertuples():
        season_issues.append(f"`{r.a}` and `{r.b}` share {r.matched} runners with matching times, "
                             f"{r.days_apart} days apart")

    dev_ev = dev_out[(dev_out["isu"] == 1) & (dev_out["team_code"] != "") & (dev_out["meet_type"] != "us_meet")
                     & dev_out["team_how"].isin(EVIDENCE_HOW) & (dev_out["season"].astype(int) == 2019)]
    fill_stats = merge.fill_teams(res, races, decisions, extra_evidence=dev_ev)
    team_log = fill_stats.pop("log")
    res["isu"] = res["isu"].fillna(0).astype(int)
    fill_stats["inferred"] = merge.apply_inferred_teams(res, races, team_log)
    team_stats["season_rule_rows_after_fill"] = apply_season_rules(res, rules)
    res["isu"] = res["isu"].fillna(0).astype(int)

    kept = races[races["copy"] == races["chosen"]].copy()
    dropped = races[races["copy"] != races["chosen"]]
    assert kept["race_id"].is_unique
    out = res[res["copy"].isin(set(kept["copy"]))].copy()
    out["is_usports"] = out["isu"].astype(int)
    out["league"] = out["is_usports"].map({1: "USPORTS", 0: "other"})
    out["source_part"] = out["part"]
    out["orig_index"] = out.index
    out = out.sort_values(["season", "date", "race_id", "row_in_file"], kind="mergesort").reset_index(drop=True)
    pt = parsed_team.loc[out["orig_index"]].reset_index(drop=True)
    team_vs_parser = dict(rows=len(out),
                          same_code_and_status=int(((pt["team_code"] == out["team_code"]) &
                                                    (pt["is_usports"].astype(str) == out["is_usports"].astype(str))).sum()))

    # ---- athlete matching over dev + test, then pin the dev ids
    mcols = ["race_id", "season", "date", "sex", "place", "name_raw", "first", "last", "team_code", "is_usports",
             "bib", "team_raw"]
    nd = len(dev_out)
    comb = pd.concat([dev_out[mcols], out[mcols]], ignore_index=True)
    link_ov = ma.load_link_overrides(root / "data/ref/athlete_link_overrides.csv")
    # links that only involve 2021+ rows (would match nothing in the dev merge)
    test_ov = root / "data/ref/athlete_link_overrides_test.csv"
    if test_ov.exists():
        link_ov = pd.concat([link_ov, ma.load_link_overrides(test_ov)], ignore_index=True)
    for b in blocks:
        if b in LINK_OVERRIDES_BLOCK and (root / LINK_OVERRIDES_BLOCK[b]).exists():
            link_ov = pd.concat([link_ov, ma.load_link_overrides(root / LINK_OVERRIDES_BLOCK[b])], ignore_index=True)
    plan = R.get("decision_plan")
    m = ma.match(comb, link_overrides=link_ov, decisions=plan)
    cid = m["athlete_id"].reset_index(drop=True)
    cdev, ctest = cid.iloc[:nd].reset_index(drop=True), cid.iloc[nd:].reset_index(drop=True)
    did = dev_final["athlete_id"]
    effects = dev_id_effects(did, cdev, dev_final)

    dev_season = dev_final["race_id"].str[:4].astype(int)
    D = defaultdict(set)
    for c, d in zip(cdev, did):
        D[c].add(d)
    last_season = dev_season.groupby(did).max().to_dict()
    n_rows_dev = did.value_counts().to_dict()
    label, joins = {}, []
    for c in sorted(set(ctest)):
        ds = D.get(c, set())
        if len(ds) == 1:
            label[c] = next(iter(ds))
        elif len(ds) > 1:
            best = max(sorted(ds), key=lambda d: (last_season[d], n_rows_dev[d]))
            label[c] = best
            joins.append(dict(combined_id=c, dev_ids=sorted(ds), chosen=best))
        else:
            new = c
            while new in dev_ids:
                new += "+"
            label[c] = new
    final_test = ctest.map(label)
    # refuse pins that put one id twice in a race (never merge two records in one race)
    clash_rows = []
    tdf = pd.DataFrame(dict(race_id=out["race_id"], c=ctest, f=final_test))
    dup_f = tdf.duplicated(["race_id", "f"], keep=False)
    dup_c = tdf.duplicated(["race_id", "c"], keep=False)
    used = set(final_test) | dev_ids
    for i in tdf.index[dup_f & ~dup_c]:
        if final_test.at[i] == label.get(ctest.at[i]) and final_test.at[i] != ctest.at[i]:
            new = ctest.at[i]
            while new in used:
                new += "+"
            used.add(new)
            clash_rows.append(dict(row=i, race_id=out.at[i, "race_id"], pinned=final_test.at[i], kept=new))
            final_test.at[i] = new
    # last guard: one athlete id never appears twice among the U SPORTS / named rows of a test race (the matcher's
    # transitive fuzzy links can join two same-race rows through a third person, e.g. two surname_part links)
    tdf = pd.DataFrame(dict(race_id=out["race_id"], f=final_test, place=pd.to_numeric(out["place"], errors="coerce"),
                            bib=out["bib"], x=final_test.str.contains(":x:", regex=False)))
    tdf = tdf.sort_values(["race_id", "f", "place"], na_position="last", kind="mergesort")
    for i in tdf.index[tdf.duplicated(["race_id", "f"]) & ~tdf["x"]]:
        new = f"{final_test.at[i]}#dup{out.at[i, 'bib'] or i}"
        while new in used:
            new += "+"
        used.add(new)
        clash_rows.append(dict(row=i, race_id=out.at[i, "race_id"], pinned=final_test.at[i], kept=new))
        final_test.at[i] = new
    out["athlete_id"] = final_test.values
    # hors concours (HC): matched like any row (it keeps the runner's athlete_id), then out of every scored order
    hc = (out["status"] == "HC") & (out["season"].astype(int) >= HC_FROM_SEASON)
    out.loc[hc, "team_code"] = ""
    out.loc[hc, "team_how"] = "hc"
    out.loc[hc, ["isu", "is_usports"]] = 0
    out.loc[hc, "league"] = "other"

    # ---- review list for this test merge
    final_all = pd.concat([did, final_test], ignore_index=True)
    c2f = {}
    for c, f in zip(cid, final_all):
        c2f.setdefault(c, f)
    review = test_review(m["review"], R["review"], c2f, out, team_log, res, joins, clash_rows, final_all, comb)

    # ---- races
    kept = merge.rated_flags(kept, out)
    tbl = kept.copy()
    tbl["chosen_source"] = tbl["part"]
    alt = defaultdict(list)
    for d in dropped.itertuples():
        alt[d.chosen].append(d.copy)
    tbl["alt_sources"] = tbl["copy"].map(lambda c: "|".join(sorted(alt.get(c, []))))
    tbl["n_rows"] = tbl["race_id"].map(out.groupby("race_id").size()).fillna(0).astype(int)
    tbl["n_finishers"] = tbl["race_id"].map(out[out["status"] == "FIN"].groupby("race_id").size()).fillna(0).astype(int)
    tbl["team_inferred"] = merge.team_inferred_flags(tbl, out)
    tbl = tbl.sort_values(["season", "date", "race_id"], kind="mergesort")
    races_all = pd.concat([R["races"][RACE_COLS].astype(str), tbl[RACE_COLS].astype(str)], ignore_index=True)

    # ---- results, athletes, meets
    test_final = out[RES_COLS]
    results = pd.concat([dev_final[RES_COLS].astype(str), test_final.astype(str)], ignore_index=True)
    athletes = build_athletes(results, R["athletes"], set(final_test))
    athletes, profile_counts = profiles.add_profile_ids(results, athletes)     # display only; results untouched
    athletes = athletes.astype(str)
    meets_all = pd.concat([R["meets"][MEET_COLUMNS], meets_t[MEET_COLUMNS]], ignore_index=True)

    result = dict(mode=mode, races=races_all, results=results, athletes=athletes, review=review,
                  test_races=tbl, test_out=out, team_log=team_log, team_stats=team_stats, fill_stats=fill_stats,
                  clean_stats=clean_stats, dup_decisions=decisions, problems=problems, season_issues=season_issues,
                  override_log=override_log, effects=effects, joins=joins, clash_rows=clash_rows,
                  team_vs_parser=team_vs_parser, dev_ids=dev_ids, dev_final=dev_final,
                  profile_counts=profile_counts)
    result["counts"] = counts(result)
    if write:
        p = out_paths(mode)
        d = root / p["dir"]
        d.mkdir(parents=True, exist_ok=True)
        results.to_csv(d / "results.csv", index=False, lineterminator="\n")
        athletes.to_csv(d / "athletes.csv", index=False, lineterminator="\n")
        review.to_csv(d / "athlete_review.csv", index=False, lineterminator="\n")
        races_all.to_csv(root / p["races"], index=False, lineterminator="\n")
        meets_all.to_csv(root / p["meets"], index=False, lineterminator="\n")
        md5 = {k: hashlib.md5(f.read_bytes()).hexdigest() for k, f in
               [("results.csv", d / "results.csv"), ("athletes.csv", d / "athletes.csv"),
                ("athlete_review.csv", d / "athlete_review.csv"), (p["races"], root / p["races"]),
                (p["meets"], root / p["meets"])]}
        result["md5"] = md5
        (d / "TEST_MERGE_REPORT.md").write_text(report(result))
    return result


# ------------------------------------------------------------------ dev id effects (what a plain combined run would do)
def dev_id_effects(dev_ids: pd.Series, comb_ids: pd.Series, dev_final: pd.DataFrame) -> dict:
    """How the combined matcher's ids differ from the dev merge on the 2010-19 rows (before pinning)."""
    pairs = pd.DataFrame(dict(d=dev_ids.values, c=comb_ids.values))
    n_c_per_d = pairs.groupby("d")["c"].nunique()
    n_d_per_c = pairs.groupby("c")["d"].nunique()
    split_d = set(n_c_per_d.index[n_c_per_d > 1])
    join_c = set(n_d_per_c.index[n_d_per_c > 1])
    join_rows = pairs["c"].isin(join_c)
    split_rows = pairs["d"].isin(split_d)
    relabel = (pairs["d"] != pairs["c"]) & ~join_rows & ~split_rows
    usp = dev_final["is_usports"].astype(str).values == "1"
    return dict(rows_relabelled_only=int(relabel.sum()), ids_relabelled_only=int(pairs.loc[relabel, "d"].nunique()),
                rows_in_joined_clusters=int(join_rows.sum()), joined_clusters=len(join_c),
                dev_ids_in_joins=int(pairs.loc[join_rows, "d"].nunique()),
                rows_in_split_ids=int(split_rows.sum()), split_dev_ids=len(split_d),
                usports_rows_joined_or_split=int(((join_rows | split_rows) & usp).sum()),
                written_dev_id_changes=0)


# ------------------------------------------------------------------ review
def test_review(comb_rv, dev_rv, c2f, out, team_log, res, joins, clash_rows, final_all, comb) -> pd.DataFrame:
    """Combined review items that are new (not in the dev list as is), with ids mapped to the written ids, plus
    the test team items, pin conflicts and over-5-seasons flags of athletes with test rows."""
    dev_keys = set(zip(dev_rv["kind"], dev_rv["sex"], dev_rv["key"], dev_rv["evidence"]))
    rv = comb_rv[comb_rv["kind"] != "over_5_seasons"].copy()
    for c in ("kind", "sex", "key", "athlete_id", "evidence", "pair"):
        rv[c] = rv[c].fillna("").astype(str)
    rv = rv[[(k, s, y, e) not in dev_keys for k, s, y, e in zip(rv["kind"], rv["sex"], rv["key"], rv["evidence"])]]

    def fmap(s):
        return " | ".join(c2f.get(x.strip(), x.strip()) for x in s.split("|") if x.strip())
    rv["athlete_id"] = rv["athlete_id"].map(fmap)
    rv["pair"] = rv["pair"].map(fmap)
    # team items (same-season rule) for the test rows
    flag = team_log[team_log["status"].isin(["conflict", "conflict_adjacent", "weak"])]
    rowmap = dict(zip(out["orig_index"], out["athlete_id"]))
    extra = pd.DataFrame(dict(kind="team_unresolved_" + flag["status"], sex=flag["row"].map(res["sex"]),
                              key=flag["row"].map(res["name_key"]), athlete_id=flag["row"].map(rowmap).fillna(""),
                              evidence=flag["race_id"] + ": '" + flag["team_raw"] + "' left blank; same-season races: "
                              + flag["evidence"], needs_check=1, pair=""))
    jr = pd.DataFrame([dict(kind="test_link_joins_dev_ids", sex=j["chosen"].split(":")[0], key="",
                            athlete_id=j["chosen"], pair=" | ".join(j["dev_ids"]), needs_check=1,
                            evidence=f"test rows link {len(j['dev_ids'])} separate 2010-19 athletes; test rows "
                                     f"attached to the most recent one ({j['chosen']}); 2010-19 ids unchanged")
                       for j in joins], columns=list(extra.columns))
    cr = pd.DataFrame([dict(kind="test_pin_refused_same_race", sex=c["pinned"].split(":")[0], key="",
                            athlete_id=c["kept"], pair=f"{c['pinned']} | {c['kept']}", needs_check=1,
                            evidence=f"{c['race_id']}: attaching to {c['pinned']} would list it twice in the race; "
                                     "kept as its own id")
                       for c in clash_rows], columns=list(extra.columns))
    # over-5-seasons flags for athletes that have test rows (2019 -> 2021 counts as consecutive)
    full = comb.assign(athlete_id=final_all.values)
    test_ids = set(out["athlete_id"])
    _, over5 = ma.athletes_table(full[full["athlete_id"].isin(test_ids)])
    o5 = pd.DataFrame(over5, columns=list(extra.columns)).assign(pair="")
    held = ma.unresolved_items(PROJECT / "data/ref/athlete_link_unresolved.csv", "test", out["athlete_id"])
    allrv = pd.concat([rv, extra, jr, cr, o5, held], ignore_index=True)
    for c in ("kind", "sex", "key", "athlete_id", "evidence", "pair"):
        allrv[c] = allrv[c].fillna("").astype(str)
    allrv["needs_check"] = pd.to_numeric(allrv["needs_check"]).fillna(1).astype(int)
    allrv = allrv.sort_values(["needs_check", "kind", "sex", "key", "athlete_id"],
                              ascending=[False, True, True, True, True], kind="mergesort").reset_index(drop=True)
    allrv["target"] = merge.review_targets(allrv)
    allrv["item_id"] = [ma.item_id(*x) for x in zip(allrv["kind"], allrv["sex"], allrv["key"], allrv["athlete_id"],
                                                     allrv["evidence"])]
    allrv["decision"] = ""
    return allrv[["kind", "sex", "key", "athlete_id", "evidence", "needs_check", "pair", "target", "item_id",
                  "decision"]]


def build_athletes(results: pd.DataFrame, dev_athletes: pd.DataFrame, test_ids: set) -> pd.DataFrame:
    """Dev athletes without test rows are copied as they are; athletes with test rows are rebuilt from all rows."""
    dev_athletes = dev_athletes.drop(columns=["profile_id"], errors="ignore")     # recomputed over all rows below
    keep = dev_athletes[~dev_athletes["athlete_id"].isin(test_ids)].astype(str)
    sub = results[results["athlete_id"].isin(test_ids)].copy()
    sub["season"] = sub["race_id"].str[:4]
    sub["sex"] = sub["athlete_id"].str[0]
    new, _ = ma.athletes_table(sub)
    unv = set(dev_athletes.loc[dev_athletes["unverified"].astype(str) == "1", "athlete_id"])
    new["unverified"] = new["athlete_id"].isin(unv).astype(int)
    new = new[list(dev_athletes.columns)].astype(str)
    return pd.concat([keep, new], ignore_index=True).sort_values("athlete_id", kind="mergesort").reset_index(drop=True)


# ------------------------------------------------------------------ counts (no names, places or times)
def counts(R: dict) -> dict:
    t = R["test_races"]
    out = R["test_out"]
    dev = R["dev_final"]
    tseason = t["season"].astype(int)
    tg = t[t["race_type"].isin(TARGET_TYPES) & (t["rated"] == 1)]
    us = out[out["is_usports"] == 1]
    dev_us = dev[dev["is_usports"].astype(str) == "1"]
    dev_seasons = dev_us.assign(s=dev_us["race_id"].str[:4].astype(int)).groupby("athlete_id")["s"].agg(set)
    test_us_ids = set(us["athlete_id"])
    linked = {a for a in test_us_ids if a in dev_seasons.index}
    first_test = us.assign(s=us["season"].astype(int)).groupby("athlete_id")["s"].min()
    via_2019 = {a for a in linked if 2019 in dev_seasons[a] and first_test[a] == 2021}
    linked_any_dev = {a for a in set(out["athlete_id"]) if a in R["dev_ids"]}
    rv = R["review"]
    c = dict(
        races=len(t), races_with_results=int(t["n_rows"].gt(0).sum()), rated_races=int(t["rated"].sum()),
        races_per_season=t.groupby(tseason).size().to_dict(),
        rated_per_season=t[t["rated"] == 1].groupby(tseason[t["rated"] == 1]).size().to_dict(),
        championship_targets_per_season=tg.groupby(tg["season"].astype(int)).size().to_dict(),
        championship_targets=len(tg),
        not_rated_reasons=t[t["rated"] == 0]["rated_reason"].str.replace(r"\(\d+\)", "(n)", regex=True)
        .value_counts().to_dict(),
        test_rows=len(out), usports_rows=len(us),
        usports_rows_per_season=us.groupby(us["season"].astype(int)).size().to_dict(),
        athlete_ids_in_test_rows=int(out["athlete_id"].nunique()),
        usports_athletes=len(test_us_ids),
        usports_athletes_per_season=us.groupby(us["season"].astype(int))["athlete_id"].nunique().to_dict(),
        usports_athletes_linked_to_2010_19_usports_history=len(linked),
        of_which_2019_then_first_2021=len(via_2019),
        athlete_ids_shared_with_2010_19_any=len(linked_any_dev),
        review_items=len(rv), review_needs_check=int(rv["needs_check"].sum()),
        review_by_kind=rv.groupby("kind").size().to_dict(),
        team_how=out["team_how"].value_counts().to_dict(),
        team_stats=R["team_stats"], team_fill=R["fill_stats"],
        team_vs_parser=R["team_vs_parser"],
        duplicate_copies_dropped=len(R["dup_decisions"]),
        dev_id_effects=R["effects"], pin_joins=len(R["joins"]), pin_refused_same_race=len(R["clash_rows"]),
        hc_rows=int((out["team_raw"].map(normalise_team) == "HC").sum()),
        hc_resolved_usports=int(((out["team_raw"].map(normalise_team) == "HC") & (out["is_usports"] == 1)).sum()),
        season_issues=len(R["season_issues"]), problems=len(R["problems"]),
        rows_2010_19=len(dev), max_season=int(tseason.max()),
    )
    if "2024_2026" in MODES[R["mode"]]:      # 2024+ only: the HC status starts in 2024
        c["hc_status_rows"] = int((out["status"] == "HC").sum())
        c["hc_status_usports"] = int(((out["status"] == "HC") & (out["is_usports"] == 1)).sum())
    return c


def report(R: dict) -> str:
    c = R["counts"]
    L = [f"# TEST_MERGE_REPORT: 2010-2019 + test seasons ({R['mode']})", "",
         "Generated by `xc_data/merge.py --with-test " + R["mode"] + "` (see `xc_data/merge_test.py`). "
         "**Counts only**: no names, places or times are listed here.", "",
         "2010-19 rows are the dev merge's rows unchanged (team fields and athlete_id). 2019 and 2021 are adjacent "
         "seasons (no 2020 season; `xc_data/seasons.py`).", ""]
    for k, v in c.items():
        L.append(f"- **{k}**: {v}")
    L += ["", "## Input problems / season checks", ""]
    L += [f"- {p}" for p in R["problems"] + R["season_issues"]] or ["- none"]
    if "md5" in R:
        L += ["", "## md5", ""] + [f"- `{k}`: `{v}`" for k, v in R["md5"].items()]
    return "\n".join(L) + "\n"
