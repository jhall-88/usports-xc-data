# U SPORTS cross-country results, 2010–2026

Every Canadian university (U SPORTS) cross-country race result I could find from 2010 to 2026, in one clean
table: about 100,000 results from over 1,000 races, with each runner linked across races, seasons and spellings.

The results come from public files in a dozen formats: Hy-Tek and timing-company PDFs, Trackie pages, saved web
pages and scanned printouts read with OCR. This repo is the code that reads them, works out teams, links runners
and merges everything into one dataset. The ratings and prediction models built on it are in a separate repo,
[usports-xc-ratings](https://github.com/jhall-88/usports-xc-ratings).

## What's in it

```
dataset/
  results/results_2010.csv … results_2026.csv   one row per runner per race
  races.csv      one row per race: date, sex, distance, type, field size, whether it's rated
  meets.csv      one row per meet: name, location, type, conference
  athletes.csv   one row per runner: name, teams by season, seasons raced
  teams.csv      the U SPORTS schools and their four-letter codes
  README.md      every column, and how the files join
  CHANGES.md     what changed in each release
```

Every column is described in [dataset/README.md](dataset/README.md). A quick start in Python:

```python
import glob
import pandas as pd

results = pd.concat(pd.read_csv(f) for f in glob.glob("dataset/results/*.csv"))
races = pd.read_csv("dataset/races.csv")
nationals = races[races["race_type"] == "nationals"]
results[results["race_id"].isin(nationals["race_id"])]
```

## Coverage

| Season | Races | Championship races | Results | U SPORTS runners |
|---|---:|---:|---:|---:|
| 2010 | 35 | 8 | 2,550 | 696 |
| 2011 | 40 | 8 | 4,763 | 867 |
| 2012 | 65 | 8 | 5,922 | 964 |
| 2013 | 68 | 8 | 8,713 | 1,040 |
| 2014 | 78 | 8 | 9,366 | 1,079 |
| 2015 | 91 | 8 | 10,744 | 1,056 |
| 2016 | 78 | 10 | 7,927 | 986 |
| 2017 | 74 | 10 | 6,858 | 1,021 |
| 2018 | 77 | 8 | 8,470 | 922 |
| 2019 | 73 | 10 | 7,342 | 970 |
| 2021 | 53 | 10 | 3,107 | 939 |
| 2022 | 68 | 10 | 5,556 | 927 |
| 2023 | 66 | 10 | 6,361 | 941 |
| 2024 | 60 | 10 | 5,522 | 1,068 |
| 2025 | 51 | 10 | 4,795 | 1,031 |
| 2026 | 57 | 12 | 5,348 | 983 |
| **All** | **1,034** | **148** | **103,344** | **7,387** |

There was no 2020 season (cancelled for COVID). Results include everyone in each race, not only U SPORTS runners:
`is_usports` marks who raced for a U SPORTS school.

## How it was built

1. **Parse.** Each source file is read by a parser for its format (`xc_data/parse/`).
   [docs/data_cleaning.md](docs/data_cleaning.md)
2. **Teams.** Every printed team name goes through one alias table to a school code.
3. **Link runners.** Rows are joined into runners by name and race history, with rules for typos, nicknames and
   cut-off names. [docs/linking.md](docs/linking.md)
4. **Merge.** One copy per race, placeholder times removed, documented one-row fixes applied.

Where every race came from is in [`sources/`](sources/): the URL, the site, the file format and how it was
obtained. [docs/data_sources.md](docs/data_sources.md) covers the sources and
[docs/data_ethics.md](docs/data_ethics.md) covers how they were collected. Sites that block scripts were saved by
hand in a browser.

## Rebuild it

The raw files (about 500 MB) aren't in the repo; `sources/raw_manifest.csv` lists each with its md5. With a copy
in `data/raw/`:

```bash
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/python -I -m xc_data.build
.venv/bin/python -I -m pytest tests -q
```

The build prints how many result rows changed runner since the last release.

## Folders

| Folder | What's in it |
|---|---|
| `dataset/` | The dataset |
| `xc_data/` | The code: `parse/` (one reader per file format, one recipe per source group), `match_athletes.py` (linking), `teams.py`, `merge.py`, `build.py` |
| `data/` | The build's inputs: reference tables and fixes in `data/ref/`, meet lists. Raw files go in `data/raw/` |
| `sources/` | Where every race came from |
| `docs/` | Sources, cleaning, linking, collection |
| `tests/` | Parser, linking, merge and schema tests |

## Corrections and removals

Spotted a wrong result, name or team? Use the **Correction** form under Issues. If you'd like your name taken out
of the dataset or changed, use the email link on the New issue page instead and it will be done in the next
release, no questions asked.

## Licence

Code and docs: [PolyForm Noncommercial 1.0.0](LICENSE). Use and change it freely for anything noncommercial.
It isn't licensed for commercial use, which includes sports betting on university athletes.

The race results themselves come from meet organisers, timing companies, conferences and U SPORTS, and belong to
their publishers. The university list and team codes start from
[uwaggs/usports-data](https://github.com/uwaggs/usports-data).
