"""Name tidy shared by every part: take the junk that some result files print in the
name fields out of `name_raw`, `first` and `last`. It runs in the merge (`merge.clean_results`, so after the result
overrides, which match the name as printed) for every part and every season alike; the part files on disk keep the
names as parsed.

What it removes, and only when at least one real name word is left in the field:
  - bibs: '# 288' anywhere ('S # 288 Bolan-Campbell'); a number in front of the name ('64 Maisey Bainbridge');
  - eligibility / category codes: 'R', '(R)', '(r)', 'R2', 'E2', 'e2', 'W95', class tags ('FR', 'SR', ...) at the end
    of a field; a code token ('R2', 'E3', '(r)') anywhere in `name_raw`; in `last` also a lone capital letter at the
    end ('Blanchette R', 'Tremblay S': the matcher and the display already ignore it);
  - numbers at the end of a field: birth years ('Beaudoin 1997', 'Lapointe1994'), years of eligibility and bibs
    ('Wichers 1', 'Clayto 00', 'Alain 19');
  - mis-decoded UTF-8 ('Oâ€™Neill' -> 'O’Neill', 'Ã‰' -> 'É') when re-decoding gives clean text;
  - a name printed as one word ('CALDEWOLFE' with first 'Cal', last 'Dewolfe' -> 'CAL DEWOLFE').

It never guesses a letter: a '?' or '�' standing for a lost accent is left alone here (those rows are fixed in
data/ref/result_overrides.csv from the runner's other races). Digits inside a word ('Campbel1', 'Wi11') are left too.
The matcher (`match_athletes.split_name`) already ignored all of these tokens, so the tidy is display-only for the
ids except where a field held nothing but a code.
"""
from __future__ import annotations

import re

_CLASS = r"(?:FR|SO|JR|SR|GR|RS|R-FR|R-SO|R-JR|R-SR|5Y|RFR|RSO|RJR|RSR)"
# a whole token that is never part of a name
_CODE_TOKEN = re.compile(r"^(?:\(?\s*[rR]\s*\)|\([rR]|[A-Za-z]\d{1,2}|\d+|#\d+|-+|\(?" + _CLASS + r"\)?)$")
# a whole field that is only a code: the parser put the name in the other field ('Michelle Begin-Majo SR' + '11',
# 'Henrique Neves' + 'FR', 'Jack Lehto -' + 'R')
_CODE_FIELD = re.compile(r"^(?:\(?\s*[rR]\s*\)?|[A-Za-z]\d{1,2}|\d+|#?\s*\d+|\(?" + _CLASS + r"\)?)$", re.IGNORECASE)
_CODE_ANYWHERE = re.compile(r"^(?:\(\s*[rR]\s*\)|[RrEe]\d)$")           # safe to drop mid-name in name_raw
_BIB = re.compile(r"#\s*\d+")
_GLUED_YEAR = re.compile(r"(?<=[^\W\d_]{2})(?:19|20)\d\d$")
_MOJIBAKE = re.compile(r"Ã|Â|â€|Å")
# DOS code page 437 bytes read as cp1252 ('M‚lanie', 'Ana‹s', 'C“t‚', 'Louis-\x90tienne', 'ORDO¤O'): only next to a
# letter, so a real quote mark or an ellipsis ('Le Rudul…', a truncation) is left alone
_DOS = {"‚": "é", "‹": "ï", "“": "ô", "Š": "è", "ˆ": "ê", "ƒ": "â", "„": "ä", "‡": "ç", "‰": "ë", "Œ": "î",
        "\x90": "É", "¤": "ñ", "¥": "Ñ", "”": "ö", "—": "ù", "–": "û", "¡": "í", "¢": "ó", "£": "ú", "\x81": "ü"}
_DOS_RE = re.compile("(?<=[^\\W\\d_])[" + re.escape("".join(_DOS)) + "]|[" + re.escape("".join(_DOS)) + "](?=[^\\W\\d_])")


def fix_dos(s: str) -> str:
    if not _DOS_RE.search(s):
        return s
    # a dash between two name parts ('Lavoie – Gilbert') is a hyphen, not a DOS 'û'
    s = re.sub(r"(?<=\w)\s+[–—]\s+(?=\w)", "-", s)
    def rep(m):
        c = _DOS[m.group(0)]
        nb = s[max(m.start() - 1, 0): m.end() + 1].replace(m.group(0), "")
        return c.upper() if nb and nb.isupper() else c
    return _DOS_RE.sub(rep, s)


