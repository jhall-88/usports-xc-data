"""Where each part reads its raw files and writes its outputs (project-relative).

The part outputs stay where the merge reads them (`data/meets/races_parts/<part>.csv`,
`data/interim/results_parts/<part>/`, `data/staging/<part>/`, `data/test_seasons/<block>/`).
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]          # project root
OCR_BIN = ROOT / "xc_data/ocr/pdf_ocr"               # macOS Vision helper (built from xc_data/ocr/pdf_ocr.swift)

RAW_2021_2023 = ROOT / "data/raw/test_2021_2023"
OUT_2021_2023 = ROOT / "data/test_seasons/2021_2023"
RAW_2024_2026 = ROOT / "data/raw/test_2024_2026"
OUT_2024_2026 = ROOT / "data/test_seasons/2024_2026"
RAW_GAPFILL_CW = ROOT / "data/raw/gapfill_cw"
STAGE_GAPFILL_CW = ROOT / "data/staging/gapfill_cw"
