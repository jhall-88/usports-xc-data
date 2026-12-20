"""Parse stage: parsers read data/raw + data/ref only, part boundaries, name/team splits, provenance notes."""
import re

import pandas as pd
import pytest
from xc_data.parse.formats import pdf_lines as FA  # noqa: E402

import merge  # noqa: E402
from conftest import PROJECT

PARSER_SOURCES = sorted(p.relative_to(PROJECT).as_posix() for p in (PROJECT / "xc_data/parse").rglob("*.py"))

# ------------------------------------------------------------------ 2017 Nationals team PDFs
PDF_TEXT = """================ 8K WOMENS TEAM RESULTS ==================
4. 124 University of Victoria ( 29:51.23 2:29:16.16 1:25.78)
==================================================
1 13 Alison Hooper 29:02.18
6 ( 52) Andie Wood 30:48.30
"""


def test_no_parser_reads_a_merged_output_or_the_network():
    """A parser's inputs are data/raw, data/ref and the parts parsed before it; never a merged table (the gap-fill
    parser used to read data/interim/merged*/results.csv and races_2010_2023.csv, its own output's descendants)."""
    for rel in PARSER_SOURCES:
        src = (PROJECT / rel).read_text(encoding="utf-8")
        assert not re.search(r"""["'/]data/interim/merged[^"']*\.csv|races_2010_20\d\d\.csv["']|["']data/meets/races\.csv""", src), rel
        assert not re.search(r"^\s*(import|from)\s+(requests|urllib|httpx)", src, re.M), rel


def test_gapfill_ids_and_name_index_come_from_earlier_parts():
    src = (PROJECT / "xc_data/parse/parts/gapfill_cw.py").read_text(encoding="utf-8")
    assert "write=False" in src and 'BASE_PARTS = ["html", "pdfA", "pdfB", "gapfill", "ocr", "backfill"]' in src
    races = pd.read_csv(PROJECT / "data/staging/gapfill_cw/races.csv", dtype=str, keep_default_na=False)
    gf = sorted(r for r in races["race_id"] if re.search(r"-gf\d*$", r))
    assert gf == ["2017-u-of-s-sled-dog-open-cross-country-F-gf", "2017-u-of-s-sled-dog-open-cross-country-M-gf"]


def test_html_driver_leaves_2010_2013_to_the_backfill_driver():
    html = pd.read_csv(PROJECT / "data/meets/races_parts/html.csv", dtype=str)
    back = pd.read_csv(PROJECT / "data/meets/races_parts/backfill.csv", dtype=str)
    assert html["season"].astype(int).min() >= 2014 and len(html) == 122
    assert back["season"].astype(int).max() <= 2013
    assert not set(html["race_id"]) & set(back["race_id"])


def test_team_words_never_join_a_first_name():
    for w in ("Club", "Univ.", "Université", "University", "U."):
        assert FA.is_team_word(w)
    for w in ("Ann", "Lynn", "Bang", "Marie-Eve"):
        assert not FA.is_team_word(w)


def test_2019_rseq_note_cites_the_hand_saved_page():
    g = pd.read_csv(PROJECT / "data/meets/races_parts/gapfill.csv", dtype=str, keep_default_na=False).set_index("race_id")
    note = g.at["2019-rseq-cross-country-champs-M", "parse_notes"]
    assert "saved by hand" in note and "times 1 s apart in 9 of 10" in note and "JSON" not in note
    for sex, n in (("F", 156), ("M", 143)):     # both Nationals races from the hand-saved pages
        nat = g.at[f"2019-u-sports-cross-country-championships-{sex}", "parse_notes"]
        assert "saved from a browser" in nat and "Jacob" not in nat and f"all {n} rows" in nat and "JSON deleted" in nat
    assert not list((PROJECT / "data/raw/gapfill").glob("rs_1799*.json"))
    assert not (PROJECT / "data/raw/gapfill/ss_102484.json").exists()
    assert not (PROJECT / "data/raw/gapfill/ss_page.html").exists()


def test_no_shipped_code_makes_a_web_request():
    """No fetcher or crawler is in the repo: the parsers read local files only."""
    rx = re.compile(r"^\s*(import|from)\s+(requests|httpx|urllib\.request|urllib3|http\.client|aiohttp)\b", re.M)
    roots = [PROJECT / "xc_data"]
    files = [p for r in roots for p in ([r] if r.is_file() else r.rglob("*.py"))]
    assert files and not [p for p in files if rx.search(p.read_text(encoding="utf-8"))]


def test_team_pdf_text_is_parsed():
    got = merge.parse_team_text(PDF_TEXT)
    assert got == [dict(team="University of Victoria", name="Alison Hooper", time_s=pytest.approx(1742.18)),
                   dict(team="University of Victoria", name="Andie Wood", time_s=pytest.approx(1848.30))]