def fix_mojibake(s: str) -> str:
    """UTF-8 read as cp1252/latin-1 (once or twice): re-decode while it gets cleaner. Unchanged if it cannot.
    A title-cased copy ('Tãªtu' for 'TÃªtu') is put back in capitals first. Then DOS bytes (`fix_dos`), soft
    hyphens and the Unicode hyphen."""
    s = s.replace("\xad", "").replace("\u2010", "-")
    if re.search(r"ã[\u00a0-\u00bf]", s):
        s = re.sub(r"ã(?=[\u00a0-\u00bf])", "Ã", s)
    utf8 = bool(_MOJIBAKE.search(s))
    for _ in range(2):
        if not _MOJIBAKE.search(s):
            break
        for enc in ("cp1252", "latin-1"):
            try:
                t = s.encode(enc).decode("utf-8")
                break
            except (UnicodeEncodeError, UnicodeDecodeError):
                t = None
        if t is None or t == s:
            break
        s = t
    return s if utf8 else fix_dos(s)


_PAREN_R = re.compile(r"\(\s*([rR])\s*\)")
_YEAR_NOTE = re.compile(r"\s*\(\s*\d+\s*(?:st|nd|rd|th)\s+year\s*\)", re.IGNORECASE)   # 'HILL (3RD YEAR), Eric'


def _pre(s: str) -> str:
    s = fix_mojibake(str(s or "")).replace("\\'", "'").replace("\\’", "’")     # "O\\'Higgins"
    s = _YEAR_NOTE.sub("", _PAREN_R.sub(r"(\1)", s))
    return re.sub(r"\s+", " ", _BIB.sub(" ", s)).strip()


def _strip_tail(toks: list[str], lone_letter: bool) -> list[str]:
    while len(toks) > 1:
        t = toks[-1]
        if _CODE_TOKEN.match(t) or (lone_letter and re.fullmatch(r"[A-Z]", t) and len(toks[-2]) > 1
                                    and not toks[-2].endswith(".")):
            toks = toks[:-1]
            continue
        g = _GLUED_YEAR.sub("", t)
        if g != t:
            toks = toks[:-1] + [g]
            continue
        break
    return toks


def _strip_head(toks: list[str]) -> list[str]:
    while len(toks) > 1:
        if re.fullmatch(r"#?\d+", toks[0]):
            toks = toks[1:]
        elif len(toks) > 2 and re.fullmatch(r"[A-Z*]", toks[0]) and re.fullmatch(r"\d+", toks[1]):
            toks = toks[2:]
        else:
            break
    return toks


def tidy_part(s: str, last: bool = False) -> str:
    """One of `first` / `last`."""
    s = _pre(s)
    toks = _strip_head(s.split(" ")) if s else []
    toks = _strip_tail(toks, lone_letter=last)
    if len(toks) == 1:
        g = _GLUED_YEAR.sub("", toks[0])
        toks = [g] if g else toks
    return " ".join(toks)


def tidy_raw(s: str, first: str = "", last: str = "") -> str:
    """`name_raw` as printed, without bibs, codes and trailing numbers ('Last, First' handled side by side)."""
    s = _pre(s)
    if not s:
        return s
    if s.count(",") == 1:
        a, b = (x.strip() for x in s.split(","))
        ta = [t for t in a.split(" ") if t and not _CODE_ANYWHERE.match(t)] or a.split(" ")
        tb = [t for t in b.split(" ") if t and not _CODE_ANYWHERE.match(t)] or b.split(" ")
        a = " ".join(_strip_tail(_strip_head(ta), lone_letter=True))
        fl = str(first or "").split(" ")
        lone_b = len(tb) > 1 and re.fullmatch(r"[A-Z]", tb[-1]) is not None and fl[-1:] != tb[-1:]
        b = " ".join(_strip_tail(tb[:-1] if lone_b else tb, lone_letter=False))
        return f"{a}, {b}" if a and b else (a or b)
    toks = [t for t in s.split(" ") if not _CODE_ANYWHERE.match(t)] or s.split(" ")
    toks = _strip_tail(_strip_head(toks), lone_letter=len(toks) > 2)
    out = " ".join(toks)
    f, l = str(first or "").strip(), str(last or "").strip()
    if " " not in out and f and l and re.sub(r"[\s\-']", "", out).casefold() == re.sub(r"[\s\-']", "", f + l).casefold():
        out = f"{f} {l}".upper() if out.isupper() else f"{f} {l}"
    return out


def tidy(name_raw: str, first: str, last: str) -> tuple[str, str, str]:
    f0, l0 = str(first or "").strip(), str(last or "").strip()
    if _CODE_FIELD.match(l0) and len(tidy_part(f0, last=True).split(" ")) > 1:
        t = tidy_part(f0, last=True).split(" ")
        f, l = t[0], " ".join(t[1:])
        raw = re.sub(r"\s+", " ", str(name_raw or "")).strip()
        if l0 and raw.casefold().endswith(" " + l0.casefold()):     # the same code at the end of name_raw ('Baker Fr')
            name_raw = raw[: -len(l0)].strip()
    elif _CODE_FIELD.match(f0) and len(tidy_part(l0, last=True).split(" ")) > 1:
        t = tidy_part(l0, last=True).split(" ")
        f, l = t[0], " ".join(t[1:])
    else:
        f, l = tidy_part(first), tidy_part(last, last=True)
    return tidy_raw(name_raw, f, l), f, l
