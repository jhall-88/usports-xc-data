"""2019 U SPORTS Nationals from RunSignup: the results pages saved by hand from a browser, one per race, every row on
one page (women result set 179993 and men 179994; `results_page`), plus the row helpers shared with
formats/rseq_pdf.py. Local files only: a missing file is an error."""
from __future__ import annotations

import html
import re

from xc_data.parse.paths import ROOT
from xc_data.teams import map_team

RAW = ROOT / 'data/raw/gapfill'



def need(f):
    if not f.exists():
        raise SystemExit(f'missing raw file {f}: this parser reads the cache only and never downloads')
    return f

def secs(t):
    s = 0.0
    for x in t.split(':'): s = s*60 + float(x)
    return s

def split_name(n):
    n = ' '.join(n.split()); p = n.split(' ')
    return (p[0], ' '.join(p[1:])) if len(p) > 1 else ('', n)

def mk(rid, slug, place, first, last, team, t, bib, status='FIN'):
    code, us = map_team(team, slug)
    if not us:  # full names with mascots ("Laval Rouge-et-Or"): try shorter prefixes; team_raw keeps the original
        w = team.replace('/', ' ').split()
        for n in range(len(w)-1, 0, -1):
            c2, u2 = map_team(' '.join(w[:n]), slug)
            if u2: code, us = c2, u2; break
    return dict(race_id=rid, place=place, name_raw=f'{first} {last}'.strip(), first=first, last=last, team_raw=team,
                team_code=code, time_s=('' if t is None else round(t, 2)), status=status, bib=bib, year_of_eligibility='', is_usports=us)

def results_page(path, sex):
    """A RunSignup results page saved from a browser (one result set, every row on one page): place, bib, first and
    last name, team, chip time. Rows with no place (no finish) sort last and get the next places, status DNF. The name is
    split at the first space (first word / the rest)."""
    s = need(path).read_text(encoding='utf-8')
    body = s[s.index('<tbody>'):s.index('</tbody>')]
    rows = []
    for tr in re.findall(r'<tr data-result-url=.*?</tr>', body, re.S):
        place = re.search(r'<td class="place">(\d*)</td>', tr).group(1)
        bib = re.search(r'<td class="bib">(.*?)</td>', tr).group(1).strip()
        fn = html.unescape(re.search(r'firstName">(.*?)</div>', tr, re.S).group(1)).strip()
        ln = html.unescape(re.search(r'lastName">(.*?)</div>', tr, re.S).group(1)).strip()
        cells = re.findall(r'<td[^>]*>(.*?)</td>', tr.split('</div></td>')[-1], re.S)
        team, chip = html.unescape(cells[0]).strip(), cells[-1].strip()      # first cell after the name; last = chip time
        first, last = split_name(f'{fn} {ln}')
        rows.append((int(place) if place else 10**6, first, last, team, secs(chip) if chip else None, bib))
    slug = '2019-u-sports-cross-country-championships'
    rows.sort(key=lambda x: x[0])
    return [mk(f'{slug}-{sex}', slug, i, f, l, tm, t, b, 'FIN' if t else 'DNF') for i, (pl, f, l, tm, t, b) in enumerate(rows, 1)], slug
