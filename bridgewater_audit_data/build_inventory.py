#!/usr/bin/env python3
"""build_inventory.py — summarise everything collected: files, row counts, blocked portals."""
from __future__ import annotations

import csv
import sys
from collections import Counter

from _audit_common import BLOCK_LOG, CSV_DIR, ELEC_DIR, PARCEL_DIR, PDF_DIR, DATA

csv.field_size_limit(sys.maxsize)


def rows(path) -> int:
    with path.open(newline="", encoding="utf-8", errors="replace") as f:
        return max(sum(1 for _ in csv.reader(f)) - 1, 0)


def main():
    lines = ["# Bridgewater audit dataset inventory", ""]
    for label, d in (("bridgewater_pdfs", PDF_DIR), ("elec_campaign", ELEC_DIR),
                     ("nj_parcels", PARCEL_DIR), ("processed_csv", CSV_DIR)):
        files = sorted(p for p in d.rglob("*") if p.is_file() and p.name != ".gitkeep")
        by_ext = Counter(p.suffix.lower() or "(none)" for p in files)
        size = sum(p.stat().st_size for p in files)
        lines += [f"## {label}/", "",
                  f"{len(files)} files, {size / 1e6:.1f} MB "
                  f"({', '.join(f'{n} {e}' for e, n in by_ext.most_common()) or 'empty'})", ""]
        csvs = [p for p in files if p.suffix.lower() == ".csv" and d != PDF_DIR or p.name == "download_manifest.csv"]
        if csvs:
            lines += ["| CSV | rows |", "|---|---:|"]
            lines += [f"| {p.relative_to(d)} | {rows(p):,} |" for p in csvs[:200]]
            lines.append("")
    man = PDF_DIR / "download_manifest.csv"
    if man.exists():
        with man.open(newline="", encoding="utf-8") as f:
            cats = Counter(r.get("category") or "(uncategorised)" for r in csv.DictReader(f))
        if cats:
            lines += ["## Downloads by category", "", "| category | files |", "|---|---:|"]
            lines += [f"| {c} | {n} |" for c, n in cats.most_common()] + [""]
    lines += ["## Blocked portals (export these manually)", ""]
    if BLOCK_LOG.exists():
        with BLOCK_LOG.open(newline="", encoding="utf-8") as f:
            blocks = list(csv.DictReader(f))
        agg = Counter((b["portal"], b["kind"]) for b in blocks)
        lines += ["| portal | kind | count | example URL |", "|---|---|---:|---|"]
        for (portal, kind), n in agg.most_common():
            ex = next(b["url"] for b in blocks if (b["portal"], b["kind"]) == (portal, kind))
            lines.append(f"| {portal} | {kind} | {n} | {ex} |")
    else:
        lines.append("None logged.")
    text = "\n".join(lines) + "\n"
    (DATA / "INVENTORY.md").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
