#!/usr/bin/env python3
"""
fetch_nj_parcels.py — MOD-IV assessment roll + SR1A sales for Bridgewater Twp (1806).

Uses the fixed-width parsers from tools/nj_parcels (johnjreiser/NJParcelTools,
ported to Python 3 by setup_tools.sh):
    TaxListParser.TaxListParser    MOD-IV certified tax list records (701 chars)
    SR1AParser.SR1AParser2013      SR1A "Grantor's Listing" sales records (665 chars)

Download mode looks for Somerset / statewide .zip links on the NJ Division of
Taxation index pages (the file URL pattern changes from year to year, so the
links are discovered rather than hard-coded). If the State site is blocked, or
you obtained a file by hand or by OPRA, parse it directly:

    python3 fetch_nj_parcels.py --modiv-file Somerset24.txt --year 2024
    python3 fetch_nj_parcels.py --sr1a-file  SR1A_2024.txt   --year 2024

Writes ./nj_parcels/
    raw/                                   downloaded zips + extracted flat files
    bridgewater_modiv_<year>.csv           every Bridgewater parcel, all MOD-IV fields
    bridgewater_sr1a_<year>.csv            every Bridgewater recorded sale
"""
from __future__ import annotations

import argparse
import csv
import io
import re
import sys
import zipfile
from pathlib import Path
from urllib.parse import urljoin

import requests

from _audit_common import (PARCEL_DIR, TOOLS_DIR, USER_AGENT, RateLimiter, ensure_dirs,
                           log_block, looks_blocked)

PT_ROOT = TOOLS_DIR / "nj_parcels"
if not (PT_ROOT / "TaxListParser.py").exists():
    sys.exit(f"Missing {PT_ROOT} — run ./setup_tools.sh first.")
sys.path.insert(0, str(PT_ROOT))
import SR1AParser      # noqa: E402
import TaxListParser   # noqa: E402

PORTAL = "nj.gov/treasury/taxation"
COUNTY_CODE, DISTRICT_CODE = "18", "06"        # Somerset County / Bridgewater Township
MUNCODE = COUNTY_CODE + DISTRICT_CODE          # 1806
MODIV_INDEX = "https://www.nj.gov/treasury/taxation/lpt/TaxListSearchPublicWebpage.shtml"
SR1A_INDEX = "https://www.nj.gov/treasury/taxation/lpt/statdata.shtml"
RAW = PARCEL_DIR / "raw"


def get(session, limiter, url: str):
    limiter.wait()
    try:
        r = session.get(url, timeout=180)
    except requests.RequestException as e:
        log_block(PORTAL, url, "network_denied" if "403" in str(e) or "Tunnel" in str(e) else "request_error", e)
        return None
    kind = looks_blocked(r.status_code, r.text if "html" in r.headers.get("content-type", "") and not r.ok else "")
    if kind or not r.ok:
        log_block(PORTAL, url, kind or f"http_{r.status_code}", "")
        return None
    return r


def find_links(session, limiter, index: str, want: re.Pattern, year: int) -> list[str]:
    r = get(session, limiter, index)
    if r is None:
        return []
    hrefs = re.findall(r'href=["\']([^"\']+\.(?:zip|txt))["\']', r.text, re.I)
    yy = str(year)[-2:]
    out = []
    for h in hrefs:
        name = h.rsplit("/", 1)[-1]
        if want.search(h) and (str(year) in h or re.search(rf"(?<!\d){yy}(?!\d)", name)):
            out.append(urljoin(index, h))
    return sorted(set(out))


def extract(content: bytes, dest: Path, name: str) -> list[Path]:
    dest.mkdir(parents=True, exist_ok=True)
    if content[:2] != b"PK":
        p = dest / name
        p.write_bytes(content)
        return [p]
    (dest / name).write_bytes(content)
    paths = []
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        for member in z.namelist():
            if member.endswith("/"):
                continue
            p = dest / Path(member).name
            p.write_bytes(z.read(member))
            paths.append(p)
    return paths


