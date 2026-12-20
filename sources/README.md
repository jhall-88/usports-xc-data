# Source registry

Where every race in the dataset came from. Rebuilt by `xc_data/sources.py` after each build.

| File | One row per | Columns |
|---|---|---|
| `meets.csv` | meet | meet_id, season, date, meet_name, location, meet_type, conference, block (the collection round: `dev` for 2010-19, then `2021_2023`, `2024_2026`) |
| `races.csv` | copy of a race | race_id, meet_id, season, date, sex, part (the parser part that read it), kept_by_merge (1 = the copy in the dataset), source_url, host, source_format, obtained, parse_status |
| `hosts.csv` | website | host, policy (`scripted`, `direct_file_only`, `manual_only`), reason, number of race copies, parts, how obtained |
| `raw_manifest.csv` | raw file | path, bytes, md5, block, url, obtained |
| `race_table_2010_2026.csv` | race in the dataset | race_id, meet, season, date, sex, distance_km, meet_type, conference, n_finishers, rated, parse_status, and winning, quartile, median and mean finish times (seconds and m:ss) |

`obtained` is one of `script`, `inline_trackie`, `script+ocr`, `wayback` or `manual_save`; see
[`docs/data_sources.md`](../docs/data_sources.md).

The raw files themselves aren't in the repo (about 500 MB). `raw_manifest.csv` has the md5 of each, so a copy can be
checked byte for byte.
