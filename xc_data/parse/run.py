"""The single parse driver: raw result files -> merge parts (see xc_data/parse/__init__.py for the layout).

    .venv/bin/python -I xc_data/parse/run.py                     every part in build order
    .venv/bin/python -I xc_data/parse/run.py --part pdfB [...]   the named parts, in build order
    .venv/bin/python -I xc_data/parse/run.py --list
    .venv/bin/python -I xc_data/parse/run.py --part ocr --ocr-strips     build missing strip-OCR caches (macOS)
    .venv/bin/python -I xc_data/parse/run.py --part gapfill_cw --probe   list races per file, write nothing

Each part runs in a fresh process so no module state leaks from one part to the next.
Reads data/raw and data/ref only; never fetches.
"""
from __future__ import annotations

import argparse
import importlib
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from xc_data.parse import PARTS  # noqa: E402


def run_here(label: str, ocr_strips: bool = False, probe: bool = False) -> None:
    mod = importlib.import_module(PARTS[label][0])
    if ocr_strips:
        mod.build_caches()
    elif probe:
        mod.main(probe=True)
    else:
        mod.main()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--part", nargs="+", choices=list(PARTS), help="parts to run (default: all, in build order)")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--ocr-strips", action="store_true", help="with --part ocr: build the missing OCR caches")
    ap.add_argument("--probe", action="store_true", help="with --part gapfill_cw: list races, write nothing")
    ap.add_argument("--in-process", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a.list:
        for k, (mod, what) in PARTS.items():
            print(f"{k:16s} {mod:40s} {what}")
        return 0
    todo = [k for k in PARTS if not a.part or k in a.part]
    if a.in_process:
        for k in todo:
            run_here(k, a.ocr_strips, a.probe)
        return 0
    for k in todo:
        t0 = time.time()
        cmd = [sys.executable, "-I", __file__, "--in-process", "--part", k]
        cmd += ["--ocr-strips"] * a.ocr_strips + ["--probe"] * a.probe
        r = subprocess.run(cmd)
        print(f"part {k}: exit {r.returncode} ({time.time() - t0:.0f}s)", flush=True)
        if r.returncode != 0:
            return r.returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
