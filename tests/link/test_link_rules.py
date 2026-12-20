"""Linking rules: typos, truncated surnames, initials, review decisions, overrides, display names."""
import match_athletes as ma  # noqa: E402
import pandas as pd
import pytest


def _match_frame(rows):
    """rows: (race_id, season, date, sex, place, name, team_code, bib[, team_raw])."""
    out = []
    for r in rows:
        race, season, date, sex, place, name, team, bib = r[:8]
        out.append(dict(race_id=race, season=season, date=date, sex=sex, place=str(place), name_raw=name, first="",
                        last="", team_code=team, team_raw=r[8] if len(r) > 8 else team,
                        is_usports=1 if team else 0, bib=bib))
    return pd.DataFrame(out)


def test_two_letter_typo_goes_to_review_not_merged():
    df = _match_frame([
        ("r1", 2014, "2014-09-10", "F", 3, "Francesca Bernatchez", "LAVA", ""),
        ("r2", 2014, "2014-10-01", "F", 5, "Fransceca Bernatchez", "LAVA", ""),
    ])
    m = ma.match(df)
    ids = m["athlete_id"].tolist()
    assert ids[0] != ids[1]
    rv = m["review"]
    row = rv[rv["kind"] == "fuzzy_typo2"]
    assert len(row) == 1 and row.iloc[0]["needs_check"] == 1 and "|" in row.iloc[0]["pair"]


def test_truncated_surname_auto_merges_only_with_same_team_same_season_and_8_letters():
    df = _match_frame([
        ("r1", 2012, "2012-09-10", "F", 3, "Laura Goodfell", "QUEE", ""),
        ("r2", 2012, "2012-10-01", "F", 5, "Laura Goodfellow", "QUEE", ""),
        ("r3", 2015, "2015-09-10", "M", 3, "Chris Kimmer", "GUEL", ""),        # cut under 8 letters: review
        ("r4", 2015, "2015-10-01", "M", 5, "Chris Kimmerer", "GUEL", ""),
    ])
    m = ma.match(df)
    ids = m["athlete_id"].tolist()
    assert ids[0] == ids[1]
    assert ids[2] != ids[3]
    assert (m["review"]["kind"] == "fuzzy_truncated").sum() == 1


def test_initial_goes_to_review_and_unrelated_pairs_are_skipped():
    df = _match_frame([
        ("r1", 2011, "2011-09-10", "M", 3, "J Macadam", "STMA", ""),
        ("r2", 2012, "2012-10-01", "M", 5, "John Macadam", "STMA", ""),
        ("r3", 2011, "2011-09-10", "M", 7, "Peter Wilsonn", "DALH", ""),
        ("r4", 2018, "2018-10-01", "M", 9, "Peter Wilsxxn", "YORK", ""),     # far apart, other team: not a pair
    ])
    m = ma.match(df)
    kinds = set(m["review"]["kind"])
    assert "fuzzy_initial" in kinds and "fuzzy_typo2" not in kinds
    assert m["stats"]["new_kind_skipped"].get("typo2", 0) == 1


def test_never_merge_two_records_from_the_same_race():
    df = _match_frame([
        ("r1", 2015, "2015-09-10", "M", 3, "Chris Kimmer", "GUEL", ""),
        ("r1", 2015, "2015-09-10", "M", 9, "Chris Kimmerer", "GUEL", ""),
        ("r2", 2015, "2015-10-01", "M", 4, "Sean Ibbott", "TREN", ""),
        ("r2", 2015, "2015-10-01", "M", 8, "Sean Ibbot", "TREN", ""),
    ])
    pair = frozenset(ma.match(df)["athlete_id"].iloc[:2])
    m = ma.match(df, decisions={"same": {pair}})             # even a 'same' decision can't join them
    ids = m["athlete_id"].tolist()
    assert ids[0] != ids[1] and ids[2] != ids[3]
    assert any(d["action"] == "refused_same_race" for d in m["stats"]["decision_log"])


