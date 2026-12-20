"""Season arithmetic that knows about the cancelled 2020 season.

There was no U SPORTS cross-country season in 2020 (COVID). Every rule that looks at "adjacent seasons" or
counts the seasons between two races treats 2019 and 2021 as adjacent:

- merge.py, truncated-team second check (`same_season_team`, `adjacent_only`): the season before 2021 is 2019,
  the season after 2019 is 2021;
- match_athletes.py: transfer-after-gap (a gap is >= 2 *held* seasons), blank-team rows joining a person
  from a neighbouring season, fuzzy-link closeness / shared team in adjacent seasons, and the over-5-seasons
  shape text (2019 -> 2021 is a consecutive run).
- `same_name_same_season` splits only look at one season, so they need no change.

For 2010-2019 data nothing changes: no 2020 or 2021 rows exist there, so the dev merge stays byte-identical.
"""
from __future__ import annotations

NO_SEASON = frozenset({2020})       # seasons that were not held


def season_gap(a, b) -> int:
    """Number of held seasons from a to b (|a - b| minus the cancelled seasons strictly between them)."""
    a, b = int(a), int(b)
    lo, hi = min(a, b), max(a, b)
    return (hi - lo) - sum(1 for s in NO_SEASON if lo < s < hi)


def prev_season(s) -> int:
    s = int(s) - 1
    while s in NO_SEASON:
        s -= 1
    return s


def next_season(s) -> int:
    s = int(s) + 1
    while s in NO_SEASON:
        s += 1
    return s


def adjacent_seasons(s) -> tuple[int, int]:
    """(season before, season after), skipping cancelled seasons: adjacent_seasons(2021) == (2019, 2022)."""
    return prev_season(s), next_season(s)
