"""PDF page text with pdfplumber (plain and layout), cached per file (PDFB_CACHE). Used by parts `pdfB` and `backfill`."""
from __future__ import annotations

import os
import re
from pathlib import Path
import pdfplumber  # noqa: E402
import tempfile


CACHE = Path(os.environ.get("PDFB_CACHE", os.path.join(tempfile.gettempdir(), "pdfB_cache")))

def load_pages(path: Path):
    """Return (plain_pages, layout_pages) text lists (cached on disk, keyed by file mtime)."""
    CACHE.mkdir(parents=True, exist_ok=True)
    key = f"{path.stem}_{int(path.stat().st_mtime)}_{path.stat().st_size}"
    cp = CACHE / (re.sub(r"[^A-Za-z0-9_.-]", "_", key) + ".txt")
    if cp.exists():
        raw = cp.read_text()
        plain, lay = raw.split("\n\x1e\n", 1)
        return plain.split("\n\f\n"), lay.split("\n\f\n")
    with pdfplumber.open(path) as pdf:
        plain = [pg.extract_text() or "" for pg in pdf.pages]
        lay = [pg.extract_text(layout=True) or "" for pg in pdf.pages]
    cp.write_text("\n\f\n".join(plain) + "\n\x1e\n" + "\n\f\n".join(lay))
    return plain, lay
