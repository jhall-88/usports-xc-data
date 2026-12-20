"""Display profiles: `profile_id` in athletes.csv.

A runner's club or unattached races sometimes sit under a separate club-only id (`<sex>:x:<last>-<first>`) next to
their U SPORTS id. For display only, `profile_id` groups such a record with the U SPORTS athlete when the link is
confident; every other athlete's `profile_id` is its own `athlete_id`.

**Display only.** `athlete_id` is never changed and nothing here touches the results
(results.csv has no `profile_id` column).

Confident link (all must hold), else the record stays on its own id:
- the club-only record's normalised name (`match_athletes.name_key` of its rows) matches exactly one U SPORTS
  athlete of the same sex (any of that athlete's name forms), with no other same-name U SPORTS athlete at all;
- every season of the club-only record is within 2 held seasons of that athlete's U SPORTS span (first to last
  U SPORTS season; 2019 and 2021 are adjacent, `seasons.season_gap`).

Counts: `linked`; `ambiguous` (two or more same-name U SPORTS athletes); `out_of_window` (one same-name U SPORTS
athlete, but a club season more than 2 seasons from their span); `no_match` (no same-name U SPORTS athlete).
"""
from __future__ import annotations

from collections import defaultdict

import pandas as pd

import match_athletes as ma  # noqa: E402
from seasons import season_gap  # noqa: E402

WINDOW = 2


def is_club_only(aid: str) -> bool:
    return ":x:" in aid


def _span_dist(s: int, lo: int, hi: int) -> int:
    if lo <= s <= hi:
        return 0
    return season_gap(s, lo if s < lo else hi)


def profile_ids(results: pd.DataFrame, athletes: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    """profile_id and link status for each row of `athletes` (same index).

    status: '' for non-club-only ids, else linked | ambiguous | out_of_window | no_match.

    results needs race_id (season prefix), name_raw, first, last, athlete_id; athletes needs athlete_id, sex,
    teams ('season:CODE|...', U SPORTS seasons only). Neither frame is modified."""
    keys = defaultdict(set)
    for a, n, f, l in zip(results["athlete_id"], results["name_raw"], results["first"], results["last"]):
        keys[a].add(ma.name_key(n, f, l))
    seasons = results.groupby("athlete_id")["race_id"].agg(lambda s: sorted({int(x[:4]) for x in s})).to_dict()

    us_by_key = defaultdict(set)          # (sex, key) -> U SPORTS athlete ids
    span = {}
    for a, sex, teams in zip(athletes["athlete_id"], athletes["sex"], athletes["teams"].astype(str)):
        ss = [int(x.split(":")[0]) for x in teams.split("|") if x]
        if not ss or is_club_only(a):
            continue
        span[a] = (min(ss), max(ss))
        for k in keys.get(a, ()):
            if k:
                us_by_key[(sex, k)].add(a)

    out = athletes["athlete_id"].astype(str).copy()
    status = pd.Series("", index=athletes.index, dtype=object)
    for i, a, sex in zip(athletes.index, athletes["athlete_id"], athletes["sex"]):
        if not is_club_only(a):
            continue
        cands = set()
        for k in keys.get(a, ()):
            cands |= us_by_key.get((sex, k), set())
        if not cands:
            status.at[i] = "no_match"
        elif len(cands) > 1:
            status.at[i] = "ambiguous"
        else:
            u = next(iter(cands))
            lo, hi = span[u]
            if all(_span_dist(s, lo, hi) <= WINDOW for s in seasons.get(a, [])):
                out.at[i] = u
                status.at[i] = "linked"
            else:
                status.at[i] = "out_of_window"
    return out, status


def add_profile_ids(results: pd.DataFrame, athletes: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """athletes with a `profile_id` column (replaced if present, placed last); results is only read."""
    a = athletes.drop(columns=["profile_id"], errors="ignore").copy()
    pid, status = profile_ids(results, a)
    counts = dict(club_only=int((status != "").sum()),
                  **{k: int((status == k).sum()) for k in ("linked", "ambiguous", "out_of_window", "no_match")})
    a["profile_id"] = pid
    return a, counts
