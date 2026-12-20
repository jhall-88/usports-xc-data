"""Team mapping (xc_data/teams.py, data/ref/team_aliases.csv, meet- and part-scoped aliases)."""
import re

import match_athletes as ma  # noqa: E402
import pandas as pd
import pytest
from xc_data.teams import (  # noqa: E402
    map_team,
    normalise_team,
    resolve_team,
    strip_tags,
)

import merge  # noqa: E402
from conftest import PROJECT


def _fill_frame(rows):
    """rows: (race_id, meet_type, season, name, team_raw, team_code, isu, team_how)."""
    d = pd.DataFrame([dict(race_id=r[0], copy="p:" + r[0], name_raw=r[3], meet_type=r[1], season=r[2], sex="F", name_key=r[3],
                           team_raw=r[4], team_code=r[5], isu=r[6], team_how=r[7], meet_id=r[0]) for r in rows])
    races = pd.DataFrame(dict(copy=sorted(set(d["copy"])), chosen=sorted(set(d["copy"]))))
    return d, races

def _res(rows):
    """rows: (part, race_id, meet_id, team_raw, team_code(after recompute), isu, team_how, old_code, old_isu)."""
    d = pd.DataFrame(rows, columns=["part", "race_id", "meet_id", "team_raw", "team_code", "isu", "team_how",
                                    "old_code", "old_isu"])
    d["copy"] = d["part"] + ":" + d["race_id"]
    return d


def test_team_mapping():
    assert map_team("St Mary's") == ("STMA", 1)
    assert map_team("STMU", "augustana") == ("", 0)          # St. Mary's Calgary (ACAC)
    assert map_team("REDS") == ("UNB", 1)
    assert map_team("UBC Thunderbirds") == ("UBC", 1)       # merge-step code (not in the uwaggs ref file)
    assert map_team("C. A. Université Laval") == ("LAVA", 1)
    assert map_team("zUnattached") == ("", 0)
    assert map_team("ROOKIES", "western-intrasquad") == ("WEST", 1)


# ------------------------------------------------------------ guest and rookie tags
def test_guest_prefix_maps_to_the_school():
    # 2012 CIS: 'Z DALHOUSIE' is a Dalhousie runner listed as a guest / non-scorer
    assert resolve_team("Z DALHOUSIE") == ("DALH", 1, "guest_prefix")
    assert map_team("Z ST. MARY'S") == ("STMA", 1)
    assert map_team("Z CONCORDIA") == ("CONC", 1)
    assert strip_tags("Z DALHOUSIE") == ("DALHOUSIE", "guest_prefix")
    # an ambiguous remainder stays ambiguous (resolved per athlete later), never non-U SPORTS by accident
    assert resolve_team("Z NEW BRUNSWICK")[1:] == (None, "ambiguous")


def test_guest_prefix_does_not_rescue_clubs_alumni_or_us_meet_names():
    for s in ("Z UNATTACHED", "z Windsor Alum", "z Western Ontario Alum", "z Queen's U. Alum", "Z UNIV.TORONTO TC",
              "z Missouri Redshirt"):
        assert map_team(s) == ("", 0), s
    # unsafe US-meet aliases stay unsafe behind a tag
    assert map_team("Z ST. MARY'S", "x", "us_meet") == ("", 0)
    assert resolve_team("Z ST. MARY'S", "x", "us_meet")[2] == "unsafe"


def test_rookie_and_class_tags():
    assert resolve_team("DAL-R") == ("DALH", 1, "class_tag")
    assert resolve_team("R York") == ("YORK", 1, "class_tag")
    assert resolve_team("FR U. of Victoria") == ("VICT", 1, "class_tag")
    assert resolve_team("Guelph (R)")[:2] == ("GUEL", 1)
    assert map_team("Lions Gate R") == ("", 0)              # a club with a tag is still a club
    assert strip_tags("DALHOUSIE") is None and strip_tags("R") is None
    # tags never override a real alias match
    assert resolve_team("Dalhousie")[2] == "alias"


def test_bib_in_team_column_is_a_blank_team():
    assert normalise_team("471") == "" and resolve_team("471") == ("", 0, "blank")
    assert normalise_team("117 McMaster Marauders") == "MCMASTER MARAUDERS"     # unchanged rule


