"""Athlete linking (xc_data/match_athletes.py): name variants, no-team rows, guards, review items."""
import match_athletes as ma  # noqa: E402
import pandas as pd
import pytest

import merge  # noqa: E402
from conftest import PROJECT


def _frame(rows):
    """rows: (race_id, season, sex, name, team_code[, team_raw])."""
    out = []
    for i, r in enumerate(rows):
        race, season, sex, name, team = r[:5]
        out.append(dict(race_id=race, season=season, date=f"{season}-10-{1 + i % 27:02d}", sex=sex, place=str(i + 1),
                        name_raw=name, first="", last="", team_code=team,
                        team_raw=r[5] if len(r) > 5 else team, is_usports=1 if team else 0, bib=""))
    return pd.DataFrame(out)

def _ids(rows, **kw):
    return ma.match(_frame(rows), **kw)["athlete_id"].tolist()

# ------------------------------------------------------------------ helpers
def results_rows(copy, part, runners, sex="F", season="2016", date="2016-10-01", meet_type="invitational"):
    """runners: list of (name, team_raw, time_s)."""
    rows = []
    for i, (name, team, t) in enumerate(runners, 1):
        rows.append(dict(race_id=copy.split(":")[1], place=str(i), name_raw=name, first="", last="",
                         team_raw=team, team_code="", time_s="" if t is None else str(t), status="FIN", bib="",
                         year_of_eligibility="", is_usports="0", part=part, copy=copy, file_season=season,
                         row_in_file=i - 1, season=season, date=date, sex=sex, meet_id="m", meet_type=meet_type))
    df = pd.DataFrame(rows)
    df["name_key"] = [ma.name_key(n) for n in df["name_raw"]]
    return df

def race_row(copy, part, status="ok", sex="F", date="2016-10-01", season="2016"):
    return dict(copy=copy, part=part, race_id=copy.split(":")[1], parse_status=status, sex=sex, date=date,
                season=season, meet_id="m", meet_type="invitational", has_results=True)

# ------------------------------------------------------------------ athletes
def _match_frame(rows):
    df = pd.DataFrame(rows, columns=["race_id", "season", "date", "sex", "place", "name_raw", "team_code", "bib"])
    df["first"] = ""
    df["last"] = ""
    df["is_usports"] = 1
    return df


def test_initials_are_one_first_name():
    assert ma.name_key("E.J. Boston") == ma.name_key("EJ Boston") == ma.name_key("E J Boston") == "ejboston"
    assert ma.name_key("J.K. MacAdam") == ma.name_key("JK MacAdam") == "jkmacadam"
    assert ma.name_parts("E.J. Boston", "Boston", "E.j.") == ("boston", "ej")      # swapped parse keeps both initials
    assert ma.name_key("Lisanne W Guerin", "Lisanne W", "Guerin") == "lisanneguerin"        # a middle initial is still dropped


@pytest.mark.parametrize("a,b", [("Maddy MacDonald", "Madeline MacDonald"), ("Rachael Edwards", "Rachelle Edwards"),
                                 ("Lizzie Laurie", "Elizabeth Laurie"), ("Jakub Misiek", "Jacob Misiek"),
                                 ("Ginny Anderson", "Virginia Anderson")])
def test_nickname_and_variant_first_names_link_on_the_same_team(a, b):
    ids = _ids([("r1", 2012, "F", a, "SASK"), ("r2", 2013, "F", b, "SASK")])
    assert ids[0] == ids[1]
    ids = _ids([("r1", 2012, "F", a, "SASK"), ("r2", 2013, "F", b, "CALG")])     # other team: two people
    assert ids[0] != ids[1]


@pytest.mark.parametrize("a,b", [("Natalie Kannenberg", "Natalie Kennanberg"),      # same first, surname 2 off
                                 ("Andrea Seccafien", "Andrea Secaffien"),
                                 ("Katlynn Rammage", "Katelynn Ramage"),            # both one letter off
                                 ("Jenny Hulbert", "Jennifer Hulburt")])            # nickname + one letter
def test_surname_spelling_variants_link_on_the_same_team_same_or_adjacent_season(a, b):
    for s2 in (2011, 2012):
        ids = _ids([("r1", 2011, "F", a, "STFX"), ("r2", s2, "F", b, "STFX")])
        assert ids[0] == ids[1]
    ids = _ids([("r1", 2011, "F", a, "STFX"), ("r2", 2014, "F", b, "STFX")])      # three seasons apart
    assert ids[0] != ids[1]
    ids = _ids([("r1", 2011, "F", a, "STFX"), ("r1", 2011, "F", b, "STFX")])      # one race: two people
    assert ids[0] != ids[1]


