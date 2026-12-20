"""xc_data.parse: raw result files -> merge parts. One driver, format readers, one recipe per part.

    .venv/bin/python -I xc_data/parse/run.py                 every part, in build order (each in its own process)
    .venv/bin/python -I xc_data/parse/run.py --part pdfB     one part
    .venv/bin/python -I xc_data/parse/run.py --list          the parts and what they cover

Layout
  run.py            the single driver
  paths.py          raw and output locations (where the merge reads the parts)
  route.py          route a file to its reader + finish a race (team mapping, place/time checks, results file);
                    shared by the 2021-23, gapfill_cw and manual_r2 parts
  formats/          one module per source format; they read local files only (no fetching):
    html_pages, html_common, html_tables, text_lines   saved results pages: Trackie inline, Speed River, Startline,
                                                       Raceday, TFRRS tables, text/<pre> results
    text_blocks, rows                                  2010-13 text layouts (RMS, Atlantic Chip, stacked lists)
    pdf_pages, pdf_lines(_common), pdf_layout(_common), PDF results by family: Hy-Tek, Speed River, Trackie,
    pdf_older, pdf_columns, word_layout                RSEQ, Leone, MeetPro, Webscorer, SMS, Race Pro, ...
    saved_pages, saved_html                            pages saved by hand in a browser (TFRRS, athletic.net, Leone,
                                                       RunnerSpace, AthleticLIVE and Startline prints)
    runsignup, rseq_pdf                                RunSignup results JSON; official RSEQ PDFs
    timing_pages                                       other timing-company pages and printouts (gap-fill)
    ocr_scans, ocr_hytek, ocr_strips                   scanned PDFs through macOS Vision OCR caches
  parts/            one recipe per part: which files, which reader, per-meet special cases, where outputs go

Part labels are permanent provenance labels (they are stored in the merged data); see PARTS.
"""

# label -> (recipe module, what it covers). Build order: gapfill_cw needs the six 2010-19 parts and test_2021_2023.
PARTS = {
    "html": ("xc_data.parse.parts.html", "2014-19 html/txt pages listed in data/meets/races_stub.csv"),
    "pdfA": ("xc_data.parse.parts.pdfA", "2014-16 result PDFs"),
    "pdfB": ("xc_data.parse.parts.pdfB", "2017-19 result PDFs"),
    "ocr": ("xc_data.parse.parts.ocr", "scanned 2014-19 PDFs (strip-OCR caches)"),
    "gapfill": ("xc_data.parse.parts.gapfill", "2019 Nationals (RunSignup JSON), 2019 and 2016 RSEQ (official PDFs)"),
    "backfill": ("xc_data.parse.parts.backfill", "2010-13 PDFs and pages"),
    "test_2021_2023": ("xc_data.parse.parts.test_2021_2023", "2021-23 seasons"),
    "test_2024_2026": ("xc_data.parse.parts.test_2024_2026", "2024-26 seasons"),
    "gapfill_cw": ("xc_data.parse.parts.gapfill_cw", "Canada West 2010-23 and OUA 2022 gap-fill (staging)"),
    "manual_r2": ("xc_data.parse.parts.manual_r2", "pages saved by hand in a browser (staging)"),
}
