"""OCR the image-only result PDFs with macOS Vision (xc_data/ocr/pdf_ocr).

Small scanned text OCRs badly straight from the PDF, so each page is rendered at 4x, cropped to the ink,
upscaled 2x into a temporary PDF, and that PDF is OCR'd. Output: data/raw/test_2021_2023/ocr/<meet_id>__<file>.jsonl
(page fractions refer to the cropped page). Cache-first.
"""
import csv, subprocess, sys, tempfile
from pathlib import Path
import pdfplumber, pypdfium2
from PIL import Image, ImageOps
from xc_data.parse.paths import ROOT as PROJ, RAW_2021_2023 as RAW, OCR_BIN as _OCR_BIN

OCR_BIN = _OCR_BIN
OCR_DIR = RAW / "ocr"


def is_scanned(path):
    with pdfplumber.open(path) as pdf:
        n = sum(len((pg.extract_text() or "").strip()) for pg in pdf.pages[:3])
        return n < 50 * min(3, len(pdf.pages))


def ocr_path(meet_id, local_path):
    return OCR_DIR / f"{meet_id}__{Path(local_path).stem}.jsonl"


def prep(src, out_pdf):
    d = pypdfium2.PdfDocument(str(src))
    ims = []
    for pg in d:
        im = pg.render(scale=4).to_pil().convert("L")
        bb = ImageOps.invert(im).point(lambda v: 255 if v > 60 else 0).getbbox()
        if bb:
            im = im.crop(bb)
        im = im.resize((im.width * 2, im.height * 2), Image.LANCZOS)
        ims.append(im.convert("RGB"))
    ims[0].save(out_pdf, save_all=True, append_images=ims[1:], resolution=300)


def strips(src, out_pdf, scale=4, up=2):
    """One output page per text line: ink bands from the horizontal projection of each rendered page."""
    import numpy as np
    d = pypdfium2.PdfDocument(str(src))
    ims, meta = [], []
    for pi, pg in enumerate(d):
        im = pg.render(scale=scale).to_pil().convert("L")
        a = np.asarray(im)
        ink = (a < 140).sum(axis=1)
        rows = ink > max(3, int(0.006 * a.shape[1]))
        bands, start = [], None
        for y, v in enumerate(rows):
            if v and start is None:
                start = y
            elif not v and start is not None:
                bands.append((start, y))
                start = None
        if start is not None:
            bands.append((start, len(rows)))
        # bands much taller than a text line (shading / ruled boxes join rows): re-split with stricter thresholds
        split = []
        for (y0, y1) in bands:
            if y1 - y0 > 20 * scale:
                done = False
                for frac in (0.02, 0.04, 0.08, 0.12):
                    sub = ink[y0:y1] > int(frac * a.shape[1])
                    parts, st = [], None
                    for k, v in enumerate(sub):
                        if v and st is None:
                            st = k
                        elif not v and st is not None:
                            parts.append((y0 + st, y0 + k))
                            st = None
                    if st is not None:
                        parts.append((y0 + st, y1))
                    parts = [q for q in parts if q[1] - q[0] >= 3 * scale]
                    if len(parts) >= 3 and max(q[1] - q[0] for q in parts) <= 20 * scale:
                        split += parts
                        done = True
                        break
                if not done:
                    split.append((y0, y1))
            else:
                split.append((y0, y1))
        bands = split
        # merge bands split by tiny gaps (accents, underscores)
        merged = []
        for b in bands:
            if merged and b[0] - merged[-1][1] <= 2 and (b[1] - merged[-1][0]) < 12 * scale:
                merged[-1] = (merged[-1][0], b[1])
            else:
                merged.append(b)
        for (y0, y1) in merged:
            if y1 - y0 < 3 * scale:
                continue
            strip = im.crop((0, max(0, y0 - 3), im.width, min(im.height, y1 + 3)))
            bb = ImageOps.invert(strip).point(lambda v: 255 if v > 60 else 0).getbbox()
            if not bb:
                continue
            strip = strip.crop((max(0, bb[0] - 10), 0, min(strip.width, bb[2] + 10), strip.height))
            strip = strip.resize((strip.width * up, strip.height * up), Image.LANCZOS)
            canvas = Image.new("L", (strip.width + 80, strip.height + 80), 255)
            canvas.paste(strip, (40, 40))
            ims.append(canvas.convert("RGB"))
            meta.append(dict(page=pi + 1, y0=y0 / im.height))
    ims[0].save(out_pdf, save_all=True, append_images=ims[1:], resolution=300)
    return meta


def strip_lines(meet_id, local_path):
    """OCR (cache-first) one line per strip; returns list of dict(page, y0, text)."""
    out = OCR_DIR / f"{meet_id}__{Path(local_path).stem}.strips.jsonl"
    if not (out.exists() and out.stat().st_size > 0):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td) / "strips.pdf"
            meta = strips(PROJ / local_path, tmp)
            res = subprocess.run([str(OCR_BIN), str(tmp), "1"], capture_output=True, text=True)
        frags = {}
        for line in res.stdout.splitlines():
            d = __import__("json").loads(line)
            frags.setdefault(d["page"], []).append(d)
        rows = []
        for i, m in enumerate(meta, 1):
            fs = sorted(frags.get(i, []), key=lambda d: d["x"])
            rows.append(dict(page=m["page"], y0=m["y0"], text=" ".join(f["text"] for f in fs),
                             conf=min([f["conf"] for f in fs] or [0])))
        out.write_text("\n".join(__import__("json").dumps(r, ensure_ascii=False) for r in rows))
    return [__import__("json").loads(l) for l in out.read_text().splitlines() if l.strip()]


def main():
    OCR_DIR.mkdir(parents=True, exist_ok=True)
    for r in csv.DictReader(open(RAW / "files.csv")):
        if r["format"] != "pdf":
            continue
        src = PROJ / r["local_path"]
        if not is_scanned(src):
            continue
        lines = strip_lines(r["meet_id"], r["local_path"])
        print("strips", r["meet_id"], len(lines))
        out = ocr_path(r["meet_id"], r["local_path"])
        if out.exists() and out.stat().st_size > 0:
            continue
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td) / "crop.pdf"
            prep(src, tmp)
            res = subprocess.run([str(OCR_BIN), str(tmp), "1"], capture_output=True, text=True)
        out.write_text(res.stdout)
        print("ocr", out.name, len(res.stdout.splitlines()), "lines")


if __name__ == "__main__":
    main()
