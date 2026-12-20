"""The columns of every dataset/ file, in order. dataset/README.md describes them; tests/test_schema.py checks both."""

RESULTS = ["season", "race_id", "place", "name_raw", "first", "last", "team_raw", "team_code", "time_s", "status",
           "bib", "year_of_eligibility", "is_usports", "athlete_id", "league", "source_part", "team_how"]
RACES = ["race_id", "meet_id", "season", "date", "sex", "distance_km", "race_type", "source_url", "source_format",
         "n_rows", "n_finishers", "parse_status", "parse_notes", "rated", "rated_reason", "chosen_source",
         "alt_sources", "n_usports", "team_inferred"]
MEETS = ["meet_id", "season", "date", "meet_name", "location", "meet_type", "conference", "trackie_url",
         "result_urls", "cross_ref", "notes"]
ATHLETES = ["athlete_id", "sex", "display_name", "first", "last", "name_variants", "teams", "seasons", "n_races",
            "unverified", "profile_id"]
TEAMS = ["team_code", "team", "conference"]

FILES = {"results": RESULTS, "races": RACES, "meets": MEETS, "athletes": ATHLETES, "teams": TEAMS}

STATUS = {"FIN", "DNF", "DNS", "DQ", "HC"}
SEX = {"M", "F"}
MEET_TYPES = {"invitational", "conference", "nationals", "us_meet", "other"}