def test_variant_rule_keeps_short_surnames_and_two_off_first_names_apart():
    # short surname two letters off (could be another family), and a first name two letters off: not linked
    assert len(set(_ids([("r1", 2011, "M", "Sam Marin", "TORO"), ("r2", 2011, "M", "Sam Morey", "TORO")]))) == 2
    assert len(set(_ids([("r1", 2011, "M", "Julian MacLennan", "STFX"),
                         ("r2", 2011, "M", "Jullian MacLean", "STFX")]))) == 2


def test_truncated_surname_links_across_adjacent_seasons():
    ids = _ids([("r1", 2010, "F", "Charlotte Marcotte-Toa", "TORO"), ("r2", 2011, "F", "Charlotte Marcotte-Toale", "TORO")])
    assert ids[0] == ids[1]


def test_cluster_guard_never_joins_two_runners_from_one_race():
    # 'Brett Meidinger' ~ 'Brent Meiddinger' ~ 'Brent Meidinger' would chain two runners who raced each other
    ids = _ids([("r1", 2012, "M", "Brett Meidinger", "WLAU"), ("r1", 2012, "M", "Brent Meidinger", "WLAU"),
                ("r2", 2012, "M", "Brent Meiddinger", "WLAU")])
    assert ids[0] != ids[1]
    assert len(set(ids)) == 2


def test_no_team_rows_link_only_on_an_exact_name():
    rows = [("r1", 2014, "M", "Will Riley", "UBC"), ("r2", 2015, "M", "Will Riley", "UBC"),
            ("r3", 2018, "M", "Will Riley", "", ""),                  # post-collegiate, no team listed: linked
            ("r4", 2018, "M", "Will Riley", "", "Unattached"),        # 'Unattached' is no team: linked
            ("r5", 2018, "M", "Will Riley", "", "Bison Track Club"),  # a club is a team: not linked
            ("r6", 2016, "M", "William Riley", "", ""),               # not the exact name: not linked
            ("r7", 2012, "M", "Will Riley", "", "")]                  # two seasons before: not linked
    ids = _ids(rows)
    assert ids[2] == ids[3] == ids[0]
    assert ids[4] != ids[0] and ids[5] != ids[0] and ids[6] != ids[0]
    assert ids[4].startswith("M:x:")


def test_no_team_rows_stay_apart_when_two_runners_share_the_name():
    ids = _ids([("r1", 2014, "M", "Kevin Smith", "UBC"), ("r2", 2014, "M", "Kevin Smith", "TORO"),
                ("r3", 2015, "M", "Kevin Smith", "", "")])
    assert ids[2].startswith("M:x:")


def test_no_team_row_never_lands_in_a_race_the_athlete_is_in():
    ids = _ids([("r1", 2014, "M", "Will Riley", "UBC"), ("r2", 2015, "M", "Will Riley", "UBC"),
                ("r2", 2015, "M", "Will Riley", "", "")])
    assert ids[0] == ids[1] and ids[2] != ids[1]


def test_no_team_listed():
    for s in ("", " ", "Unattached", "UNATT", "Unattached-N", "Unattached Alberta", "Independent", "814"):
        assert ma.no_team_listed(s), s
    for s in ("Bison Track Club", "Purdue", "Running Room", "Excel Athletica"):
        assert not ma.no_team_listed(s), s


def test_unresolved_items(tmp_path):
    p = tmp_path / "u.csv"
    pd.DataFrame([dict(sex="M", athlete_ids="M:a | M:b", seasons="2010", team="STFX", reason="r", scope="dev"),
                  dict(sex="F", athlete_ids="F:c | F:d", seasons="2022", team="UBCO", reason="r", scope="test")]).to_csv(p, index=False)
    rv = ma.unresolved_items(p, "dev", ["M:a", "M:b"])
    assert rv["kind"].tolist() == ["unresolved_inconsistency"] and rv["pair"].iat[0] == "M:a | M:b"
    with pytest.raises(ValueError, match="unknown athlete ids"):
        ma.unresolved_items(p, "dev", ["M:a"])


