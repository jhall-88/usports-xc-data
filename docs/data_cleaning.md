# Data cleaning

How a pile of result files in a dozen formats becomes one table.

## 1. Parsing

- Each raw file is read by a **parser part**, a recipe saying which files, which reader and any per-meet special
  cases. The part labels (`html`, `pdfA`, `pdfB`, `ocr`, `gapfill`, `backfill`, `seasons_2021_2023`,
  `seasons_2024_2026`, `gapfill_cw`, `manual_r2`) are stored with every result as `source_part`, so each row can be
  traced to the file it came from.
- Readers (`xc_data/parse/formats/`) cover Hy-Tek, Speed River, Trackie, RSEQ, Leone, MeetPro, Webscorer, SMS and
  Race Pro PDFs, saved web pages, RunSignup data and scanned PDFs (macOS Vision OCR; the OCR text is cached).
- Parsers only read local files. Nothing in this repo fetches from the web.

## 2. Merging

- **One copy per race.** When two sources hold the same race, the merge keeps one by a fixed preference (official
  PDFs, then web pages, then OCR) and lists the others in `alt_sources`.
- **Teams** are worked out again at the merge from the team as printed, through the alias tables, so a parser's
  guess never reaches the data. A "U SPORTS athlete" is anyone racing for a U SPORTS school. Club, college, guest
  and NCAA runners stay in the results with `is_usports = 0`.
- **Cut-off team names** ("University o...") are filled from the same runner's other races that season, checked
  against the seasons either side. If the evidence conflicts, the team stays blank.
- **Rated or not.** Intrasquads, time trials and races with fewer than five U SPORTS finishers stay in the data
  with `rated = 0`, so models can skip them.
- **Times.** Placeholder times (over 4,000 or under 600 seconds) are blanked.
- **Overrides** (`data/ref/result_overrides.csv`) fix single rows, one row per fix with a reason, for example a
  chip that read after a runner had stopped (ruled a DNF). Every override must match a row, or the merge stops.
- **Names** are tidied after the overrides: bib numbers, class codes and garbled accents come out. The tidy never
  guesses a letter.

## 3. Checks

- **First appearances.** For every championship finisher: did they race earlier that season? About 2.5% didn't,
  which is normal (rookies, injuries). Seasons and conferences with much higher shares pointed to missing meets,
  and those were found and added (Canada West across all years, OUA 2022, others).
- **Spot checks.** Parsed rows were checked against the source files by hand, race by race, for the newer seasons.

## 4. Known limits

- 2013 UND Invitational men: 77 of 186 places parsed (unrated, `partial`).
- 2016 WWU Classic: bib numbers sit in the team string, not in `bib`.
- 2010 coverage is thin (two meets before the championships).
- Some files are one runner short in the source itself (AUS 2017 and 2019).
