"""Column order of the pipeline's own tables (parser parts and merge). The published files are in schema.py."""

RESULT_COLUMNS = ["race_id", "place", "name_raw", "first", "last", "team_raw", "team_code",
                  "time_s", "status", "bib", "year_of_eligibility", "is_usports"]
RACE_COLUMNS = ["race_id", "meet_id", "season", "date", "sex", "distance_km", "race_type",
                "source_url", "source_format", "n_rows", "n_finishers", "parse_status",
                "parse_notes"]
MEET_COLUMNS = ["meet_id", "season", "date", "meet_name", "location", "meet_type", "conference",
                "trackie_url", "result_urls", "cross_ref", "notes"]
