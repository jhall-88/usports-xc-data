"""Rebuild the source registry in sources/ from the parsers' race tables, the merge and the raw files.

    .venv/bin/python -I -m xc_data.sources            (run by xc_data.build; offline)

Writes meets.csv, races.csv, hosts.csv, raw_manifest.csv and race_table_2010_2026.csv (see sources/README.md).
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
from pathlib import Path
from urllib.parse import urlparse

import pandas as pd

PROJECT = Path(__file__).resolve().parents[1]
OUT = PROJECT / "sources"
RAW = PROJECT / "data/raw"

PARTS = [  # (part label, race table) in merge order
    ("html", "data/meets/races_parts/html.csv"),
    ("pdfA", "data/meets/races_parts/pdfA.csv"),
    ("pdfB", "data/meets/races_parts/pdfB.csv"),
    ("ocr", "data/meets/races_parts/ocr.csv"),
    ("gapfill", "data/meets/races_parts/gapfill.csv"),
    ("backfill", "data/meets/races_parts/backfill.csv"),
    ("test_2021_2023", "data/test_seasons/2021_2023/races.csv"),
    ("gapfill_cw", "data/staging/gapfill_cw/races.csv"),
    ("manual_r2", "data/staging/manual_r2/races.csv"),
    ("test_2024_2026", "data/test_seasons/2024_2026/races.csv"),
]
MERGED_RACES = PROJECT / "data/meets/races_2010_2026.csv"
MERGED_MEETS = PROJECT / "data/meets/meets_2010_2026.csv"
MERGED_RESULTS = PROJECT / "data/interim/merged_test_2021_2026/results.csv"
MAX_SEASON = 2026
MEET_TABLES = [("dev", "data/meets/meets.csv"), ("dev", "data/staging/gapfill_cw/meets.csv"),
               ("dev", "data/staging/manual_r2/meets.csv"), ("2021_2023", "data/test_seasons/2021_2023/meets.csv"),
               ("2024_2026", "data/test_seasons/2024_2026/meets.csv")]

# Host policy written to sources/hosts.csv (docs/data_ethics.md). manual_only: blocked scripts (401/403/406/429/465),
# discourages scraping, or is a JavaScript app; pages are saved by hand in a browser instead.
MANUAL_ONLY = {
    "tfrrs.org": "403 to scripts", "webscorer.com": "403 to scripts", "prestosports.com": "403 to scripts",
    "usports.ca": "403 to scripts", "gogaelsgo.com": "403 to scripts", "startlinetiming.com": "403 to scripts",
    "sportmadesimple.com": "465 to scripts (2014-19 pages were cached before the block was seen)",
    "milesplit.com": "403 to scripts", "gocugo.com": "403 to scripts", "dirtyfeet.ca": "403 to scripts",
    "athleticsontario.ca": "406 to scripts", "world-track.org": "403 to scripts",
    "sportstats.one": "403 to scripts (see docs/data_ethics.md)", "sportstats.ca": "JavaScript app",
    "itsyourrace.com": "403 to scripts", "leonetiming.com": "JavaScript app", "athletic.net": "JavaScript app",
    "athleticlive.com": "JavaScript app", "runnerspace.com": "saved by hand", "raceroster.com": "JavaScript app",
    "raceresult.com": "JavaScript app", "pttiming.com": "JavaScript app", "truenorthtiming.com": "JavaScript app",
    "rseq-stats.ca": "directory pages 403; files by direct URL only", "runsignup.com":
    "400 to a plain request; the 2019 pages were saved by hand (both races, every row)",
}
NOT_USED = {"trackie.com": "Trackie season lists and meet pages: registry only, no crawler ships. "
            "Result files on files.trackie.com are fetched by direct URL."}


def md5(p: Path) -> str:
    h = hashlib.md5()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def host_of(url: str) -> str:
    if not isinstance(url, str) or "://" not in url:
        return ""
    h = urlparse(url).netloc.lower().split(":")[0]
    if h == "web.archive.org":
        return h
    parts = h.split(".")
    return ".".join(parts[-3:]) if parts[-2:] in (["co", "uk"],) else ".".join(parts[-2:])


def obtained(part: str, url: str, notes: str) -> str:
    url, notes = url if isinstance(url, str) else "", notes if isinstance(notes, str) else ""
    if part == "manual_r2" or url.startswith("saved from a browser") or "/manual/" in notes:
        return "manual_save"
    if "web.archive.org" in url:
        return "wayback"
    if part == "ocr" or "OCR" in notes:
        return "script+ocr"
    if "trackie.com/results/" in url or "trackie.com/usports" in url:
        return "inline_trackie"
    return "script"


def build_meets() -> pd.DataFrame:
    rows, seen = [], set()
    for block, rel in MEET_TABLES:
        d = pd.read_csv(PROJECT / rel, dtype=str, keep_default_na=False)
        for r in d.to_dict("records"):
            if r["meet_id"] in seen:
                continue
            seen.add(r["meet_id"])
            rows.append({k: r[k] for k in ("meet_id", "season", "date", "meet_name", "location", "meet_type",
                                           "conference")} | {"block": block})
    return pd.DataFrame(rows).sort_values(["season", "date", "meet_id"], kind="stable")


def build_races() -> pd.DataFrame:
    merged = pd.read_csv(MERGED_RACES, dtype=str, keep_default_na=False)
    chosen = dict(zip(merged.race_id, merged.chosen_source))
    rows = []
    for part, rel in PARTS:
        d = pd.read_csv(PROJECT / rel, dtype=str, keep_default_na=False)
        for r in d.to_dict("records"):
            if int(r["season"]) > MAX_SEASON:
                continue
            rows.append(dict(race_id=r["race_id"], meet_id=r["meet_id"], season=r["season"], date=r["date"],
                             sex=r["sex"], part=part, kept_by_merge=int(chosen.get(r["race_id"]) == part),
                             source_url=r["source_url"] if "://" in r["source_url"] else "",
                             host=host_of(r["source_url"]), source_format=r["source_format"],
                             obtained=obtained(part, r["source_url"], r["parse_notes"]),
                             parse_status=r["parse_status"]))
    return pd.DataFrame(rows)


def build_hosts(races: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for host, g in races[races.host != ""].groupby("host"):
        key = next((k for k in MANUAL_ONLY if host.endswith(k)), None)
        nu = next((k for k in NOT_USED if host.endswith(k) and not host.startswith("files.")), None)
        if key == "rseq-stats.ca":
            policy, reason = "direct_file_only", MANUAL_ONLY[key]
        elif key:
            policy, reason = "manual_only", MANUAL_ONLY[key]
        elif nu and host == "trackie.com":
            policy, reason = "direct_file_only", NOT_USED[nu]
        else:
            policy, reason = "scripted", "public files by direct URL; cache-first, ~1 request/s, honest User-Agent"
        rows.append(dict(host=host, policy=policy, reason=reason, n_race_copies=len(g),
                         parts="|".join(sorted(g.part.unique())), obtained="|".join(sorted(g.obtained.unique()))))
    for k, why in MANUAL_ONLY.items():                      # hosts seen in fetch logs but not as a race source
        if not any(r["host"].endswith(k) for r in rows):
            rows.append(dict(host=k, policy="manual_only", reason=why, n_race_copies=0, parts="", obtained=""))
    return pd.DataFrame(rows).sort_values("host")


def url_index() -> dict[str, str]:
    idx: dict[str, str] = {}
    m = RAW / "results/manifest.json"
    if m.exists():
        for url, e in json.loads(m.read_text()).items():
            if e.get("local_path"):
                idx[e["local_path"]] = url
    stub = pd.read_csv(PROJECT / "data/meets/races_stub.csv", dtype=str, keep_default_na=False)
    for r in stub.to_dict("records"):
        if r["local_path"] and r["result_url"]:
            idx.setdefault(r["local_path"], r["result_url"])
    return idx


def build_raw_manifest() -> pd.DataFrame:
    idx, rows = url_index(), []
    for p in sorted(RAW.rglob("*")):
        if not p.is_file() or p.name == ".DS_Store":
            continue
        rel = p.relative_to(PROJECT).as_posix()
        top = p.relative_to(RAW).parts[0]
        if "/manual/" in rel or top == "gapfill_backfill":
            how = "manual_save"
        elif top == "ocr" or rel.endswith((".jsonl", ".ocr.txt")):
            how = "derived (OCR cache)"
        elif "fetch_log" in p.name or "manifest" in p.name or p.name.endswith("_log.json"):
            how = "fetch log"
        else:
            how = "script"
        block = "2024_2026" if top == "test_2024_2026" else "2021_2023" if top == "test_2021_2023" else \
            "ccaa (parked)" if top == "ccaa" else "dev"
        rows.append(dict(path=rel, bytes=p.stat().st_size, md5=md5(p), block=block,
                         url=idx.get(rel, ""), obtained=how))
    return pd.DataFrame(rows)


def fmt(s: float) -> str:
    if pd.isna(s):
        return ""
    s = round(float(s), 1)
    m, sec = divmod(s, 60)
    return f"{int(m)}:{sec:04.1f}"


def build_race_table() -> pd.DataFrame:
    races = pd.read_csv(MERGED_RACES, dtype=str, keep_default_na=False)
    meets = pd.read_csv(MERGED_MEETS, dtype=str, keep_default_na=False)
    res = pd.read_csv(MERGED_RESULTS, usecols=["race_id", "status", "time_s"], dtype={"race_id": str, "status": str})
    assert races.season.astype(int).max() <= MAX_SEASON
    fin = res[(res.status == "FIN") & res.time_s.notna()]
    g = fin.groupby("race_id").time_s
    summ = pd.DataFrame({"n_timed": g.size(), "winning_time_s": g.min(), "q1_time_s": g.quantile(0.25),
                         "median_time_s": g.median(), "q3_time_s": g.quantile(0.75), "mean_time_s": g.mean()})
    t = races.merge(meets[["meet_id", "meet_name", "meet_type", "conference"]], on="meet_id", how="left")
    t = t[["race_id", "meet_id", "meet_name", "season", "date", "sex", "distance_km", "meet_type", "conference",
           "n_finishers", "rated", "parse_status"]].merge(summ, left_on="race_id", right_index=True, how="left")
    t["n_timed"] = t.n_timed.fillna(0).astype(int)
    for c in ["winning_time_s", "q1_time_s", "median_time_s", "q3_time_s", "mean_time_s"]:
        t[c] = t[c].round(1)
        t[c.replace("_s", "")] = t[c].map(fmt)
    return t.sort_values(["season", "date", "race_id"], kind="stable")


def main() -> None:
    import sys
    if str(PROJECT) not in sys.path:
        sys.path.insert(0, str(PROJECT))
    OUT.mkdir(exist_ok=True)
    meets = build_meets()
    races = build_races()
    hosts = build_hosts(races)
    raw = build_raw_manifest()
    table = build_race_table()
    # cross-check: every merged 2010-26 race appears once per part it came from, and its kept part exists
    merged = pd.read_csv(MERGED_RACES, dtype=str, keep_default_na=False)
    dup = races.groupby(["race_id", "part"]).size()
    assert (dup == 1).all(), f"race listed twice in one part: {list(dup[dup > 1].index)[:5]}"
    kept = races[races.kept_by_merge == 1]
    missing = set(merged.race_id) - set(kept.race_id)
    assert not missing, f"merged races with no registry copy: {sorted(missing)[:5]}"
    for name, df in [("meets", meets), ("races", races), ("hosts", hosts), ("raw_manifest", raw),
                     ("race_table_2010_2026", table)]:
        df.to_csv(OUT / f"{name}.csv", index=False, quoting=csv.QUOTE_MINIMAL)
        print(f"wrote sources/{name}.csv: {len(df)} rows")


if __name__ == "__main__":
    main()
