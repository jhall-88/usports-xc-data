"""The name tidy shared by every part (xc_data/parse/formats/names.py)."""
import pytest

from xc_data.parse.formats.names import fix_mojibake, tidy


@pytest.mark.parametrize("raw,first,last,want", [
    ("S # 288 Bolan-Campbell", "S", "Bolan-Campbell", ("S Bolan-Campbell", "S", "Bolan-Campbell")),
    ("# 255 Godin, Olivier", "Olivier", "Godin", ("Godin, Olivier", "Olivier", "Godin")),
    ("Ella R2 Bieniasz", "Ella", "Bieniasz", ("Ella Bieniasz", "Ella", "Bieniasz")),
    ("Jacopo Fragasso (r)", "Jacopo", "Fragasso", ("Jacopo Fragasso", "Jacopo", "Fragasso")),
    ("Danielle Blanchette R", "Danielle", "Blanchette R", ("Danielle Blanchette", "Danielle", "Blanchette")),
    ("Fader ( R ), Samant", "Samant", "Fader ( R )", ("Fader, Samant", "Samant", "Fader")),
    ("File, Ruby R", "Ruby", "File", ("File, Ruby", "Ruby", "File")),
    ("Audrey Bédard 1997", "Audrey", "Bédard 1997", ("Audrey Bédard", "Audrey", "Bédard")),
    ("Alexandre Duhaime Lapointe1994", "Alexandre", "Duhaime Lapointe1994",
     ("Alexandre Duhaime Lapointe", "Alexandre", "Duhaime Lapointe")),
    ("Marie-Ève Deschênes", "Marie-Ève W95", "Deschênes", ("Marie-Ève Deschênes", "Marie-Ève", "Deschênes")),
    ("CALDEWOLFE", "Cal", "Dewolfe", ("CAL DEWOLFE", "Cal", "Dewolfe")),
    ("Michelle Begin-Majo SR 11", "Michelle Begin-Majo SR", "11", ("Michelle Begin-Majo", "Michelle", "Begin-Majo")),
    ("Julia Zrinyi", "95", "Julia Zrinyi", ("Julia Zrinyi", "Julia", "Zrinyi")),
    ("A 131 Andrew Peverill", "A 131 Andrew", "Peverill", ("Andrew Peverill", "Andrew", "Peverill")),
    ("HILL (3RD YEAR), Eric", "Eric", "Hill (3Rd Year)", ("HILL, Eric", "Eric", "Hill")),
    # left alone: an initial, a lone code with no name, a lost accent, a digit inside a word
    ("J. P. Espinoza", "Espinoza", "J. P.", ("J. P. Espinoza", "Espinoza", "J. P.")),
    ("E2", "", "E2", ("E2", "", "E2")),
    ("Hach?, Jo?lle", "Jo?lle", "Hach?", ("Hach?, Jo?lle", "Jo?lle", "Hach?")),
    ("Ella Campbel1", "Ella", "Campbel1", ("Ella Campbel1", "Ella", "Campbel1")),
    ("Tsz (Thomas) Tse", "Thomas", "Tse", ("Tsz (Thomas) Tse", "Thomas", "Tse")),
])
def test_tidy(raw, first, last, want):
    assert tidy(raw, first, last) == want


@pytest.mark.parametrize("s,want", [
    ("Laura Oâ€™Neill", "Laura O’Neill"), ("Tãªtu, Ã‰lizabeth", "Têtu, Élizabeth"), ("PetraÅ¡kaite", "Petraškaite"),
    ("M‚lanie", "Mélanie"), ("Rose-Annie C“t‚", "Rose-Annie Côté"), ("Louis-\x90tienne", "Louis-Étienne"),
    ("ORDO¤O", "ORDOÑO"), ("Bouchard-\xadHall", "Bouchard-Hall"), ("Le Rudul…", "Le Rudul…"), ("O’Neill", "O’Neill"),
    ("Côté", "Côté"),
])
def test_fix_mojibake(s, want):
    assert fix_mojibake(s) == want