# ------------------------------------------------------------ backfill team strings
@pytest.mark.parametrize("raw,code", [
    ("TRENT EXCALABUR", "TREN"), ("Trent Excalibur", "TREN"), ("Inuk UQAC", "UQAC"), ("UQAC Inuk", "UQAC"),
    ("U.Quenns", "QUEE"), ("Lakehead T'Wolves", "LAKE"), ("UMoncton", "MONC"), ("TrinityWesternSpartn", "TRIN"),
    ("TrinityWstrnSpartans", "TRIN"), ("U Trinity Wester", "TRIN"), ("Saint Thomas", "STTH"), ("X-MEN", "STFX"),
    ("St. F University", "STFX"), ("Wilfred Laurier", "WLAU"), ("Laurentian Lady Vees", "LAUR"),
    ("Quebec a Montreal", "UQAM"), ("Uqar (lévis)", "UQAR"), ("U of S Green", "SASK"), ("Bears Pandas", "ALBE"),
    ("ROYAL MILITARY COLLE 3", "RMC"), ("University of NB", "UNB"),
])
def test_backfill_short_forms(raw, code):
    assert map_team(raw) == (code, 1), raw


def test_backfill_ambiguous_and_non_usports_strings():
    # 'UDM' is Moncton in Atlantic meets; elsewhere it is resolved per athlete (2012 Vic Matthews: Moncton runners)
    assert map_team("UDM", "x", "", "ATL") == ("MONC", 1)
    assert resolve_team("UDM")[1] is None
    assert map_team("Universite de Mo", "x", "", "ATL") == ("MONC", 1) and resolve_team("Universite de Mo")[1] is None
    # 'Trois-Rivieres' / 'Chicoutimi' can be the cegeps: per athlete
    assert resolve_team("TROIS-RIVIÈRES")[1] is None and resolve_team("Chicoutimi")[1] is None
    assert resolve_team("New Brunswick")[1] is None
    # Club UdeM (McGill opens 2011-15): the university's club, UdeM ran no RSEQ champs then
    assert map_team("CLUB UDEM") == ("", 0)
    assert map_team("Trinity College") == ("", 0)       # Hartford, not Trinity Western
    assert map_team("UWO TRACK") == ("", 0)
    # meet-specific mascots
    assert map_team("Gaels", "2013-university-of-waterloo-don-mills-open") == ("QUEE", 1)
    assert map_team("Badgers", "2012-don-mills-open") == ("BROC", 1)
    assert map_team("Western Universi", "2012-hargett-harrison-xc", "us_meet") == ("WEST", 1)


def test_alias_table_is_clean():
    t = pd.read_csv(PROJECT / "data/ref/team_aliases.csv", dtype=str, keep_default_na=False)
    assert t["alias_normalised"].is_unique
    assert list(t["alias_normalised"]) == sorted(t["alias_normalised"])
    assert set(t["is_usports"]) <= {"0", "1", ""}
    assert (t.loc[t["is_usports"] == "1", "team_code"] != "").all()


def test_bib_team_race_is_filled_by_the_same_season_rule():
    """A race whose team column holds bibs: the runners get their school from their other races that season."""
    from conftest import race_row, results_rows
    vic = results_rows("bf:2011-vic-M", "backfill", [("Ann Ames", "471", 1000), ("Bea Bell", "472", 1010),
                                                     ("Cat Cole", "Guelph", 1020)], season="2011", date="2011-10-15")
    other = []
    for k, (rid, d) in enumerate([("2011-a-M", "2011-09-10"), ("2011-b-M", "2011-09-24")]):
        other.append(results_rows(f"bf:{rid}", "backfill", [("Ann Ames", "Guelph", 1000), ("Bea Bell", "Toronto", 1010)],
                                  season="2011", date=d))
    res = pd.concat([vic] + other, ignore_index=True)
    out = [resolve_team(t, m, mt) for t, m, mt in zip(res["team_raw"], res["meet_id"], res["meet_type"])]
    res["team_code"] = [o[0] for o in out]
    res["isu"] = [o[1] for o in out]
    res["team_how"] = [o[2] for o in out]
    races = pd.DataFrame([race_row(c, "backfill", season="2011", date=d) for c, d in
                          [("bf:2011-vic-M", "2011-10-15"), ("bf:2011-a-M", "2011-09-10"), ("bf:2011-b-M", "2011-09-24")]])
    races["chosen"] = races["copy"]
    merge.fill_teams(res, races, pd.DataFrame())
    v = res[res["copy"] == "bf:2011-vic-M"].set_index("name_raw")
    assert v.at["Ann Ames", "team_code"] == "GUEL" and v.at["Ann Ames", "isu"] == 1
    assert v.at["Bea Bell", "team_code"] == "TORO" and v.at["Bea Bell", "team_how"] == "same_season"