def parse_modiv(path: Path, year: int) -> int:
    out = PARCEL_DIR / f"bridgewater_modiv_{year}.csv"
    n = bad = 0
    with path.open("r", encoding="latin-1", newline="") as f, out.open("w", newline="", encoding="utf-8") as o:
        w = None
        for line in f:
            if line[:4] != MUNCODE:
                continue
            try:
                rec = TaxListParser.TaxListParser(line, source=str(year))
                fields = [x for x in rec.fields if x not in ("pams_pin", "source")]
                row = {"pams_pin": rec.getPAMSpin(), "source_year": year,
                       **{k: rec.getField(k) for k in fields}}
            except Exception:
                bad += 1
                continue
            if w is None:
                w = csv.DictWriter(o, list(row))
                w.writeheader()
            w.writerow(row)
            n += 1
    print(f"MOD-IV {path.name}: {n} Bridgewater parcels -> {out.name}" + (f" ({bad} unparseable)" if bad else ""))
    return n


def parse_sr1a(path: Path, year: int) -> int:
    out = PARCEL_DIR / f"bridgewater_sr1a_{year}.csv"
    parser = SR1AParser.SR1AParser if year <= 2012 else SR1AParser.SR1AParser2013
    n = bad = 0
    with path.open("r", encoding="latin-1", newline="") as f, out.open("w", newline="", encoding="utf-8") as o:
        w = None
        for line in f:
            if line[:2] != COUNTY_CODE or line[2:4] != DISTRICT_CODE:
                continue
            try:
                rec = parser(line.rstrip("\r\n"))
                row = {"pams_pin": rec.getPAMSpin(), "source_year": year,
                       **{k: rec.getField(k) for k in rec.fields if k in rec.tags}}
            except Exception:
                bad += 1
                continue
            if w is None:
                w = csv.DictWriter(o, list(row))
                w.writeheader()
            w.writerow(row)
            n += 1
    print(f"SR1A {path.name}: {n} Bridgewater sales -> {out.name}" + (f" ({bad} unparseable)" if bad else ""))
    return n


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--year", type=int, nargs="+", required=True)
    ap.add_argument("--modiv-file", type=Path, help="local MOD-IV flat file (skips download)")
    ap.add_argument("--sr1a-file", type=Path, help="local SR1A flat file (skips download)")
    ap.add_argument("--modiv-url", help="explicit MOD-IV zip URL (overrides link discovery)")
    ap.add_argument("--sr1a-url", help="explicit SR1A zip URL (overrides link discovery)")
    ap.add_argument("--delay", type=float, default=1.5)
    args = ap.parse_args()
    ensure_dirs()

    if args.modiv_file or args.sr1a_file:
        if args.modiv_file:
            parse_modiv(args.modiv_file, args.year[0])
        if args.sr1a_file:
            parse_sr1a(args.sr1a_file, args.year[0])
        return

    limiter = RateLimiter(max(args.delay, 1.5))
    session = requests.Session()
    session.headers["User-Agent"] = USER_AGENT
    for year in args.year:
        jobs = (
            ("modiv", [args.modiv_url] if args.modiv_url else
             find_links(session, limiter, MODIV_INDEX, re.compile(r"somerset", re.I), year), parse_modiv),
            ("sr1a", [args.sr1a_url] if args.sr1a_url else
             find_links(session, limiter, SR1A_INDEX, re.compile(r"sr-?1a|grantor", re.I), year), parse_sr1a),
        )
        for label, urls, parse in jobs:
            if not urls:
                print(f"{year} {label}: no download link found — pass --{label}-url or --{label}-file")
                log_block(PORTAL, MODIV_INDEX if label == "modiv" else SR1A_INDEX, "no_link_found",
                          f"{label} {year}: export manually")
                continue
            for url in urls:
                r = get(session, limiter, url)
                if r is None:
                    continue
                for p in extract(r.content, RAW / f"{label}_{year}", url.rsplit("/", 1)[-1]):
                    if p.suffix.lower() in (".txt", ".dat", "") and p.stat().st_size > 10000:
                        parse(p, year)


if __name__ == "__main__":
    main()
