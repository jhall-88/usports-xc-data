"""Simon Bérubé split: Manitoba 2016-19 and UQTR 2021-22 are two athlete ids.

The split is a row in data/ref/athlete_link_overrides_test.csv (2021+ rows only), so the 2010-19 merge is untouched."""
import pandas as pd
import pytest

import match_athletes as ma  # noqa: E402
from conftest import PROJECT

MERGED = PROJECT / "data/interim/merged_test_2021_2023"
OVERRIDES = PROJECT / "data/ref/athlete_link_overrides_test.csv"
needs_overrides = pytest.mark.skipif(not OVERRIDES.exists(), reason="link overrides not found")


@needs_overrides
def test_override_row_is_there():
    ov = ma.load_link_overrides(PROJECT / "data/ref/athlete_link_overrides_test.csv")
    row = ov[ov["athlete_id"] == "M:berube-simon@2021UQTR"]
    assert len(row) == 1
    r = row.iloc[0]
    assert (r.sex, r.name_keys, r.season_from, r.season_to, r.team_code) == ("M", "simonberube", "2021", "2022", "UQTR")


@needs_overrides
def test_override_splits_a_toy_merge():
    rows = []
    for s, team, code, isu in [(2018, "U of Manitoba", "MANI", 1), (2019, "U of Manitoba", "MANI", 1),
                               (2021, "UQTR", "UQTR", 1), (2021, "Alumni", "", 0)]:
        rows.append(dict(race_id=f"{s}-meet-{code or 'x'}-M", season=s, date=f"{s}-10-01", sex="M", place="1",
                         name_raw="Simon Berube", first="Simon", last="Berube", team_code=code, is_usports=isu,
                         bib="", team_raw=team))
    df = pd.DataFrame(rows)
    ov = ma.load_link_overrides(PROJECT / "data/ref/athlete_link_overrides_test.csv")
    ov = ov[ov["athlete_id"] == "M:berube-simon@2021UQTR"]
    m = ma.match(df, link_overrides=ov)
    ids = list(m["athlete_id"])
    assert ids[2] == "M:berube-simon@2021UQTR"
    assert ids[0] == ids[1] == ids[3] != ids[2]


@pytest.mark.skipif(not (MERGED / "athletes.csv").exists(), reason="2010-23 merge not run")
def test_merged_2010_2023_has_two_ids():
    ath = pd.read_csv(MERGED / "athletes.csv", dtype=str, keep_default_na=False).set_index("athlete_id")
    assert ath.at["M:berube-simon", "teams"] == "2016:MANI|2017:MANI|2018:MANI|2019:MANI"
    assert ath.at["M:berube-simon@2021UQTR", "teams"] == "2021:UQTR|2022:UQTR"
