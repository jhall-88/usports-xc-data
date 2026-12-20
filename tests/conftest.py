import sys
from pathlib import Path

import pandas as pd

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "xc_data"))     # the merge modules import each other by bare name


# merge-step fixtures (rows of a parsed race copy as the merge sees them)
def results_rows(copy, part, runners, sex="F", season="2016", date="2016-10-01", meet_type="invitational"):
    """runners: list of (name, team_raw, time_s)."""
    rows = []
    for i, (name, team, t) in enumerate(runners, 1):
        rows.append(dict(race_id=copy.split(":")[1], place=str(i), name_raw=name, first="", last="",
                         team_raw=team, team_code="", time_s="" if t is None else str(t), status="FIN", bib="",
                         year_of_eligibility="", is_usports="0", part=part, copy=copy, file_season=season,
                         row_in_file=i - 1, season=season, date=date, sex=sex, meet_id="m", meet_type=meet_type))
    df = pd.DataFrame(rows)
    df["name_key"] = [_ma().name_key(n) for n in df["name_raw"]]
    return df


def race_row(copy, part, status="ok", sex="F", date="2016-10-01", season="2016"):
    return dict(copy=copy, part=part, race_id=copy.split(":")[1], parse_status=status, sex=sex, date=date,
                season=season, meet_id="m", meet_type="invitational", has_results=True)


def _ma():
    import match_athletes
    return match_athletes