@pytest.mark.skipif(not (PROJECT / "data/interim/merged/results.csv").exists(), reason="merge not run")
def test_merged_output_has_the_missed_link_fixes():
    res = pd.read_csv(PROJECT / "data/interim/merged/results.csv", dtype=str, keep_default_na=False)
    rv = pd.read_csv(PROJECT / "data/interim/merged/athlete_review.csv", dtype=str, keep_default_na=False)
    aid = lambda name, race: res.loc[(res["name_raw"] == name) & res["race_id"].str.startswith(race), "athlete_id"]
    assert aid("Natalie Kannenberg", "2010-aus").iat[0] == aid("Natalie Kennanberg", "2010").iat[0]
    # two Olivier Bélands in 2013: Laval and Sherbrooke are two people, Sherbrooke continues 2011-16
    b = res[(res["race_id"].str[:4] == "2013") & res["name_raw"].str.contains("land", case=False)
            & res["name_raw"].str.contains("Olivier")]
    assert set(b.loc[b["team_code"] == "LAVA", "athlete_id"]) == {"M:beland-olivier@2013LAVA"}
    assert set(b.loc[b["team_code"] == "SHER", "athlete_id"]) == {"M:beland-olivier"}
    assert (rv["kind"] == "unresolved_inconsistency").sum() >= 4
    ids = res[~res["athlete_id"].str.contains(":x:", regex=False)].groupby(["race_id", "athlete_id"]).size()
    assert ids.max() == 1


def test_same_runners_far_apart_in_time_are_not_merged_but_reported():
    names = [(f"Runner {c}{c}", "Laval", 1500 + i) for i, c in enumerate("abcdefgh")]
    res = pd.concat([results_rows("pdfA:2016-r-F", "pdfA", names),
                     results_rows("pdfB:2017-r-F", "pdfB", names, season="2017", date="2017-10-28")],
                    ignore_index=True)
    races = pd.DataFrame([race_row("pdfA:2016-r-F", "pdfA"),
                          race_row("pdfB:2017-r-F", "pdfB", date="2017-10-28", season="2017")])
    races, decisions, cross = merge.resolve_duplicates(races, res, merge.find_duplicates(races, res))
    assert len(decisions) == 0 and len(cross) == 1        # the RSEQ 2016/2017 trap is flagged, not merged


def test_same_name_same_season_two_teams_are_two_people():
    df = _match_frame([
        ("r1", 2017, "2017-09-10", "M", 3, "Jacob Smith", "WLAU", ""),
        ("r2", 2017, "2017-09-24", "M", 9, "Jacob Smith", "MANI", ""),
        ("r3", 2018, "2018-09-15", "M", 4, "Jacob Smith", "WLAU", ""),
        ("r4", 2018, "2018-10-27", "M", 2, "SMITH, Jacob", "WLAU", ""),
    ])
    m = ma.match(df)
    ids = m["athlete_id"].tolist()
    assert ids[0] != ids[1]                      # same season, two teams
    assert ids[0] == ids[2] == ids[3]            # the Laurier one continues in 2018 ("LAST, First" too)
    assert (m["review"]["kind"] == "same_name_same_season").any()


def test_name_normalisation_and_fuzzy_auto_merge():
    assert ma.name_key("DESGAGNÉS, Jean-Simon") == ma.name_key("Jean Simon Desgagnes") == "jeansimondesgagnes"
    assert ma.name_key("Craig Klomp R") == ma.name_key("Craig Klomp")
    assert ma.name_key("SMITH, John SO") == "johnsmith"
    df = _match_frame([
        ("r1", 2016, "2016-09-10", "M", 3, "Sean Ibbott", "TREN", ""),
        ("r2", 2017, "2017-09-24", "M", 5, "Sean Ibbot", "TREN", ""),        # typo, same team, next season
        ("r3", 2017, "2017-10-01", "M", 6, "Matt Napier", "MCMA", ""),
        ("r4", 2018, "2018-10-01", "M", 6, "Matthew Napier", "MCMA", ""),   # nickname, adjacent season
        ("r5", 2014, "2014-10-01", "M", 7, "Kevin Bedard", "LAVA", ""),
        ("r6", 2019, "2019-10-01", "M", 7, "Keven Bedard", "SHER", ""),     # typo but other team, far apart
    ])
    ids = ma.match(df)["athlete_id"].tolist()
    assert ids[0] == ids[1] and ids[2] == ids[3]
    assert ids[4] != ids[5]


def test_duplicate_listing_in_one_race_gets_two_ids():
    df = _match_frame([
        ("dm", 2019, "2019-10-05", "M", 31, "Eric Hill", "WLAU", "42"),
        ("dm", 2019, "2019-10-05", "M", 75, "Eric Hill", "WLAU", "49"),
    ])
    ids = ma.match(df)["athlete_id"].tolist()
    assert ids[0] != ids[1]