# ------------------------------------------------------------------ team aliases
def test_new_aliases_map_the_reviewed_strings():
    assert resolve_team("LAKEHEAD THUNDRWLVS")[:2] == ("LAKE", 1)
    assert resolve_team("WINDSOR ON")[:2] == ("WIND", 1)
    assert resolve_team("Univ. of Victoria", "2013-charles-bowles", "us_meet")[:2] == ("VICT", 1)   # explicit: safe
    assert resolve_team("Victoria", "2013-charles-bowles", "us_meet")[1] == 0                      # bare: still unsafe
    assert resolve_team("Univ. du Qc en Outaouais")[:2] == ("UQO", 1)
    assert resolve_team("UCAC")[1] == 0                                                            # a club, kept out


def test_meet_aliases_override_the_collegial_rule_only_at_their_meet():
    meets = pd.DataFrame(dict(meet_id=["m"], location=["Kingston, ON"], conference=[""]))
    al = [("2014-st-lawrence-college-invitational-", "QUEEN S EXH", "QUEE")]
    res = pd.DataFrame(dict(race_id=["2014-st-lawrence-college-invitational-M-col"] * 2 + ["2014-other-M-col"],
                            team_raw=["QUEEN'S EXH", "FANSHAWE", "QUEEN'S EXH"], meet_id="m", meet_type="other",
                            team_code="", is_usports="0"))
    out = merge.recompute_teams(res, meets, al)
    assert list(zip(out["team_code"], out["isu"], out["team_how"])) == [
        ("QUEE", 1, "meet_alias"), ("", 0, "collegial_race"), ("", 0, "collegial_race")]


def test_us_meet_string_resolved_by_three_same_season_teammates():
    """uOttawa at a NY meet: 3 of 7 'Ottawa' runners are OTTA at the OUA final that season, none elsewhere."""
    rows = [("2014-oua-F", "conference", "2014", f"r{i}", "Ottawa Gee-Gees", "OTTA", 1, "alias") for i in range(3)]
    rows += [("2014-hamilton-F", "us_meet", "2014", f"r{i}", "Ottawa", "OTTA", 0, "unsafe") for i in range(7)]
    res, races = _fill_frame(rows)
    st = merge.fill_teams(res, races, pd.DataFrame())
    us = res[res["race_id"] == "2014-hamilton-F"]
    assert (us["isu"] == 1).all() and (us["team_code"] == "OTTA").all()
    assert st["us_unsafe_resolved_teammates_new_rule"] == 7


def test_us_meet_string_not_resolved_when_a_runner_points_elsewhere():
    rows = [("2014-oua-F", "conference", "2014", f"r{i}", "Ottawa Gee-Gees", "OTTA", 1, "alias") for i in range(3)]
    rows += [("2014-cw-F", "conference", "2014", "r6", "Alberta", "ALBE", 1, "alias")]
    rows += [("2014-hamilton-F", "us_meet", "2014", f"r{i}", "Ottawa", "OTTA", 0, "unsafe") for i in range(7)]
    res, races = _fill_frame(rows)
    merge.fill_teams(res, races, pd.DataFrame())
    us = res[res["race_id"] == "2014-hamilton-F"]
    assert (us["isu"] == 1).sum() == 3            # only the runners confirmed one by one


# ------------------------------------------------------------------ typo duplicates
def test_hyphen_glued_class_tag_is_stripped():
    assert ma.name_key("Ryan Cassidy-FR") == ma.name_key("Ryan Cassidy") == "ryancassidy"
    assert ma.name_key("Anne Smith-Jones") == "annesmithjones"


