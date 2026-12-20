"""Official RSEQ championship PDFs (sportetudiant-stats.com: 191026-f/m.pdf, 161029-f/m.pdf, cached in data/raw/gapfill/)."""
from __future__ import annotations

import re

import pdfplumber

from xc_data.parse.formats.runsignup import RAW, mk, need, secs
from xc_data.teams import map_team


def rseq(sex):
    f = RAW / f'rseq_191026-{sex.lower()}.pdf'
    need(f)
    with pdfplumber.open(f) as pdf:
        text = '\n'.join(pg.extract_text() or '' for pg in pdf.pages)
    slug = '2019-rseq-cross-country-champs'; rows = []
    for ln in text.splitlines():
        m = re.match(r'^(\d+) (\d+) (.+?), (.+?) (\S.*?) (\d\d:\d\d:\d\d)$', ln.strip())
        if not m: continue
        pl, bib, last, first, team, t = m.groups()
        ts = secs(t)
        # source lists two women at 1:26:11 / 1:29:06 (almost certainly lap errors); blank the time, keep the place
        rows.append(mk(f'{slug}-{sex}', slug, int(pl), first.strip(), last.strip(), team.strip(), ts if ts <= 4000 else None, bib))
    return rows, slug

def rseq2016(sex):
    """2016 combined provincial (civil/collegial/universitaire) meet, university race. Source PDFs
    sportetudiant-stats.com/universitaire/cross-country/2016/161029-{f,m}.pdf. 'HC' (hors concours, Ottawa guests)
    rows have no official place; they are kept and places renumbered 1..n in finish order."""
    f = RAW / f'rseq2016_161029-{sex.lower()}.pdf'
    need(f)
    with pdfplumber.open(f) as pdf:
        text = '\n'.join(pg.extract_text() or '' for pg in pdf.pages)
    assert '2016' in text.splitlines()[1]
    slug = '2016-championnats-provinciaux-civils-collegial'; rows = []
    for ln in text.splitlines():
        m = re.match(r'^(?:HC|\d+)((?: \d+)+) (.+?), (.+?) (Uni\. .+?|UQAM|UQAC) (\d+:\d\d)$', ln.strip())
        if not m: continue
        nums, last, first, team, t = m.groups()
        bib = nums.split()[-1]
        rows.append((first.strip(), last.strip(), team.strip(), secs(t), bib))
    out = []
    for i, (first, last, team, t, bib) in enumerate(rows, 1):
        code_in = team[5:] if team.startswith('Uni. ') else team
        if code_in.startswith('Trois-Ri'): code_in = 'UQTR'  # teams.py has no 'Trois-Rivieres' alias
        r = mk(f'{slug}-{sex}', slug, i, first, last, team, t, bib)
        c2, u2 = map_team(code_in, slug)
        if u2: r['team_code'], r['is_usports'] = c2, u2
        out.append(r)
    return out, slug
