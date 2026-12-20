"""Rebuild dataset/ from the raw result files.

    .venv/bin/python -I -m xc_data.build              parse every source, merge and link, rebuild sources/, write dataset/
    .venv/bin/python -I -m xc_data.build --no-parse   reuse the parsed parts: merge, link, write dataset/
    .venv/bin/python -I -m xc_data.build --write-only only rewrite dataset/ from the last merge

The merge runs in three steps because seasons were added in three blocks: 2010-19, then 2021-23, then 2024-26.
Each step builds on the one before. Before overwriting dataset/, the build compares runner IDs with the copy
already there and prints how many result rows changed runner, so a release that re-links runners says so.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from xc_data.teams import teams  # noqa: E402

DATASET = ROOT / "dataset"
MERGED = ROOT / "data/interim/merged_test_2021_2026"
RACES = ROOT / "data/meets/races_2010_2026.csv"
MEETS = ROOT / "data/meets/meets_2010_2026.csv"

# Part labels as stored in the merge -> as published. The published label is just the seasons the block covers.
PART_LABELS = {"test_2021_2023": "seasons_2021_2023", "test_2024_2026": "seasons_2024_2026"}
ROW_KEY = ["race_id", "place", "name_raw", "time_s"]


def run(*args: str) -> None:
    cmd = [sys.executable, "-I", *args]
    print("$", " ".join(args), flush=True)
    r = subprocess.run(cmd, cwd=ROOT)
    if r.returncode:
        raise SystemExit(f"step failed ({r.returncode}): {' '.join(args)}")


def parse() -> None:
    run("xc_data/parse/run.py")


def merge() -> None:
    run("xc_data/merge.py")
    run("xc_data/merge.py", "--with-test", "2021-2023")
    run("xc_data/merge.py", "--with-test", "2021-2026")
    run("xc_data/sources.py")


def relabel(s: pd.Series) -> pd.Series:
    return s.replace(PART_LABELS)


def load_tables() -> dict[str, pd.DataFrame]:
    read = lambda p: pd.read_csv(p, dtype=str, keep_default_na=False)  # noqa: E731
    races = read(RACES)
    results = read(MERGED / "results.csv")
    results["source_part"] = relabel(results["source_part"])
    races["chosen_source"] = relabel(races["chosen_source"])
    season = races.set_index("race_id")["season"]
    missing = set(results["race_id"]) - set(season.index)
    if missing:
        raise SystemExit(f"{len(missing)} result race_ids are not in races.csv, e.g. {sorted(missing)[:3]}")
    results.insert(0, "season", results["race_id"].map(season))
    team_rows = [{"team_code": k, "team": v[0], "conference": v[1]} for k, v in sorted(teams().items())]
    return {
        "results": results,
        "races": races,
        "meets": read(MEETS),
        "athletes": read(MERGED / "athletes.csv"),
        "teams": pd.DataFrame(team_rows),
    }


def id_changes(old: pd.DataFrame, new: pd.DataFrame) -> int:
    """Result rows (same race, place, name and time) whose athlete_id differs between two builds."""
    both = old.merge(new, on=ROW_KEY, suffixes=("_old", "_new"))
    return int((both["athlete_id_old"] != both["athlete_id_new"]).sum())


def read_dataset_results(folder: Path) -> pd.DataFrame | None:
    files = sorted((folder / "results").glob("results_*.csv"))
    if not files:
        return None
    return pd.concat([pd.read_csv(f, dtype=str, keep_default_na=False) for f in files], ignore_index=True)


def write(t: dict[str, pd.DataFrame]) -> None:
    old = read_dataset_results(DATASET)
    out = DATASET / "results"
    out.mkdir(parents=True, exist_ok=True)
    for f in out.glob("results_*.csv"):
        f.unlink()
    for season, g in t["results"].groupby("season", sort=True):
        g.to_csv(out / f"results_{season}.csv", index=False, lineterminator="\n")
    for name in ("races", "meets", "athletes", "teams"):
        t[name].to_csv(DATASET / f"{name}.csv", index=False, lineterminator="\n")
    r = t["results"]
    print(f"dataset/: {len(r):,} results in {r['race_id'].nunique():,} races, {len(t['athletes']):,} runners, "
          f"seasons {r['season'].min()}-{r['season'].max()}")
    if old is not None:
        print(f"runner IDs changed on {id_changes(old, r):,} result rows since the last build "
              f"({len(r) - len(old):+,} rows overall). Record both in dataset/CHANGES.md.")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--no-parse", action="store_true", help="skip parsing; reuse the parsed parts")
    ap.add_argument("--write-only", action="store_true", help="only rewrite dataset/ from the last merge")
    a = ap.parse_args(argv)
    if not a.write_only:
        if not a.no_parse:
            parse()
        merge()
    write(load_tables())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
