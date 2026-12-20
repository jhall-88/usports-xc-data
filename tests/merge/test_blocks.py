"""The 2021-23 and 2024-26 blocks merged onto 2010-19 (xc_data/merge_test.py): 2020 gap, ids, flags, team rules."""
import hashlib

import match_athletes as ma  # noqa: E402
import merge_test  # noqa: E402
import pandas as pd
import pytest
from seasons import adjacent_seasons, season_gap  # noqa: E402

import merge  # noqa: E402
from conftest import PROJECT

# Merging the 2021-26 seasons must leave the 2010-19 rows exactly as the 2010-19 merge wrote them.
# These pins are that merge's results and races; they change only when a 2010-19 input changes.
DEV_RESULTS_MD5 = "bb485ef346247a57582e860ca7d0ba24"

DEV_RACES_MD5 = "1a58471df7b65917035004f950e03db3"

HAVE_DATA = (PROJECT / "data/interim/results_parts").exists() and (PROJECT / "data/test_seasons/2021_2023").exists()

needs_data = pytest.mark.skipif(not HAVE_DATA, reason="merge inputs (git-ignored parts) not available")

def _md5(df: pd.DataFrame) -> str:
    return hashlib.md5(df.to_csv(index=False, lineterminator="\n").encode()).hexdigest()

def _frame(rows):
    out = []
    for race, season, sex, place, name, team in rows:
        out.append(dict(race_id=race, season=season, date=f"{season}-10-01", sex=sex, place=str(place), name_raw=name,
                        first="", last="", team_code=team, team_raw=team, is_usports=1 if team else 0, bib=""))
    return pd.DataFrame(out)

# ------------------------------------------------------------------ real data (slow: one 2010-19 merge, two 2021+ merges)
@pytest.fixture(scope="module")
def dev():
    if not HAVE_DATA:
        pytest.skip("merge inputs not available")
    return merge.run(write=False)

@pytest.fixture(scope="module")
def t2123(dev):
    return merge_test.run_test("2021-2023", write=False, dev=dev)

@pytest.fixture(scope="module")
def t2126(dev):
    return merge_test.run_test("2021-2026", write=False, dev=dev)


# ------------------------------------------------------------------ seasons
def test_2019_and_2021_are_adjacent():
    assert season_gap(2019, 2021) == 1 and season_gap(2021, 2019) == 1
    assert season_gap(2018, 2021) == 2 and season_gap(2019, 2022) == 2
    assert season_gap(2016, 2017) == 1 and season_gap(2014, 2017) == 3
    assert adjacent_seasons(2021) == (2019, 2022)
    assert adjacent_seasons(2019) == (2018, 2021)
    assert adjacent_seasons(2015) == (2014, 2016)


def test_truncated_team_second_check_looks_across_covid():
    ev = {("F", "janedoe", "2021"): {"DALH": {"2021-a-F"}}, ("F", "janedoe", "2019"): {"DALH": {"2019-x-F"}}}
    code, status, _ = merge.same_season_team(ev, "F", "janedoe", 2021, "2021-b-F", set())
    assert (code, status) == ("DALH", "resolved_adjacent")
    ev[("F", "janedoe", "2019")] = {"UNB": {"2019-x-F"}}
    assert merge.same_season_team(ev, "F", "janedoe", 2021, "2021-b-F", set())[1] == "conflict_adjacent"
    # and from 2019 forward to 2021
    ev2 = {("M", "bob", "2019"): {"STFX": {"2019-a-M"}}, ("M", "bob", "2021"): {"STFX": {"2021-a-M"}}}
    assert merge.same_season_team(ev2, "M", "bob", 2019, "2019-b-M", set())[:2] == ("STFX", "resolved_adjacent")
    assert merge.adjacent_only(ev2, "M", "bob", 2021) == {"STFX"}


def test_transfer_2019_to_2021_is_not_a_gap():
    df = _frame([("2019-a-M", 2019, "M", 1, "Sam Runner", "DALH"), ("2021-a-M", 2021, "M", 1, "Sam Runner", "UNB")])
    m = ma.match(df)
    assert m["athlete_id"].nunique() == 1
    assert "transfer_after_gap" not in set(m["review"]["kind"])
    df = _frame([("2018-a-M", 2018, "M", 1, "Sam Runner", "DALH"), ("2021-a-M", 2021, "M", 1, "Sam Runner", "UNB")])
    assert "transfer_after_gap" in set(ma.match(df)["review"]["kind"])       # 2018 -> 2021 skips a held season


def test_year_note_in_name_is_stripped():
    assert ma.name_key("HILL (3RD YEAR), Eric", "Eric", "Hill (3Rd Year)") == "erichill"


def test_proposed_alias_scopes():
    rules = [dict(alias="UDM", code="UdeM", isu=1, meets=set(), meet_substr={"rouge-et-or"}, seasons=set()),
             dict(alias="TRINITY WESTERN", code="", isu=0, meets=set(), meet_substr=set(), seasons={2025, 2026}),
             dict(alias="DINO", code="CALG", isu=1, meets={"2024-running-room-grand-prix-4-acac"}, meet_substr=set(),
                  seasons=set())]
    assert merge_test.proposed_hit(rules, "UDM", "2023-invitation-rouge-et-or-xc", 2023)["code"] == "UdeM"
    assert merge_test.proposed_hit(rules, "UDM", "2023-aus-championships", 2023) is None
    assert merge_test.proposed_hit(rules, "TRINITY WESTERN", "2025-x", 2025)["isu"] == 0
    assert merge_test.proposed_hit(rules, "TRINITY WESTERN", "2024-x", 2024) is None
    assert merge_test.proposed_hit(rules, "DINO", "2024-running-room-grand-prix-4-acac", 2024)["code"] == "CALG"
    assert merge_test.proposed_hit(rules, "DINO", "2026-other", 2026) is None


