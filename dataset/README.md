# Dataset schema

Every file in `dataset/` is UTF-8 CSV with a header row. Blank means unknown or not applicable. The column lists
are also in `xc_data/schema.py`, and `tests/test_schema.py` checks that the files, that module and this page agree.

## Keys and how the files join

```
results.race_id    -> races.race_id      every result is in exactly one race
races.meet_id      -> meets.meet_id      a meet holds one race per sex (sometimes more divisions)
results.athlete_id -> athletes.athlete_id
results.team_code  -> teams.team_code    for U SPORTS rows
```

- `race_id` is `<season>-<meet slug>-<M|F>`, for example `2019-u-sports-cross-country-championships-F`.
- `athlete_id` is `<sex>:<last>-<first>`, with a suffix when two people share a name (`M:johnson-matt@2010REGI`).
  Runners never seen on a U SPORTS team get `x:` after the sex (`F:x:smith-jane`). How IDs are assigned:
  [docs/linking.md](../docs/linking.md).
- A **season** is the autumn it was run in. There is no 2020 season.

## `results/results_<season>.csv` (one row per runner per race)

| Column | Meaning |
|---|---|
| `season` | Season of the race |
| `race_id` | The race |
| `place` | Overall place as printed, all runners counted |
| `name_raw` | Name exactly as printed |
| `first`, `last` | Name, tidied (bib numbers, codes and garbled accents removed) |
| `team_raw` | Team exactly as printed |
| `team_code` | Four-letter school code (`DALH`, `GUEL` ...) if the runner raced for a U SPORTS school; blank otherwise |
| `time_s` | Finish time in seconds; blank if none or a placeholder |
| `status` | `FIN`, `DNF`, `DNS`, `DQ`, or `HC` (an open entrant mixed into an RSEQ championship race, not part of the championship) |
| `bib` | Bib number, if printed |
| `year_of_eligibility` | U SPORTS year of eligibility as printed (`1`-`5`, `R` for rookie), or a US class (`FR`, `SO`, `JR`, `SR`) at US meets; usually blank |
| `is_usports` | `1` if the runner raced for a U SPORTS school, else `0` |
| `athlete_id` | The runner |
| `league` | `USPORTS` or `other` |
| `source_part` | The parser part that read this row (see [docs/data_cleaning.md](../docs/data_cleaning.md)) |
| `team_how` | How `team_code` was set: `alias` (team table), `variant` / `prefix` (a spelling or truncation of a known alias), `proposed_alias`, `override`, `same_season` or `teammates` (from the runner's other races), `official_team_pdf`, `collegial_race`, `nonus` (a known non-U SPORTS team), `blank` (no team printed), `none` |

## `races.csv` (one row per race)

| Column | Meaning |
|---|---|
| `race_id`, `meet_id`, `season`, `date` | The race, its meet, season, and date (YYYY-MM-DD) |
| `sex` | `M` or `F`; blank for a few races listed in a meet schedule whose results were never found |
| `distance_km` | Race distance |
| `race_type` | `invitational`, `conference`, `nationals`, `us_meet` or `other` |
| `source_url`, `source_format` | Where the chosen copy came from, and its format (`pdf`, `html`, `txt`, `xlsx`) |
| `n_rows`, `n_finishers` | Rows read, and finishers among them |
| `parse_status` | `ok`, `partial` (some rows unreadable), `skipped` or `failed` (no results) |
| `parse_notes` | The parser's notes on this race |
| `rated` | `1` if models should use the race; `0` for intrasquads, time trials, races with fewer than five U SPORTS finishers, and races with no results |
| `rated_reason` | Why a race has `rated = 0` |
| `chosen_source` | The parser part whose copy is used |
| `alt_sources` | Other parts that held a copy of the same race |
| `n_usports` | U SPORTS finishers |
| `team_inferred` | `1` if teams in this race were filled in from the runners' other races because the source printed none |

## `meets.csv` (one row per meet)

| Column | Meaning |
|---|---|
| `meet_id`, `season`, `date`, `meet_name`, `location` | The meet |
| `meet_type` | `invitational`, `conference`, `nationals`, `us_meet` or `other` |
| `conference` | `AUS`, `RSEQ`, `OUA` or `CW` for conference championships; blank otherwise |
| `trackie_url` | The meet's Trackie page, if any |
| `result_urls` | Result files, pipe-separated |
| `cross_ref` | Other sources that confirm the meet |
| `notes` | Collection notes |

## `athletes.csv` (one row per `athlete_id`)

| Column | Meaning |
|---|---|
| `athlete_id`, `sex` | The runner |
| `display_name`, `first`, `last` | The name shown for the runner |
| `name_variants` | Other spellings seen, pipe-separated |
| `teams` | `season:team_code` pairs, pipe-separated |
| `seasons` | Seasons raced, pipe-separated |
| `n_races` | Races in the dataset |
| `unverified` | `1` if a link decision for this runner is uncertain |
| `profile_id` | For display only: groups a club-only record with the U SPORTS runner it confidently belongs to. Never use it to join results |

## `teams.csv` (one row per U SPORTS school)

| Column | Meaning |
|---|---|
| `team_code` | Four-letter code used in `results.team_code` |
| `team` | School name |
| `conference` | `AUS`, `RSEQ`, `OUA` or `CW` |
