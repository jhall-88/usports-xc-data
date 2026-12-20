"""dataset/ matches the schema: columns, keys, and the links between files."""
import re
from pathlib import Path

import pandas as pd
import pytest

from xc_data import schema

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "dataset"


def read(name):
    return pd.read_csv(DATASET / f"{name}.csv", dtype=str, keep_default_na=False)


@pytest.fixture(scope="module")
def results():
    files = sorted((DATASET / "results").glob("results_*.csv"))
    assert files, "dataset/results/ is empty: run python -m xc_data.build"
    return pd.concat([pd.read_csv(f, dtype=str, keep_default_na=False) for f in files], ignore_index=True)


@pytest.mark.parametrize("name", ["races", "meets", "athletes", "teams"])
def test_columns(name):
    assert list(read(name).columns) == schema.FILES[name]


def test_result_columns_and_season_files():
    for f in (DATASET / "results").glob("results_*.csv"):
        df = pd.read_csv(f, dtype=str, keep_default_na=False)
        assert list(df.columns) == schema.RESULTS, f.name
        assert set(df["season"]) == {f.stem.split("_")[1]}, f.name


def test_keys_unique():
    assert read("races")["race_id"].is_unique
    assert read("meets")["meet_id"].is_unique
    assert read("athletes")["athlete_id"].is_unique
    assert read("teams")["team_code"].is_unique


def test_links_between_files(results):
    races, meets, athletes = read("races"), read("meets"), read("athletes")
    assert set(results["race_id"]) <= set(races["race_id"])
    assert set(races["meet_id"]) <= set(meets["meet_id"])
    linked = results.loc[results["athlete_id"] != "", "athlete_id"]
    assert set(linked) <= set(athletes["athlete_id"])
    codes = set(results["team_code"]) - {""}
    usports = set(results.loc[results["is_usports"] == "1", "team_code"]) - {""}
    assert usports <= set(read("teams")["team_code"]), sorted(usports - set(read("teams")["team_code"]))
    assert codes


def test_values(results):
    assert set(results["status"]) <= schema.STATUS
    assert set(results["is_usports"]) <= {"0", "1"}
    races = read("races")
    assert set(races["sex"]) <= schema.SEX | {""}
    assert set(races.loc[races["race_id"].isin(results["race_id"]), "sex"]) <= schema.SEX
    assert set(read("meets")["meet_type"]) <= schema.MEET_TYPES
    t = pd.to_numeric(results["time_s"].replace("", None), errors="raise").dropna()
    assert t.between(600, 4000).all()


def test_schema_doc_lists_every_column():
    doc = (DATASET / "README.md").read_text()
    for name, cols in schema.FILES.items():
        for c in cols:
            assert re.search(rf"`{re.escape(c)}`", doc), f"dataset/README.md does not describe {name}.{c}"
