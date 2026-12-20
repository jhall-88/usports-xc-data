# usports-xc-data

Turns public U SPORTS cross-country result files into one clean dataset (`dataset/`). The ratings and models
live in a separate repo, `usports-xc-ratings`, which copies a tagged release of `dataset/`.

## Run
- `.venv/bin/python -I -m xc_data.build` rebuilds `dataset/` from `data/raw/` (git-ignored, about 500 MB).
- `.venv/bin/python -I -m pytest tests -q` runs the tests.

## Repo hygiene
- This repo holds the product only. Working notes (handoffs, plans, decision logs, scratch scripts, research)
  live in `../usports-xc-data-notes/` and are never committed here.
- Every file must pass the stranger test: someone using or checking this dataset needs it.
- One current doc per topic. Update it; never add vN or dated copies.
- Dead ends are deleted, not archived in the repo.
- No names, dates, chat quotes or "(decided on ...)" asides in docs. Write the rule and one line of why.
- Commit titles under 60 characters, no names or dates; detail goes in the body.
- Root stays at 10 items or fewer (dotfiles aside); README under 120 lines.
- The CSVs in `dataset/` change only through `xc_data/build.py`; every release updates `dataset/CHANGES.md`.
  A column change updates `xc_data/schema.py` and `dataset/README.md` together (the schema test checks both).
- A new season: add its meets and parser recipe, extend the merge, rebuild, check the tests, tag `data-<year>.1`.
- Never fetch from the web in code. Raw files are saved by hand and registered in `sources/`.
