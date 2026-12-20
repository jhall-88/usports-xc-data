"""Part `gapfill`: 2019 U SPORTS Nationals (RunSignup 82972), 2019 RSEQ champs and the 2016 RSEQ university races.
Reads only local files in data/raw/ (no network: a missing file is an error, not a download).
Nationals: both races from the RunSignup results pages saved by hand from a browser, every row on one
page: women (result set 179993) data/raw/gapfill_cw/manual/as_saved_30nov/Usport XC Championships Results.html,
156 rows; men (179994) data/raw/gapfill_cw/manual/as_saved_30nov_b/Usport XC Championships Results.html, 143 rows.
An earlier men's save (data/raw/gapfill_cw/manual/, places 1-100) is kept as a cross-check.
RSEQ: official PDFs from sportetudiant-stats.com (191026-f/m.pdf, 161029-f/m.pdf). The men's 2019 top 10 was
cross-checked against the SportStats leaderboard page saved by hand (same manual folder); see
data/meets/parse_log_gapfill.md.
Run from repo root: .venv/bin/python -I xc_data/parse/run.py --part gapfill
"""
import csv

from xc_data.parse.paths import ROOT
from xc_data.parse.formats.runsignup import results_page
from xc_data.parse.formats.rseq_pdf import rseq, rseq2016

PART = "gapfill"
OUT = ROOT / 'data/interim/results_parts/gapfill/2019'
WOMEN_PAGE = ROOT / 'data/raw/gapfill_cw/manual/as_saved_30nov/Usport XC Championships Results.html'
MEN_PAGE = ROOT / 'data/raw/gapfill_cw/manual/as_saved_30nov_b/Usport XC Championships Results.html'
COLS = ['race_id','place','name_raw','first','last','team_raw','team_code','time_s','status','bib','year_of_eligibility','is_usports']


def validate(rows, label):
    pl = [r['place'] for r in rows]; assert pl == list(range(1, len(rows)+1)), label+' places'
    ts = [r['time_s'] for r in rows if r['time_s'] != '']
    assert all(a <= b for a, b in zip(ts, ts[1:])), label+' time order'
    assert all(600 <= t <= 4000 for t in ts), label+' time range: %s' % [t for t in ts if not 600 <= t <= 4000]
    names = [(r['name_raw'], r['team_raw']) for r in rows]
    assert len(set(names)) == len(names), label+' dup'
    assert all(r['first'] or r['last'] for r in rows), label+' missing name'


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    info = []
    rows, slug = results_page(WOMEN_PAGE, 'F'); info.append((rows, slug, 'F', 'nationals'))
    rows, slug = results_page(MEN_PAGE, 'M'); info.append((rows, slug, 'M', 'nationals'))
    for sex in 'FM':
        rows, slug = rseq(sex); info.append((rows, slug, sex, 'rseq'))
    for sex in 'FM':
        rows, slug = rseq2016(sex); info.append((rows, slug, sex, 'rseq2016'))
    for rows, slug, sex, k in info:
        rid = rows[0]['race_id']
        try: validate(rows, rid)
        except AssertionError as e: print('VALIDATION', e)
        od = OUT.parent / rid[:4]; od.mkdir(exist_ok=True)
        with open(od / f'{rid}.csv', 'w', newline='', encoding='utf8') as f:
            w = csv.DictWriter(f, COLS); w.writeheader(); w.writerows(rows)
        print(rid, len(rows), rows[0]['name_raw'], rows[0]['time_s'], sum(r['is_usports'] for r in rows))