@needs_data
def test_2021_2023_merge_has_no_2024_rows(t2123):
    assert merge_test.MODES["2021-2023"] == ("2021_2023",)
    assert t2123["results"]["race_id"].str[:4].astype(int).max() == 2023
    assert t2123["races"]["season"].astype(int).max() == 2023
    assert t2123["test_out"]["season"].astype(int).max() == 2023
    assert not (t2123["results"]["source_part"] == "test_2024_2026").any()


@needs_data
@pytest.mark.parametrize("name", ["t2123", "t2126"])
def test_dev_rows_are_the_dev_merge(name, dev, request):
    T = request.getfixturevalue(name)
    n = len(dev["results"])
    head = T["results"].iloc[:n].reset_index(drop=True)
    assert _md5(head) == DEV_RESULTS_MD5                                # team fields and athlete_id, byte for byte
    races = T["races"]
    assert _md5(races[races["season"].astype(int) <= 2019].reset_index(drop=True)) == DEV_RACES_MD5
    assert T["effects"]["written_dev_id_changes"] == 0
    # dev athletes without test rows are copied as they are, except the display-only profile_id, which is
    # computed over the whole merge: a dev club-only record can link to a U SPORTS athlete whose span reaches 2021+
    test_ids = set(T["test_out"]["athlete_id"])
    a = T["athletes"].drop(columns=["profile_id"])
    da = dev["athletes"].astype(str).drop(columns=["profile_id"])
    keep = da[~da["athlete_id"].isin(test_ids)].reset_index(drop=True)
    assert _md5(a[a["athlete_id"].isin(set(keep["athlete_id"]))].reset_index(drop=True)) == _md5(keep)


@needs_data
@pytest.mark.parametrize("name", ["t2123", "t2126"])
def test_test_rows_attach_to_existing_ids(name, request):
    T = request.getfixturevalue(name)
    c = T["counts"]
    out = T["test_out"]
    assert c["usports_athletes_linked_to_2010_19_usports_history"] > 300
    assert c["of_which_2019_then_first_2021"] > 200
    # a test row whose exact name and sex raced 2019 for the same school carries that 2019 athlete's id
    dev = T["dev_final"]
    d19 = dev[(dev["race_id"].str[:4] == "2019") & (dev["is_usports"].astype(str) == "1")].copy()
    d19["k"] = [ma.name_key(n, f, l) for n, f, l in zip(d19["name_raw"], d19["first"], d19["last"])]
    d19["sex"] = d19["athlete_id"].str[0]
    one = d19.groupby(["sex", "k"]).filter(lambda g: g["athlete_id"].nunique() == 1 and g["team_code"].nunique() == 1)
    ref = one.groupby(["sex", "k"]).agg(aid=("athlete_id", "first"), team=("team_code", "first")).reset_index()
    t21 = out[(out["season"].astype(int) == 2021) & (out["is_usports"] == 1)].copy()
    t21["k"] = [ma.name_key(n, f, l) for n, f, l in zip(t21["name_raw"], t21["first"], t21["last"])]
    j = t21.merge(ref, on=["sex", "k"])
    j = j[(j["team_code"] == j["team"]) & ~j["athlete_id"].str.contains("#")]
    assert len(j) > 200
    assert (j["athlete_id"] == j["aid"]).mean() > 0.99
    # never one id twice in a test race (named / U SPORTS ids)
    named = out[~out["athlete_id"].str.contains(":x:", regex=False)]
    assert not named.duplicated(["race_id", "athlete_id"]).any()


@needs_data
def test_targets_and_rated_flags(t2123, t2126):
    assert t2123["counts"]["championship_targets_per_season"] == {2021: 10, 2022: 10, 2023: 10}
    assert t2126["counts"]["championship_targets"] == 60
    t = t2123["test_races"]
    intra = t[t["meet_id"].str.contains("intrasquad|time-trial")]
    assert len(intra) and (intra["rated"] == 0).all()


@needs_data
def test_team_rules_in_test_seasons(t2126):
    out = t2126["test_out"]
    s = out["season"].astype(int)
    assert not ((out["team_code"] == "TRIN") & s.isin([2025, 2026])).any()      # TWU: NAIA schedule from 2025
    assert ((out["team_code"] == "TRIN") & s.isin([2021, 2024]) & (out["is_usports"] == 1)).any()
    assert not out["race_id"].str.endswith("-col").pipe(lambda m: out.loc[m, "is_usports"] == 1).any()
    hc = out["team_raw"].str.strip().str.upper() == "HC"
    assert hc.any()
    assert (out.loc[hc & (out["is_usports"] == 1), "team_how"].isin(["same_season", "adjacent_season"])).all()
    assert (out.loc[hc & (out["is_usports"] == 0), "team_code"] == "").all()
