# pdf_ocr

This reads scanned PDFs (results files that contain only images) using macOS Vision, the text recognition built into the Mac. No install is needed.

```bash
swiftc -O xc_data/ocr/pdf_ocr.swift -o xc_data/ocr/pdf_ocr   # build once (the binary is git-ignored)
xc_data/ocr/pdf_ocr file.pdf [scale=3] > file.ocr.jsonl
```

It writes one JSON line per recognised text line: `page, text, x, y, w, h, conf`. Positions are page fractions measured from the top-left, so you can rebuild table rows from y and columns from x. Tested on the 2014 CIS Nationals PDF: 10 pages in about 30 s, mean confidence 0.999.
