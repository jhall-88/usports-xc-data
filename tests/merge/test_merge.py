"""The 2010-19 merge: duplicate copies, rated flags, overrides, review decisions, the merged output contract."""
import datetime as dt
import json

import match_athletes as ma  # noqa: E402
import pandas as pd
import pytest

import merge  # noqa: E402
from conftest import PROJECT, race_row, results_rows


# ------------------------------------------------------------------ helpers
# ------------------------------------------------------------------ result overrides
def _ov(rows):
    return pd.DataFrame([dict(race_id=a, name_raw=b, field=c, new_value=d, reason="r") for a, b, c, d in rows])

# ------------------------------------------------------------------ 2017 Nationals team PDFs
PDF_TEXT = """================ 8K WOMENS TEAM RESULTS ==================
4. 124 University of Victoria ( 29:51.23 2:29:16.16 1:25.78)
==================================================
1 13 Alison Hooper 29:02.18
6 ( 52) Andie Wood 30:48.30
"""

# ------------------------------------------------------------------ review decisions
def _review_rows():
    rv = pd.DataFrame([
        dict(kind="fuzzy_typo2", sex="F", key="ab|ac", athlete_id="F:a | F:b", evidence="e1", needs_check=1,
             pair="F:a | F:b"),
        dict(kind="team_unresolved_weak", sex="F", key="zoe", athlete_id="F:zoe",
             evidence="2017-r-F: 'University o' left blank; same-season races: SASK: s", needs_check=1, pair=""),
        dict(kind="over_5_seasons", sex="M", key="", athlete_id="M:x", evidence="e3", needs_check=1, pair=""),
    ])
    rv["target"] = merge.review_targets(rv)
    rv["item_id"] = [ma.item_id(*x) for x in zip(rv["kind"], rv["sex"], rv["key"], rv["athlete_id"], rv["evidence"])]
    return rv

MERGED = PROJECT / "data/interim/merged/results.csv"

needs_data = pytest.mark.skipif(not MERGED.exists(), reason="merged data (git-ignored) not available")


# ------------------------------------------------------------------ de-duplication
def test_duplicate_copies_are_found_and_one_is_kept():
    names = [(f"Runner {c}{c}", "Guelph", 1200 + i) for i, c in enumerate("abcdefghij")]
    html = results_rows("html:2016-x-F", "html", names)
    pdf = results_rows("pdfA:2016-x-pdf-F", "pdfA", [(n, t, s + 0.4) for n, t, s in names])   # same race, other copy
    other = results_rows("pdfA:2016-y-F", "pdfA", [(n, t, s + 60) for n, t, s in names])       # same runners, other race
    res = pd.concat([html, pdf, other], ignore_index=True)
    races = pd.DataFrame([race_row("html:2016-x-F", "html", status="partial"),
                          race_row("pdfA:2016-x-pdf-F", "pdfA"), race_row("pdfA:2016-y-F", "pdfA")])
    pairs = merge.find_duplicates(races, res)
    assert {(p.a, p.b) for p in pairs.itertuples()} == {("html:2016-x-F", "pdfA:2016-x-pdf-F")}
    races, decisions, cross = merge.resolve_duplicates(races, res, pairs)
    chosen = races.set_index("copy")["chosen"]
    assert chosen["html:2016-x-F"] == chosen["pdfA:2016-x-pdf-F"] == "pdfA:2016-x-pdf-F"   # ok beats partial
    assert chosen["pdfA:2016-y-F"] == "pdfA:2016-y-F"
    assert len(decisions) == 1 and decisions.iloc[0]["place_diff"] == 0


def test_division_relisting_never_beats_the_full_race():
    full = [(f"Runner {c}{c}", "McGill", 1200 + i) for i, c in enumerate("abcdefghijklmnop")]
    sub = full[1::2]          # a division re-listing: every other runner, renumbered
    res = pd.concat([results_rows("pdfB:2018-m-F", "pdfB", full),
                     results_rows("pdfB:2018-m-F-col", "pdfB", sub)], ignore_index=True)
    races = pd.DataFrame([race_row("pdfB:2018-m-F", "pdfB", status="partial"),
                          race_row("pdfB:2018-m-F-col", "pdfB", status="ok")])
    races, decisions, _ = merge.resolve_duplicates(races, res, merge.find_duplicates(races, res))
    assert set(races["chosen"]) == {"pdfB:2018-m-F"}
    assert decisions.iloc[0]["reason"].startswith("division")