def test_same_and_different_decisions_change_the_links():
    df = _match_frame([
        ("r1", 2014, "2014-09-10", "F", 3, "Francesca Bernatchez", "LAVA", ""),
        ("r2", 2014, "2014-10-01", "F", 5, "Fransceca Bernatchez", "LAVA", ""),
        ("r3", 2016, "2016-09-10", "M", 3, "Sean Ibbott", "TREN", ""),
        ("r4", 2017, "2017-09-24", "M", 5, "Sean Ibbot", "TREN", ""),
    ])
    m0 = ma.match(df)
    a = m0["athlete_id"].tolist()
    assert a[0] != a[1] and a[2] == a[3]
    auto = m0["review"][m0["review"]["kind"] == "auto_merged_typo"].iloc[0]["pair"]
    m = ma.match(df, decisions={"same": {frozenset(a[:2])},
                                "different": {frozenset(x.strip() for x in auto.split("|"))}})
    b = m["athlete_id"].tolist()
    assert b[0] == b[1] and b[2] != b[3]


# ------------------------------------------------------------------ athlete link overrides
def test_link_overrides_split_one_name_into_two_people():
    df = _match_frame([
        ("r1", 2013, "2013-10-01", "M", 5, "Matt Johnson", "REGI", ""),
        ("r2", 2014, "2014-10-01", "M", 8, "Matt Johnson", "REGI", ""),
        ("r3", 2015, "2015-10-01", "M", 108, "Matt Johnson", "REGI", ""),
        ("r4", 2015, "2015-10-02", "M", 1, "Matt Johnson", "", "", "Running Room"),
    ])
    assert ma.match(df)["athlete_id"].nunique() == 1
    ov = pd.DataFrame([dict(sex="M", name_keys="mattjohnson", season_from="2010", season_to="2014",
                            team_code="REGI", team_raw_regex="", athlete_id="M:old"),
                       dict(sex="M", name_keys="mattjohnson", season_from="2015", season_to="2016",
                            team_code="", team_raw_regex="Running Room", athlete_id="M:old"),
                       dict(sex="M", name_keys="mattjohnson", season_from="2015", season_to="2019",
                            team_code="REGI", team_raw_regex="", athlete_id="M:young")])
    assert ma.match(df, link_overrides=ov)["athlete_id"].tolist() == ["M:old", "M:old", "M:young", "M:old"]
    bad = ov.iloc[:1].assign(season_from="2019", season_to="2019")
    with pytest.raises(ValueError, match="matches no row"):
        ma.match(df, link_overrides=bad)


# ----------------------------------------------------------- display names
@pytest.mark.parametrize("raw,first,last,want", [
    ("Rebecca Johnson R", "", "", "Rebecca Johnson"),
    ("Johnson, Rebecca", "", "", "Rebecca Johnson"),
    ("AVERY, Benet", "", "", "Benet Avery"),
    ("SWARTZ-IRELAND, T", "", "", "T Swartz-Ireland"),
    ("Kelly Hennessy Z U.", "", "", "Kelly Hennessy"),
    ("Samuel Bolduc 1995 LA", "", "", "Samuel Bolduc"),
    ("Lapointe Alice XX", "Alice", "Lapointe XX", "Alice Lapointe"),
    ("O'NEIL, MARY-KATE", "", "", "Mary-Kate O'Neil"),
    ("Carlos Cruz III", "", "", "Carlos Cruz III"),
    ("Marie-Ève Deschênes", "", "", "Marie-Ève Deschênes"),
    ("Lisanne W Guerin", "", "", "Lisanne W Guerin"),
])
def test_clean_display_name(raw, first, last, want):
    assert ma.clean_display_name(raw, first, last) == want


def test_display_name_prefers_common_mixed_case():
    assert ma.display_name(["JOHNSON, REBECCA", "Rebecca Johnson R", "Rebecca Johnson"]) == "Rebecca Johnson"
