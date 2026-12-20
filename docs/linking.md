# Linking runners across races and seasons

Every result row gets an `athlete_id`, so one runner's races join up across meets, seasons and spellings.
Code: `xc_data/match_athletes.py`, run inside the merge.

## 1. Exact links

Each row gets a name key: accents folded, punctuation and team words removed, garbled accents in older files
repaired. Rows with the same key and sex are one runner, unless their history says two people: two rows in one
race, or two teams in one season (then the runner is split; a transfer is still one runner across seasons).

## 2. Spelling variants

Candidate pairs come from these rules, strongest first: `typo` (one letter off), `swapped` (first and last
swapped), `nickname` (Matt and Matthew), `surname_part` (one part of a double surname), `variant` (surname
spelling on the same team), `truncated` (surname cut off by the source), and two weak rules, `typo2` (two letters
off) and `initial` (first name as an initial).

A pair is linked automatically only if the two never raced each other, shared a team in one season, and never ran
for different teams in the same season. A link may not join, through other links, two people who raced each other.
The weak rules are never linked automatically. Pairs that can't be settled stay as two IDs.

## 3. Rows with no team

A row with no team (blank, Unattached, or a bib where the team should be) links to the only U SPORTS runner with
exactly that name, if that runner raced in the same or a neighbouring season, or the row comes after their
university years. A missing team is never used as evidence for anything else.

## 4. Overrides

Some cases need a decision a rule can't make, such as two real people with the same name on the same team. Those
are in `data/ref/athlete_link_overrides*.csv` (one row per decision, with the reason) and
`athlete_link_unresolved.csv` (kept apart on purpose).

## 5. `profile_id`

Club-only records (IDs like `F:x:smith-jane`, for runners never seen on a U SPORTS team) are grouped with a U SPORTS runner when the link is confident: an exact name
match, only one same-sex U SPORTS runner with that name, and club seasons close to their university seasons.
`profile_id` is for display, so a runner's club races show on their page. It never changes `athlete_id`.

## 6. Stability between releases

A new release can re-link runners, which changes their race histories. Each build counts result rows whose
`athlete_id` changed since the last release, and [`dataset/CHANGES.md`](../dataset/CHANGES.md) records it.

## 7. Limits

- IDs come from names and race histories, not team rosters.
- A runner whose team is never printed and whose name is common stays unlinked rather than risk a false link.