# ------------------------------------------------------------------ rated flag
def test_rated_flag_rules():
    races = pd.DataFrame([
        dict(race_id="r1", meet_id="2019-western-purple-white-intrasquad", meet_type="other", parse_status="ok",
             has_results=True),
        dict(race_id="r2", meet_id="2019-small-open", meet_type="invitational", parse_status="ok", has_results=True),
        dict(race_id="r3", meet_id="2019-big-open", meet_type="invitational", parse_status="ok", has_results=True),
        dict(race_id="r4", meet_id="2019-us", meet_type="us_meet", parse_status="skipped", has_results=False),
    ])
    rows = []
    for rid, n in (("r1", 20), ("r2", 4), ("r3", 6)):
        for i in range(n):
            rows.append(dict(race_id=rid, status="FIN", is_usports=1, athlete_id=f"{rid}-{i}",
                             team_code="WEST" if rid == "r1" else "GUEL"))
    out = merge.rated_flags(races, pd.DataFrame(rows)).set_index("race_id")
    assert out["rated"].to_dict() == {"r1": 0, "r2": 0, "r3": 1, "r4": 0}
    assert "intrasquad" in out.at["r1", "rated_reason"] and "fewer than 5" in out.at["r2", "rated_reason"]
    assert out.at["r3", "n_usports"] == 6


@pytest.mark.skipif(not (PROJECT / "data/interim/merged/results.csv").exists(), reason="merge not run")
def test_merged_output_contract():
    races = pd.read_csv(PROJECT / "data/meets/races.csv", dtype=str, keep_default_na=False)
    res = pd.read_csv(PROJECT / "data/interim/merged/results.csv", dtype=str, keep_default_na=False)
    assert races["race_id"].is_unique
    assert set(res["race_id"]) <= set(races["race_id"])
    t = pd.to_numeric(res["time_s"], errors="coerce").dropna()
    assert t.between(600, 4000).all()
    assert set(res["league"]) <= {"USPORTS", "other"}
    assert (res.loc[res["is_usports"] == "1", "league"] == "USPORTS").all()
    assert set(races["rated"]) <= {"0", "1"}


def test_merge_reads_the_backfill_part():
    assert "backfill" in merge.PARTS and min(merge.SEASONS) == 2010 and max(merge.SEASONS) == 2019


def test_result_overrides_apply_and_fail_loudly():
    res = pd.DataFrame(dict(race_id=["x", "x", "x"], name_raw=["A One", "Jessy Lacourse", "C Three"],
                            place=["77", "78", "79"], time_s=["2459", "", "2460"], status=["FIN"] * 3,
                            team_raw=["Laval"] * 3))
    log = merge.apply_result_overrides(res, _ov([("x", "Jessy Lacourse", "status", "DNF"),
                                                ("x", "Jessy Lacourse", "place", "")]))
    assert res.loc[1, "status"] == "DNF" and res.loc[1, "place"] == "" and len(log) == 2
    assert res.loc[2, "place"] == "79"                                   # runners behind keep source places
    with pytest.raises(ValueError, match="matches no row"):
        merge.apply_result_overrides(res, _ov([("x", "Nobody", "status", "DNF")]))


def test_the_overrides_file_is_valid_and_has_the_lacourse_dnf():
    ov = merge.load_result_overrides(PROJECT / "data/ref/result_overrides.csv")
    lac = ov[(ov["name_raw"] == "Jessy Lacourse") & (ov["race_id"] == "2019-rseq-cross-country-champs-F")]
    assert dict(zip(lac["field"], lac["new_value"])) == {"status": "DNF", "time_s": "", "place": ""}


def test_team_pdf_fills_rows_by_name_and_time():
    rid = "2017-usports-cross-country-championship-F"
    res = pd.DataFrame(dict(race_id=rid, name_raw=["Alison Hooper", "Andy Wood", "Regan Yee"], first="", last="",
                            time_s=["1743.0", "1849.0", "1675.0"], team_raw="", team_code="", isu=1,
                            team_how="blank", meet_id="2017-usports", meet_type="nationals"))
    res["name_key"] = [ma.name_key(n) for n in res["name_raw"]]
    log, _ = merge.fill_from_team_pdfs(res, pdfs={rid: "unused"}, parsed={rid: merge.parse_team_text(PDF_TEXT)})
    assert res["team_code"].tolist() == ["VICT", "VICT", ""]          # 'Andy' matched by time + surname
    assert res.loc[0, "team_how"] == "official_team_pdf" and res.loc[0, "team_raw"] == "University of Victoria"
    assert log["status"].str.startswith("matched").sum() == 2


