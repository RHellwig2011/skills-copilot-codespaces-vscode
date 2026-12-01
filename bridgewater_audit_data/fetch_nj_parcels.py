#!/usr/bin/env python3
"""
fetch_nj_parcels.py — MOD-IV assessment roll + SR1A sales for Bridgewater Twp (1806).

Uses the fixed-width parsers from tools/nj_parcels (johnjreiser/NJParcelTools,
ported to Python 3 by setup_tools.sh):
    TaxListParser.TaxListParser    MOD-IV certified tax list records (701 chars)
    SR1AParser.SR1AParser2013      SR1A "Grantor's Listing" sales records (665 chars)

Download mode looks for the statewide .zip links on the NJ Division of
Taxation statistical-data page (the file URL pattern changes from year to year, so the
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

try:                                 # some State zips (e.g. modiv-2023) use Deflate64,
    import zipfile_deflate64  # noqa: F401  which the standard library cannot read
except ImportError:
    pass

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
# One index page lists both the statewide MOD-IV zips (modiv-YYYY.zip) and the SR1A
# sales zips (SalesYYYY.zip / YTDSR1AYYYY.zip).
SR1A_INDEX = MODIV_INDEX = "https://www.nj.gov/treasury/taxation/lpt/statdata.shtml"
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


def download(session, limiter, url: str, dest: Path) -> Path | None:
    """Stream a (possibly several-hundred-MB) file to disk; skip if already there."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.stat().st_size > 10000:
        print(f"already downloaded: {dest.name}")
        return dest
    limiter.wait()
    try:
        with session.get(url, timeout=600, stream=True) as r:
            if not r.ok:
                log_block(PORTAL, url, looks_blocked(r.status_code) or f"http_{r.status_code}", "")
                return None
            tmp = dest.with_suffix(dest.suffix + ".part")
            with tmp.open("wb") as f:
                for chunk in r.iter_content(1 << 20):
                    f.write(chunk)
            tmp.rename(dest)
    except requests.RequestException as e:
        log_block(PORTAL, url, "request_error", e)
        return None
    print(f"downloaded {dest.name} ({dest.stat().st_size / 1e6:.1f} MB)")
    return dest


def members(path: Path):
    """Yield (name, line-iterator) for each data file, reading zips without extracting."""
    if not zipfile.is_zipfile(path):
        with path.open("r", encoding="latin-1", newline="") as f:
            yield path.name, f
        return
    with zipfile.ZipFile(path) as z:
        for info in z.infolist():
            if info.is_dir() or info.file_size < 10000 or info.filename.lower().endswith((".pdf", ".xls", ".xlsx", ".doc", ".docx")):
                continue
            if info.filename.lower().endswith(".zip"):      # nested per-county zips
                inner = zipfile.ZipFile(io.BytesIO(z.read(info)))
                for ii in inner.infolist():
                    if not ii.is_dir() and ii.file_size > 10000:
                        yield ii.filename, io.TextIOWrapper(inner.open(ii), encoding="latin-1", newline="")
                continue
            yield info.filename, io.TextIOWrapper(z.open(info), encoding="latin-1", newline="")


def parse_modiv(path: Path, year: int) -> int:
    out = PARCEL_DIR / f"bridgewater_modiv_{year}.csv"
    n = bad = 0
    with out.open("w", newline="", encoding="utf-8") as o:
        w = None
        for line in (ln for _name, f in members(path) for ln in f):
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
    with out.open("w", newline="", encoding="utf-8") as o:
        w = None
        for line in (ln for _name, f in members(path) for ln in f):
            if line[:2] != COUNTY_CODE or line[2:4] != DISTRICT_CODE:
                continue
            try:
                rec = parser(line.rstrip("\r\n"))
                row = {"pams_pin": rec.getPAMSpin(), "source_year": year}
                for k in rec.fields:
                    if k not in rec.tags:
                        continue
                    try:
                        row[k] = rec.getField(k)
                    except Exception:           # layout drift: keep the raw characters
                        row[k] = rec.getFieldRaw(k)
                # Newer files write the realty transfer fee with an explicit decimal
                # point in columns 88-97 instead of 9 implied-decimal digits.
                fee = line[87:97].strip()
                if "." in fee:
                    try:
                        row["realty_transfer_fee"] = float(fee)
                        row["rtf_error_flag"] = ""
                    except ValueError:
                        pass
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
             find_links(session, limiter, MODIV_INDEX, re.compile(r"mod-?iv", re.I), year), parse_modiv),
            ("sr1a", [args.sr1a_url] if args.sr1a_url else
             find_links(session, limiter, SR1A_INDEX, re.compile(r"sr-?1a|sales", re.I), year), parse_sr1a),
        )
        for label, urls, parse in jobs:
            if not urls:
                print(f"{year} {label}: no download link found — pass --{label}-url or --{label}-file")
                log_block(PORTAL, MODIV_INDEX, "no_link_found", f"{label} {year}: export manually")
                continue
            for url in urls[:1]:
                path = download(session, limiter, url, RAW / url.rsplit("/", 1)[-1])
                if path:
                    parse(path, year)


if __name__ == "__main__":
    main()