# ------------------------------------------------------------------ teams
def test_us_meet_unsafe_aliases():
    assert map_team("Western") == ("WEST", 1)
    assert map_team("Western", "2016-x", "us_meet") == ("", 0)
    assert resolve_team("Western", "2016-x", "us_meet")[2] == "unsafe"
    assert map_team("Western Mustangs", "2016-x", "us_meet") == ("WEST", 1)       # full name is safe
    for s in ("Concordia", "St. Mary's", "St. Thomas", "Carleton", "Memorial", "Queens University"):
        assert map_team(s, "2016-x", "us_meet") == ("", 0), s
        assert map_team(s)[1] == 1, s
    assert map_team("Saint Mary's Huskies", "x", "us_meet") == ("STMA", 1)
    # prefixes / variants can't sneak an unsafe alias in at a US meet
    assert map_team("Concordia Univ", "x", "us_meet") == ("", 0)
    assert map_team("Western Univ", "x", "us_meet") == ("", 0)


def test_team_table_new_codes_short_forms_and_garbled_accents():
    assert map_team("MacEwan Griffins") == ("MACE", 1)
    assert map_team("Thompson Rivers University") == ("TRU", 1)
    assert map_team("UBC Thunderbirds") == ("UBC", 1)
    assert map_team("Nipissing Lakers") == ("NIPI", 1)
    assert map_team("U of M", "2019-manitoba-bisons-time-trial") == ("MANI", 1)
    assert map_team("UofC") == ("CALG", 1) and map_team("UCAL") == ("CALG", 1) and map_team("UofS") == ("SASK", 1)
    assert map_team("Universit� de Sherbrooke") == ("SHER", 1)
    assert map_team("St. Francis Xavier X") == ("STFX", 1)                         # Hy-Tek truncation
    assert resolve_team("University o")[1] is None                                 # ambiguous: per athlete
    assert map_team("Ottawa Lions") == ("", 0) and map_team("Carleton Nordic") == ("", 0)
    assert map_team("UdeM", "x", "", "ATL") == ("MONC", 1) and map_team("UdeM") == ("UdeM", 1)
    assert normalise_team("117 McMaster Marauders") == "MCMASTER MARAUDERS"


def test_same_season_rule_for_truncated_teams():
    ev = merge.build_evidence(pd.DataFrame(dict(
        sex=["F", "F", "F", "F", "M"], name_key=["emmamoore", "emmamoore", "annalee", "annalee", "bobkay"],
        season=["2016", "2016", "2016", "2016", "2015"], team_code=["UPEI", "UPEI", "UNB", "UPEI", "SASK"],
        race_id=["a", "b", "c", "d", "e"])))
    champs = {"champ"}
    assert merge.same_season_team(ev, "F", "emmamoore", "2016", "aus", champs)[:2] == ("UPEI", "resolved")
    assert merge.same_season_team(ev, "F", "emmamoore", "2016", "a", champs)[1] == "weak"   # own race excluded
    assert merge.same_season_team(ev, "F", "annalee", "2016", "aus", champs)[:2] == ("", "conflict")
    # never borrowed from another season
    assert merge.same_season_team(ev, "M", "bobkay", "2016", "cis", champs)[:2] == ("", "none")
    ev2 = merge.build_evidence(pd.DataFrame(dict(sex=["M"], name_key=["bobkay"], season=["2016"],
                                                 team_code=["SASK"], race_id=["champ"])))
    assert merge.same_season_team(ev2, "M", "bobkay", "2016", "cis", champs)[:2] == ("SASK", "resolved")


def test_single_same_season_race_checked_against_adjacent_seasons():
    # one other race that season is confirmed by the season before/after.
    ev = merge.build_evidence(pd.DataFrame(dict(
        sex=["F"] * 6,
        name_key=["kim", "kim", "lou", "lou", "max", "max"],
        season=["2016", "2017", "2016", "2015", "2016", "2014"],
        team_code=["UPEI", "UPEI", "UNB", "DALH", "MEM", "MEM"],
        race_id=["a", "b", "c", "d", "e", "f"])))
    champs = set()
    assert merge.same_season_team(ev, "F", "kim", "2016", "x", champs)[:2] == ("UPEI", "resolved_adjacent")
    assert merge.same_season_team(ev, "F", "lou", "2016", "x", champs)[:2] == ("", "conflict_adjacent")
    # two seasons away is not adjacent: stays weak (flagged for manual check)
    assert merge.same_season_team(ev, "F", "max", "2016", "x", champs)[1] == "weak"
    # adjacent seasons alone, with no same-season race, never assign a team
    assert merge.same_season_team(ev, "F", "kim", "2018", "x", champs)[:2] == ("", "none")
    assert merge.same_season_team(ev, "F", "lou", "2017", "x", champs)[:2] == ("", "none")


