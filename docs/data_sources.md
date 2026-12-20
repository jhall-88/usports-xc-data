# Data sources

## Where the results come from

- **Finding meets.** Trackie's U SPORTS season lists and meet pages, the meet index from
  [uwaggs/usports-data](https://github.com/uwaggs/usports-data) (`data/ref/uwaggs_xc_meet_index.csv`), conference
  and timing-company pages, team schedules, and the Internet Archive for pages that have since gone.
- **Getting the files.** Mostly public result files by direct link (files.trackie.com, timing companies, official
  RSEQ and conference PDFs) and results printed on Trackie meet pages. Image-only PDFs were read with OCR. Sites
  that block scripts or only work in a browser were saved by hand (TFRRS, Leone Timing, athletic.net,
  RunnerSpace, Webscorer, SportStats, RunSignup and others). How and why: [data_ethics.md](data_ethics.md).
- **Coverage.** 2010 to 2026. There is no 2020 season (cancelled for COVID). 2010 has only two meets before the
  championships, so 2010 ratings are thin.

## The source registry (`sources/`)

| File | One row per | What it says |
|---|---|---|
| `meets.csv` | meet | date, name, location, type (invitational, conference, nationals, us_meet, other), conference |
| `races.csv` | copy of a race | where the copy came from (URL, host, format), how it was obtained, which parser read it, and whether the merge kept it |
| `hosts.csv` | website | its policy (`scripted`, `direct_file_only`, `manual_only`) and why |
| `raw_manifest.csv` | raw file | path, size and md5, so anyone given a copy can check it byte for byte |
| `race_table_2010_2026.csv` | race in the dataset | distance, field size, and winning, quartile, median and mean finish times |

`obtained` takes one of: `script` (a public file by direct link), `inline_trackie` (results printed on a Trackie
page), `script+ocr` (an image-only PDF read with OCR), `wayback` (an Internet Archive copy) and `manual_save` (saved
by hand in a browser).

## Reference tables (`data/ref/`)

Hand-made inputs the merge reads: universities and team codes (from uwaggs/usports-data), team aliases (every
spelling of every school seen in a results file), meet- and season-specific team rules, result overrides, and
runner link overrides. Each override row says what it changes and why.
