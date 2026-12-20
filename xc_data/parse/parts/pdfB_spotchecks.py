"""Spot-check parsed races against the PDF text (used by part pdfB to fill the log)."""
from __future__ import annotations
import re
import pandas as pd

CHECKS = [  # (race_id, source pdf filename, page text kind)
    ("2018-oua-xc-championships-M", "2018OUAXCResults2.pdf"),
    ("2018-oua-xc-championships-F", "2018OUAXCResults2.pdf"),
    ("2017-subway-aus-championship-F", "2017_Subway_AUS-s_Cross_Country_Championship_-_results.pdf"),
    ("2019-subway-aus-championships-M", "2019-AUS-Final-updated-oct-27.pdf"),
    ("2019-canada-west-cross-country-champs-M", "CANWEST-2019-Overall.pdf"),
    ("2018-rseq-championship-F", "RSEQ2018XC.pdf"),
]


def _fmt_variants(t):
    m, s = divmod(t, 60)
    out = {f"{int(m)}:{int(s):02d}", f"{int(m)}:{s:04.1f}", f"{int(m)}:{s:05.2f}", f"{int(m)}:{int(s):02d}.0"}
    if m >= 60:
        h, mm = divmod(int(m), 60)
        out |= {f"{h}:{mm:02d}:{int(s):02d}", f"{h}:{mm:02d}:{s:04.1f}"}
    return out


def run(out_res, loader, raw_dir):
    lines_out = []
    for rid, fname in CHECKS:
        season = rid[:4]
        csv = out_res / season / f"{rid}.csv"
        if not csv.exists():
            lines_out.append(f"- {rid}: CSV not found, check skipped")
            continue
        df = pd.read_csv(csv)
        plain, _ = loader(raw_dir / season / fname)
        text = "\n".join(plain).split("\n")
        fin = df[df.status == "FIN"].sort_values("place")
        picks = []
        for pl in (1, 2, 3, 10, 50):
            r = fin[fin.place == pl]
            if len(r):
                picks.append(r.iloc[0])
        picks.append(fin.iloc[-1])
        res = []
        mxp = 0
        for ln in text:
            mm = re.match(r"^(\d{1,3})\s+(?:\d{1,3}\s+)?\d{1,4}\s+\S+.*\d+:\d\d\S*\s*$", ln.strip())
            if mm and "Event" not in ln:
                mxp = max(mxp, int(mm.group(1)))
        for r in picks:
            last = re.sub(r"[^a-z]", "", str(r["last"]).lower())
            vs = _fmt_variants(r.time_s) if pd.notna(r.time_s) else set()
            hit = False
            for ln in text:
                norm = re.sub(r"[^a-z]", "", ln.lower())
                if last and last in norm and any(v in ln for v in vs) and re.search(rf"(^|\s){int(r.place)}[\s.]", ln):
                    hit = True
                    break
            res.append(f"{int(r.place)}:{r['name_raw']} {'OK' if hit else 'MISMATCH'}")
        res.append(f"max leading place printed in PDF {mxp} vs parsed last {int(fin.iloc[-1].place)}")
        res.append(f"max leading place printed in PDF {mxp} vs parsed last {int(fin.iloc[-1].place)}")
        lines_out.append(f"- {rid} (vs {fname}): places 1, 2, 3, 10, 50 and last ({int(fin.iloc[-1].place)}) compared on name, place and time: " + "; ".join(res))
    return lines_out