# ------------------------------------------------------------------ team rules
def test_vancouver_thunderbirds_is_the_club_not_ubc():
    for s in ("Vancouver Thunderbirds", "VANCOUVER TH", "Vancouver Thu", "Vancouver Thunderbi"):
        for mt in ("", "us_meet"):
            code, isu, _ = resolve_team(s, "2022-bc-cross-country-championships", mt)
            assert (code, isu) == ("", 0), s
    assert resolve_team("UBC Thunderbirds", "x", "")[:2] == ("UBC", 1)
    assert resolve_team("UBC Thunderbi", "x", "")[:2] == ("UBC", 1)


def test_mcgill_with_nickname_is_a_meet_alias():
    al = merge.load_meet_aliases(PROJECT / "data/ref/team_meet_aliases.csv")
    assert ("2019-invitation-vert-or-", "SEPH MCGILL UNIV", "MCGI") in al


def test_part_aliases_are_scoped_to_the_part_and_meet():
    rules = {"gapfill_cw": [dict(alias="REGINA", code="REGI", isu=1, regex=re.compile("roy-griak|minot"), row=2),
                            dict(alias="VANCOUVER THU", code="", isu=0, regex=re.compile("bc-cross-country"), row=3)]}
    res = _res([("gapfill_cw", "2011-roy-griak-invitational-M", "2011-roy-griak-invitational", "Regina", "REGI", 0,
                 "unsafe", "REGI", "1"),
                ("gapfill_cw", "2011-other-M", "2011-other", "Regina", "REGI", 0, "unsafe", "REGI", "1"),
                ("html", "2011-roy-griak-invitational-M", "2011-roy-griak-invitational", "Regina", "REGI", 0, "unsafe",
                 "", "0"),
                ("gapfill_cw", "2022-bc-cross-country-championships-M-senior", "2022-bc-cross-country-championships",
                 "Vancouver Thu", "UBC", 1, "prefix", "", "0")])
    st = merge.apply_part_aliases(res, rules)
    assert list(res["team_how"]) == ["proposed_alias", "unsafe", "unsafe", "proposed_alias"]
    assert (res.at[0, "team_code"], res.at[0, "isu"]) == ("REGI", 1)
    assert (res.at[3, "team_code"], res.at[3, "isu"]) == ("", 0)
    assert st["gapfill_cw_proposed_alias_isu1"] == 1 and st["gapfill_cw_proposed_alias_isu0"] == 1


def test_staged_alias_file_keeps_club_strings_unapplied():
    rules = merge.load_part_aliases(PROJECT)["gapfill_cw"]
    applied = {r["alias"] for r in rules}
    for club in ("UNIVERSITY OF VICTORIA TR", "UVIC TRACK C", "U OF C ATHLETICS", "U OF C ATHLETIC"):
        assert club not in applied                    # club teams stay non-U SPORTS


def test_u_of_c_athletics_club_is_never_calgary():
    al = merge.load_meet_aliases(PROJECT / "data/ref/team_meet_aliases.csv")
    assert ("20", "U OF C ATHLE", "") in al                  # blank code = not U SPORTS, beats the teams.py rule
    res = pd.DataFrame(dict(race_id=["2016-stewart-cup-F", "2016-stewart-cup-F", "2019-victoria-vikes-invite-F"],
                            team_raw=["U OF C Athle", "Dinos", "U OF C ATHLETICS CLUB"],
                            meet_id=["2016-stewart-cup", "2016-stewart-cup", "2019-victoria-vikes-invite"],
                            meet_type=["other", "other", "invitational"], team_code="", is_usports=""))
    meets = pd.DataFrame(dict(meet_id=["2016-stewart-cup", "2019-victoria-vikes-invite"],
                              location=["Calgary, AB", "Victoria, BC"], conference=["", ""]))
    out = merge.recompute_teams(res, meets, al)
    assert list(zip(out["team_code"], out["isu"])) == [("", 0), ("CALG", 1), ("", 0)]
    for s in ("U of C Athletics", "U of C Athletic", "UofC Athleitc Club"):
        assert resolve_team(s, "2015-u-of-saskatchewan-open", "")[:2] == ("", 0)
