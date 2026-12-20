"""profile_id (xc_data/profiles.py): display-only grouping of club-only `x:` records with a U SPORTS athlete.

The key property: athlete_id and every results column are byte-identical with and without it."""
import hashlib

import pandas as pd
import pytest

import merge  # noqa: E402
import merge_test  # noqa: E402
import profiles  # noqa: E402
from conftest import PROJECT
from xc_data.columns import RESULT_COLUMNS

MODEL_COLS = RESULT_COLUMNS + ["athlete_id"]      # every results column plus the id


def _res(rows):
    return pd.DataFrame([dict(race_id=f"{s}-meet{i}-{sex}", name_raw=f"{f} {l}", first=f, last=l, athlete_id=a)
                         for i, (a, sex, f, l, s) in enumerate(rows)])


def _ath(rows):
    return pd.DataFrame([dict(athlete_id=a, sex=a[0], teams=t) for a, t in rows])


def _md5(df, cols):
    return hashlib.md5(df[cols].astype(str).to_csv(index=False, lineterminator="\n").encode()).hexdigest()


def test_rules_on_a_toy_table():
    res = _res([("M:doe-john", "M", "John", "Doe", 2016), ("M:doe-john", "M", "John", "Doe", 2019),
                ("M:x:doe-john", "M", "John", "Doe", 2022),                 # 2019 -> 2022 is 2 held seasons: linked
                ("F:roe-ann", "F", "Ann", "Roe", 2014),
                ("F:x:roe-ann", "F", "Ann", "Roe", 2010), ("F:x:roe-ann", "F", "Ann", "Roe", 2014),   # 2010 too far
                ("M:lee-sam", "M", "Sam", "Lee", 2015), ("M:lee-sam@2015WEST", "M", "Sam", "Lee", 2015),
                ("M:x:lee-sam", "M", "Sam", "Lee", 2015),                   # two same-name U SPORTS athletes
                ("F:x:doe-john", "F", "John", "Doe", 2019),                 # other sex: no match
                ("M:x:smith-tom", "M", "Tom", "Smith", 2015)])
    ath = _ath([("M:doe-john", "2016:WATE|2019:WATE"), ("M:x:doe-john", ""), ("F:roe-ann", "2014:GUEL"),
                ("F:x:roe-ann", ""), ("M:lee-sam", "2015:QUEE"), ("M:lee-sam@2015WEST", "2015:WEST"),
                ("M:x:lee-sam", ""), ("F:x:doe-john", ""), ("M:x:smith-tom", "")])
    before_res, before_ath = res.copy(), ath.copy()
    pid, status = profiles.profile_ids(res, ath)
    got = dict(zip(ath["athlete_id"], zip(pid, status)))
    assert got["M:x:doe-john"] == ("M:doe-john", "linked")
    assert got["F:x:roe-ann"] == ("F:x:roe-ann", "out_of_window")
    assert got["M:x:lee-sam"] == ("M:x:lee-sam", "ambiguous")
    assert got["F:x:doe-john"] == ("F:x:doe-john", "no_match")
    assert got["M:x:smith-tom"] == ("M:x:smith-tom", "no_match")
    assert got["M:doe-john"] == ("M:doe-john", "")
    pd.testing.assert_frame_equal(res, before_res)
    pd.testing.assert_frame_equal(ath, before_ath)
    out, counts = profiles.add_profile_ids(res, ath)
    assert list(out["athlete_id"]) == list(ath["athlete_id"]) and list(out.columns)[-1] == "profile_id"
    assert counts == dict(club_only=5, linked=1, ambiguous=1, out_of_window=1, no_match=2)


# ------------------------------------------------------------------ the real merges, with and without profile_id
@pytest.fixture(scope="module")
def merges_with_and_without():
    if not ((PROJECT / "data/meets/races_parts").exists() and (PROJECT / "data/interim/results_parts").exists()
            and (PROJECT / "data/ref/athlete_link_overrides.csv").exists()):
        pytest.skip("merge inputs (git-ignored parts, private overrides) not available")
    with_p = merge.run(write=False)
    t_with = merge_test.run_test("2021-2023", write=False, dev=with_p)
    real = profiles.add_profile_ids
    try:
        profiles.add_profile_ids = lambda res, ath: (ath.drop(columns=["profile_id"], errors="ignore"), {})
        without = merge.run(write=False)
        t_without = merge_test.run_test("2021-2023", write=False, dev=without)
    finally:
        profiles.add_profile_ids = real
    return with_p, without, t_with, t_without


def test_model_inputs_identical_with_and_without_profile_id(merges_with_and_without):
    with_p, without, t_with, t_without = merges_with_and_without
    for a, b in ((with_p, without), (t_with, t_without)):
        assert "profile_id" not in a["results"].columns
        assert list(a["results"].columns) == list(b["results"].columns)
        assert _md5(a["results"], list(a["results"].columns)) == _md5(b["results"], list(b["results"].columns))
        assert _md5(a["results"], MODEL_COLS) == _md5(b["results"], MODEL_COLS)
        assert _md5(a["races"], list(a["races"].columns)) == _md5(b["races"], list(b["races"].columns))
        # athletes: only the added column differs
        assert "profile_id" in a["athletes"].columns and "profile_id" not in b["athletes"].columns
        cols = list(b["athletes"].columns)
        assert _md5(a["athletes"], cols) == _md5(b["athletes"], cols)


def test_profile_ids_point_at_u_sports_athletes(merges_with_and_without):
    for R in (merges_with_and_without[0], merges_with_and_without[2]):
        ath = R["athletes"].astype(str)
        moved = ath[ath["profile_id"] != ath["athlete_id"]]
        assert len(moved) and moved["athlete_id"].str.contains(":x:", regex=False).all()
        us = set(ath.loc[(ath["teams"] != "") & ~ath["athlete_id"].str.contains(":x:", regex=False), "athlete_id"])
        assert set(moved["profile_id"]) <= us
        assert (moved["profile_id"].str[0] == moved["athlete_id"].str[0]).all()       # same sex


@pytest.mark.skipif(not (PROJECT / "data/interim/merged_test_2021_2023/athletes.csv").exists(), reason="merge not run")
def test_written_files():
    for d in ("merged", "merged_test_2021_2023"):
        res = pd.read_csv(PROJECT / f"data/interim/{d}/results.csv", dtype=str, keep_default_na=False, nrows=5)
        ath = pd.read_csv(PROJECT / f"data/interim/{d}/athletes.csv", dtype=str, keep_default_na=False)
        assert "profile_id" not in res.columns and list(ath.columns)[-1] == "profile_id"
    ath = ath.set_index("athlete_id")
    assert ath.at["M:x:berube-simon", "profile_id"] == "M:x:berube-simon"     # two Simon Bérubés: ambiguous
