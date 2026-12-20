"""Linking across the cancelled 2020 season (2019 and 2021 are adjacent)."""
import match_athletes as ma  # noqa: E402
import pandas as pd


def _frame(rows):
    out = []
    for race, season, sex, place, name, team in rows:
        out.append(dict(race_id=race, season=season, date=f"{season}-10-01", sex=sex, place=str(place), name_raw=name,
                        first="", last="", team_code=team, team_raw=team, is_usports=1 if team else 0, bib=""))
    return pd.DataFrame(out)


def test_fuzzy_link_across_covid_counts_as_adjacent():
    df = _frame([("2019-a-F", 2019, "F", 3, "Katherine Smithers", "QUEE"),
                 ("2021-a-F", 2021, "F", 4, "Katharine Smithers", "QUEE")])
    m = ma.match(df)
    assert m["athlete_id"].nunique() == 1                                    # typo + shared team, adjacent seasons
    assert m["review"]["kind"].str.startswith("auto_merged_").any()


def test_blank_team_row_joins_across_covid():
    df = _frame([("2019-a-M", 2019, "M", 1, "Lee Strider", "GUEL"), ("2021-a-M", 2021, "M", 2, "Lee Strider", "")])
    df.loc[1, "is_usports"] = 1
    assert ma.match(df)["athlete_id"].nunique() == 1


def test_over_5_seasons_shape_is_consecutive_across_covid():
    rows = [(f"{s}-a-M", s, "M", 1, "Pat Long", "WEST") for s in (2016, 2017, 2018, 2019, 2021, 2022)]
    rv = ma.match(_frame(rows))["review"]
    o5 = rv[rv["kind"] == "over_5_seasons"]
    assert len(o5) == 1 and "consecutive seasons, one school" in o5["evidence"].iat[0]
