"""The staged parts gapfill_cw and manual_r2 in the merges (team inference, kept copies, season limits)."""
import merge_test  # noqa: E402
import pandas as pd
import pytest

import merge  # noqa: E402
from conftest import PROJECT

STAGING = PROJECT / "data/staging/gapfill_cw"

HAVE_DATA = (PROJECT / "data/interim/results_parts").exists() and (STAGING / "races.csv").exists()

needs_data = pytest.mark.skipif(not HAVE_DATA, reason="merge inputs (git-ignored parts) not available")

def _res(rows):
    """rows: (part, race_id, meet_id, team_raw, team_code(after recompute), isu, team_how, old_code, old_isu)."""
    d = pd.DataFrame(rows, columns=["part", "race_id", "meet_id", "team_raw", "team_code", "isu", "team_how",
                                    "old_code", "old_isu"])
    d["copy"] = d["part"] + ":" + d["race_id"]
    return d

# ------------------------------------------------------------------ real data
@pytest.fixture(scope="module")
def dev():
    if not HAVE_DATA:
        pytest.skip("merge inputs not available")
    return merge.run(write=False)

# ------------------------------------------------------------------ manual_r2 + U of C club
MANUAL = PROJECT / "data/staging/manual_r2"


def test_inferred_team_fills_only_what_the_merge_left_blank():
    res = _res([("gapfill_cw", "r1", "m", "", "", 0, "blank", "VICT", "1"),          # merge found nothing
                ("gapfill_cw", "r1", "m", "", "VICT", 1, "same_season", "VICT", "1"),  # merge agrees
                ("gapfill_cw", "r1", "m", "", "UBC", 1, "same_season", "VICT", "1"),   # merge says another school
                ("gapfill_cw", "r1", "m", "Club X", "", 0, "none", "VICT", "1"),       # has a team string: untouched
                ("html", "r2", "m", "", "", 0, "blank", "VICT", "1")])                 # other part: untouched
    races = pd.DataFrame(dict(copy=["gapfill_cw:r1", "html:r2"], chosen=["gapfill_cw:r1", "html:r2"]))
    log = pd.DataFrame(dict(row=[0], race_id=["r1"], athlete=["a"], team_raw=[""], status=["weak"],
                            team_code=["VICT"], evidence=["VICT: r0"]))
    st = merge.apply_inferred_teams(res, races, log)
    assert list(res["team_how"]) == ["team_inferred", "same_season", "same_season", "none", "blank"]
    assert list(res["team_code"]) == ["VICT", "VICT", "UBC", "", ""]
    assert st["filled_team_inferred"] == 1 and st["merge_rule_other_school"] == 1
    assert log.at[0, "status"] == "team_inferred"   # weak item agreed with the filled school: off the review list


def test_team_inferred_race_flag():
    out = pd.DataFrame(dict(race_id=["a", "a", "a", "b", "b"], team_raw=["", "", "UBC", "UBC", "Victoria"],
                            is_usports=[1, 1, 1, 1, 1],
                            team_how=["team_inferred", "same_season", "alias", "alias", "alias"]))
    tbl = pd.DataFrame(dict(race_id=["a", "b", "c"]))
    assert list(merge.team_inferred_flags(tbl, out)) == [1, 0, 0]


@needs_data
def test_dev_merge_holds_the_2010_19_staged_races_only(dev):
    staged = pd.read_csv(STAGING / "races.csv", dtype=str, keep_default_na=False)
    races = dev["races"]
    gf = races[races["chosen_source"] == "gapfill_cw"]
    assert len(gf) and gf["season"].astype(int).max() <= 2019
    assert races["race_id"].is_unique
    want = staged[staged["season"].astype(int) <= 2019]          # skipped races stay as rated=0 rows
    kept_or_alt = set(gf["race_id"]) | {a.split(":", 1)[1] for s in races["alt_sources"] for a in s.split("|")
                                         if a.startswith("gapfill_cw:")}
    assert set(want["race_id"]) == kept_or_alt                 # every staged race is kept once or is a known copy
    meets = pd.read_csv(PROJECT / "data/meets/meets.csv", dtype=str, keep_default_na=False)
    assert set(gf["meet_id"]) <= set(meets["meet_id"])


@needs_data
def test_sled_dog_2017_keeps_the_full_field_and_takes_school_names(dev):
    races = dev["races"].set_index("race_id")
    res = dev["results"]
    for sx in "FM":
        rid = f"2017-u-of-s-sled-dog-open-cross-country-{sx}"
        assert races.at[rid, "chosen_source"] == "html"
        assert f"gapfill_cw:{rid}-gf" in races.at[rid, "alt_sources"]
        r = res[res["race_id"] == rid]
        assert (r["team_how"] == "other_copy").sum() >= 20
        assert not ((r["team_raw"].str.startswith("x")) & (r["is_usports"] == 1) & (r["team_code"] == "")).any()


@needs_data
def test_2021_23_merge_takes_the_staged_2021_23_races():
    t = merge_test.run_test("2021-2023", write=False)
    tr = t["test_races"]
    gf = tr[tr["chosen_source"] == "gapfill_cw"]
    assert len(gf) and set(gf["season"].astype(int)) <= {2021, 2022, 2023}
    assert t["races"]["race_id"].is_unique
    assert "team_inferred" in t["races"].columns


def test_manual_r2_never_holds_2024_or_later():
    r = pd.read_csv(MANUAL / "races.csv", dtype=str, keep_default_na=False)
    assert r["season"].astype(int).max() <= 2023
    assert merge_test.EXTRA_PARTS.get("2024_2026", ()) == ()


@needs_data
def test_manual_r2_copies_replace_or_feed_the_gapfill_copies(dev):
    races = dev["races"].set_index("race_id")
    res = dev["results"]
    vikes = "2017-university-of-victoria-vikes-cross-country-invitational-"
    for div in ("F-6k", "F-8k", "M-10k", "M-8k"):          # TFRRS copy (teams) kept, racedaytiming copy dropped
        assert races.at[vikes + div, "chosen_source"] == "manual_r2"
        assert races.at[vikes + div, "alt_sources"] == f"gapfill_cw:{vikes}{div}"
    for sx in "FM":                                          # full field kept, TFRRS subset names the schools
        rid = f"2017-bc-cross-country-championships-{sx}"
        assert races.at[rid, "chosen_source"] == "gapfill_cw"
        assert races.at[rid, "alt_sources"] == f"manual_r2:{rid}"
        assert (res.loc[res["race_id"] == rid, "team_how"] == "other_copy").sum() >= 39
    staged = pd.read_csv(MANUAL / "races.csv", dtype=str, keep_default_na=False)
    want = set(staged.loc[(staged["season"].astype(int) <= 2019) & (staged["parse_status"] != "skipped"), "race_id"])
    kept = set(races.index[races["chosen_source"] == "manual_r2"])
    alt = {a.split(":", 1)[1] for s in races["alt_sources"] for a in s.split("|") if a.startswith("manual_r2:")}
    assert want == kept | alt and not (kept & alt)