def test_empty_decisions_are_a_no_op(tmp_path):
    f = tmp_path / "review_decisions.json"
    f.write_text("{}")
    assert merge.load_decisions(f) == {}
    assert merge.load_decisions(tmp_path / "missing.json") == {}


def test_decisions_become_actions(tmp_path):
    rv = _review_rows()
    ids = rv["item_id"].tolist()
    dec = {ids[0]: dict(choice="same", at="t"), ids[1]: dict(choice="team", team="SASK", at="t"),
           ids[2]: dict(choice="unsure", at="t"), "deadbeef0000": dict(choice="different", at="t")}
    f = tmp_path / "review_decisions.json"
    f.write_text(json.dumps(dec))
    plan = merge.plan_decisions(merge.load_decisions(f), rv)
    assert plan["same"] == {frozenset({"F:a", "F:b"})}
    assert plan["team"] == [("team_unresolved_weak", "F", "zoe", "race:2017-r-F", "SASK")]
    assert plan["unsure"] == {ids[2]}
    assert any(r["applied"].startswith("orphaned") for r in plan["log"])
    out = pd.DataFrame(dict(sex="F", name_key=["zoe", "zoe"], team_code="", race_id=["2017-r-F", "2017-q-F"],
                            season="2017", is_usports=1, isu=1, league="USPORTS", team_how="blank"))
    assert merge.apply_team_decisions(out, plan) == 1
    assert out["team_code"].tolist() == ["SASK", ""] and out.loc[0, "team_how"] == "review_decision"


@pytest.mark.skipif(not (PROJECT / "data/interim/merged/athletes.csv").exists(), reason="merge not run")
def test_merged_output_has_the_fixes():
    ath = pd.read_csv(PROJECT / "data/interim/merged/athletes.csv", dtype=str, keep_default_na=False)
    res = pd.read_csv(PROJECT / "data/interim/merged/results.csv", dtype=str, keep_default_na=False)
    assert "unverified" in ath.columns
    assert {"M:johnson-matt@2010REGI", "M:johnson-matthew@2015REGI"} <= set(ath["athlete_id"])
    lac = res[(res["race_id"] == "2019-rseq-cross-country-champs-F") & (res["name_raw"] == "Jessy Lacourse")]
    assert lac["status"].tolist() == ["DNF"] and lac["place"].tolist() == [""]
    oua = res[res["race_id"].str.startswith("2018-oua-xc-championships")]
    assert (oua.loc[oua["team_raw"] == "LAKEHEAD THUNDRWLVS", "is_usports"] == "1").all()
    nat = res[res["race_id"].str.startswith("2017-usports") & (res["is_usports"] == "1")]
    assert (nat["team_code"] == "").sum() <= 5
    ids = res[res["is_usports"] == "1"].groupby(["race_id", "athlete_id"]).size()
    assert ids.max() == 1                                       # never one athlete twice in a race


@needs_data
def test_club_rows_and_split_names_in_the_merged_data():
    res = pd.read_csv(MERGED, dtype=str, keep_default_na=False)
    club = res[res["race_id"].str.startswith("2016-rseq-aus-interlock-unb-stu-xc-invitational")
               & (res["team_raw"] == "Club U. Montréal")]
    assert len(club) == 24 and (club["is_usports"] == "0").all()          # the club, not U. Montréal
    assert not club["name_raw"].str.contains(r"\bClub\b").any()
    bad = res[res["race_id"].str[:4].isin(["2014", "2015", "2016"])
              & res["name_raw"].str.contains(r"\b(?:Univ\.?|Université|Wilfred)$|\s(?:Univ\.|Université)\s", regex=True)]
    assert bad.empty, bad[["race_id", "name_raw"]].head().to_dict("records")
    doan = res[res["athlete_id"] == "M:tran-doanbang"]
    assert len(doan) == 11 and set(doan["team_code"]) == {"UQAM"}              # one identity, 2015-17
    digby = res[res["name_raw"].str.lower() == "erica digby"]
    assert (digby["is_usports"] == "0").all()                                 # Vancouver Thunderbirds = club
    und = res[res["race_id"] == "2013-und-invitational-M"]
    assert len(und) == 77 and int((und["team_code"] == "WIND").sum()) == 4
