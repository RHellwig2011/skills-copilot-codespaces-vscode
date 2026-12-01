#!/usr/bin/env python3
"""
parse_pdfs_to_csv.py — turn every downloaded PDF / spreadsheet into searchable CSVs.

Reads   ./bridgewater_pdfs/            (+ download_manifest.csv for source URL/title/date)
Writes  ./processed_csv/
    pdf_inventory.csv      one row per file: pages, chars, tables, bill rows, needs_ocr, errors
    pdf_text_pages.csv     one row per page: full extracted text (grep / pandas searchable)
    pdf_tables_rows.csv    one row per table row found by pdfplumber (c01..cNN cell columns)
    bills_list_items.csv   one row per bill-list / check-register line item
                           (vendor, description, PO, check no, account, date, amount)
    spreadsheets/<file>__<sheet>.csv   each downloaded workbook sheet converted to CSV

Incremental: files already in pdf_inventory.csv are skipped unless --force.

Usage:
    python3 parse_pdfs_to_csv.py [--force] [--limit N] [--pdf-dir DIR] [--out-dir DIR]
"""
from __future__ import annotations

import argparse
import csv
import logging
import re
import sys
from pathlib import Path

import pandas as pd
import pdfplumber

from _audit_common import CSV_DIR, PDF_DIR, ensure_dirs, guess_date, now, safe_name

csv.field_size_limit(sys.maxsize)
logging.getLogger("pdfminer").setLevel(logging.ERROR)

MAX_CELLS = 20
INV_COLS = ["filename", "source_url", "title", "date", "category", "file_type", "pages",
            "text_chars", "tables", "table_rows", "bill_rows", "is_bill_list",
            "needs_ocr", "error", "parsed_at"]
TEXT_COLS = ["filename", "source_url", "title", "date", "page", "text"]
TABLE_COLS = ["filename", "date", "page", "table_index", "row_index"] + \
             [f"c{i:02d}" for i in range(1, MAX_CELLS + 1)]
BILL_COLS = ["filename", "source_url", "doc_date", "page", "line_no", "vendor",
             "description", "po_number", "check_number", "account_number",
             "line_date", "amount", "extraction", "raw_line"]

BILL_DOC_RX = re.compile(
    r"(bills?\s*list|list\s+of\s+bills|check\s+register|claims?\s+(list|register)|"
    r"vendor\s+(name|#|no)|p\.?o\.?\s*(#|no|number)|purchase\s+order|payment\s+of\s+(bills|claims)|"
    r"voucher|disbursement)", re.I)
AMOUNT_RX = re.compile(r"\(?-?\$?\s?\d{1,3}(?:,\d{3})*\.\d{2}\)?-?(?!\d)|\(?-?\$?\s?\d+\.\d{2}\)?-?(?!\d)")
DATE_RX = re.compile(r"(?<!\d)(\d{1,2}/\d{1,2}/\d{2,4})(?!\d)")
PO_RX = re.compile(r"(?:P\.?O\.?\s*#?\s*|\b)(\d{2}-\d{4,6})\b")
ACCT_RX = re.compile(r"\b([A-Z]?-?\d{1,2}-\d{2}-\d{2,3}-\d{2,4}(?:-\d{2,4})*)\b")
CHECK_RX = re.compile(r"(?:ch(?:ec)?k\.?\s*(?:#|no\.?)?\s*)(\d{4,8})", re.I)
SKIP_LINE_RX = re.compile(
    r"^\s*(page\s+\d+|total|sub-?total|grand\s+total|fund\s+total|report\s+(date|printed)|"
    r"range\s+of|vendor\s+#?\s*name|p\.?o\.?\s*#|description|bridgewater\s+township)\b", re.I)


def money(s: str) -> str:
    neg = "(" in s or s.strip().endswith("-") or s.strip().startswith("-")
    num = re.sub(r"[^\d.]", "", s)
    try:
        v = float(num)
    except ValueError:
        return ""
    return f"{-v if neg else v:.2f}"


def load_manifest(pdf_dir: Path) -> dict[str, dict]:
    path = pdf_dir / "download_manifest.csv"
    if not path.exists():
        return {}
    with path.open(newline="", encoding="utf-8") as f:
        return {r["filename"]: r for r in csv.DictReader(f)}


def bill_rows_from_text(text: str):
    """Heuristic line parser: '<vendor / description ...> <amount>' lines."""
    for i, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if len(line) < 8 or SKIP_LINE_RX.search(line):
            continue
        amts = list(AMOUNT_RX.finditer(line))
        if not amts:
            continue
        last = amts[-1]
        if last.end() < len(line) - 3:      # amount must end the line
            continue
        head = line[:amts[0].start()].strip() if len(amts) > 1 else line[:last.start()].strip()
        if not re.search(r"[A-Za-z]{3}", head):
            continue
        po = PO_RX.search(head)
        acct = ACCT_RX.search(line)
        chk = CHECK_RX.search(line)
        dt = DATE_RX.search(line)
        desc = head
        for m in (acct, dt):
            if m:
                desc = desc.replace(m[0], " ")
        if po:
            desc = desc.replace(po[0], " ")
        desc = re.sub(r"\s{2,}", "  ", desc).strip(" -|")
        parts = re.split(r"\s{2,}", desc, maxsplit=1)
        yield {
            "line_no": i, "vendor": parts[0].strip(),
            "description": parts[1].strip() if len(parts) > 1 else "",
            "po_number": po[1] if po else "", "check_number": chk[1] if chk else "",
            "account_number": acct[1] if acct else "",
            "line_date": dt[1] if dt else "", "amount": money(last[0]),
            "extraction": "text", "raw_line": line,
        }


def bill_rows_from_table(table: list[list]):
    """Use a header row (vendor / description / amount ...) when pdfplumber finds a grid."""
    if not table or len(table) < 2:
        return
    header_idx, cols = None, {}
    for hi, row in enumerate(table[:4]):
        names = [(c or "").strip().lower() for c in row]
        found = {}
        for ci, n in enumerate(names):
            if re.search(r"vendor|payee|name", n):
                found.setdefault("vendor", ci)
            elif re.search(r"desc|item|purpose", n):
                found.setdefault("description", ci)
            elif re.search(r"amount|total|paid|payment", n):
                found["amount"] = ci
            elif re.search(r"p\.?o\.?|purchase", n):
                found.setdefault("po_number", ci)
            elif re.search(r"ch(ec)?k", n):
                found.setdefault("check_number", ci)
            elif re.search(r"acc(oun)?t|budget|line", n):
                found.setdefault("account_number", ci)
            elif "date" in n:
                found.setdefault("line_date", ci)
        if "amount" in found and ("vendor" in found or "description" in found):
            header_idx, cols = hi, found
            break
    if header_idx is None:
        return
    for ri, row in enumerate(table[header_idx + 1:], header_idx + 2):
        def cell(key):
            ci = cols.get(key)
            return re.sub(r"\s+", " ", (row[ci] or "")).strip() if ci is not None and ci < len(row) else ""
        amt = AMOUNT_RX.search(cell("amount"))
        if not amt or re.match(r"(sub|grand)?\s*total", cell("vendor") or cell("description"), re.I):
            continue
        yield {
            "line_no": ri, "vendor": cell("vendor"), "description": cell("description"),
            "po_number": cell("po_number"), "check_number": cell("check_number"),
            "account_number": cell("account_number"), "line_date": cell("line_date"),
            "amount": money(amt[0]), "extraction": "table",
            "raw_line": " | ".join((c or "").replace("\n", " ") for c in row),
        }


class Writers:
    def __init__(self, out: Path, fresh: bool):
        self.files, self.writers = [], {}
        for name, cols in (("pdf_inventory", INV_COLS), ("pdf_text_pages", TEXT_COLS),
                           ("pdf_tables_rows", TABLE_COLS), ("bills_list_items", BILL_COLS)):
            path = out / f"{name}.csv"
            new = fresh or not path.exists()
            f = path.open("w" if new else "a", newline="", encoding="utf-8")
            w = csv.DictWriter(f, cols, extrasaction="ignore")
            if new:
                w.writeheader()
            self.files.append(f)
            self.writers[name] = w

    def __getitem__(self, k):
        return self.writers[k]

    def close(self):
        for f in self.files:
            f.close()


def parse_pdf(path: Path, meta: dict, w: Writers) -> dict:
    inv = {"pages": 0, "text_chars": 0, "tables": 0, "table_rows": 0, "bill_rows": 0,
           "is_bill_list": False, "needs_ocr": False, "error": ""}
    base = {"filename": path.name, "source_url": meta.get("source_url", ""),
            "title": meta.get("title", ""), "date": meta.get("date", "")}
    name_hint = f"{path.name} {meta.get('title', '')} {meta.get('category', '')}"
    doc_is_bills = bool(re.search(r"bills?[\s_-]*list|check[\s_-]*register|claims", name_hint, re.I))
    with pdfplumber.open(path) as pdf:
        inv["pages"] = len(pdf.pages)
        for pno, page in enumerate(pdf.pages, 1):
            try:
                text = page.extract_text(layout=False) or ""
                tables = page.extract_tables() or []
            except Exception as e:  # one bad page must not lose the document
                inv["error"] = f"page {pno}: {type(e).__name__}: {e}"[:300]
                page.flush_cache()
                continue
            inv["text_chars"] += len(text)
            if text.strip():
                w["pdf_text_pages"].writerow({**base, "page": pno, "text": text})
            if not base["date"]:
                base["date"] = guess_date(text[:600])
            page_is_bills = doc_is_bills or len(BILL_DOC_RX.findall(text)) >= 2
            table_bill_rows = 0
            for ti, table in enumerate(tables, 1):
                inv["tables"] += 1
                for ri, row in enumerate(table, 1):
                    cells = [re.sub(r"[ \t]+", " ", (c or "")).strip() for c in row][:MAX_CELLS]
                    if not any(cells):
                        continue
                    inv["table_rows"] += 1
                    w["pdf_tables_rows"].writerow({
                        "filename": path.name, "date": base["date"], "page": pno,
                        "table_index": ti, "row_index": ri,
                        **{f"c{i:02d}": c for i, c in enumerate(cells, 1)}})
                if page_is_bills:
                    for item in bill_rows_from_table(table):
                        table_bill_rows += 1
                        w["bills_list_items"].writerow({
                            "filename": path.name, "source_url": base["source_url"],
                            "doc_date": base["date"], "page": pno, **item})
            if page_is_bills:
                inv["is_bill_list"] = True
                if not table_bill_rows:     # no usable grid: fall back to text lines
                    for item in bill_rows_from_text(page.extract_text(layout=True) or text):
                        table_bill_rows += 1
                        w["bills_list_items"].writerow({
                            "filename": path.name, "source_url": base["source_url"],
                            "doc_date": base["date"], "page": pno, **item})
                inv["bill_rows"] += table_bill_rows
            page.flush_cache()
    inv["needs_ocr"] = inv["pages"] > 0 and inv["text_chars"] < 40 * inv["pages"]
    inv["date"] = base["date"]
    return inv


def parse_spreadsheet(path: Path, out: Path) -> dict:
    inv = {"pages": 0, "text_chars": 0, "tables": 0, "table_rows": 0, "bill_rows": 0,
           "is_bill_list": False, "needs_ocr": False, "error": ""}
    sdir = out / "spreadsheets"
    sdir.mkdir(exist_ok=True)
    if path.suffix.lower() == ".csv":
        sheets = {"csv": pd.read_csv(path, dtype=str, header=None, encoding_errors="replace",
                                     on_bad_lines="skip")}
    else:
        sheets = pd.read_excel(path, sheet_name=None, dtype=str, header=None)
    for name, df in sheets.items():
        df = df.dropna(how="all").dropna(axis=1, how="all")
        if df.empty:
            continue
        df.to_csv(sdir / f"{safe_name(path.stem)}__{safe_name(str(name))}.csv", index=False, header=False)
        inv["pages"] += 1
        inv["tables"] += 1
        inv["table_rows"] += len(df)
    return inv


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pdf-dir", type=Path, default=PDF_DIR)
    ap.add_argument("--out-dir", type=Path, default=CSV_DIR)
    ap.add_argument("--force", action="store_true", help="re-parse everything from scratch")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    ensure_dirs()
    args.out_dir.mkdir(parents=True, exist_ok=True)

    manifest = load_manifest(args.pdf_dir)
    done: set[str] = set()
    inv_path = args.out_dir / "pdf_inventory.csv"
    if inv_path.exists() and not args.force:
        with inv_path.open(newline="", encoding="utf-8") as f:
            done = {r["filename"] for r in csv.DictReader(f)}
    files = sorted(p for p in args.pdf_dir.iterdir()
                   if p.suffix.lower() in (".pdf", ".xls", ".xlsx", ".xlsm", ".csv", ".ods")
                   and p.name != "download_manifest.csv" and p.name not in done)
    if args.limit:
        files = files[:args.limit]
    print(f"{len(files)} file(s) to parse ({len(done)} already done) from {args.pdf_dir}")

    w = Writers(args.out_dir, fresh=args.force or not done)
    totals = {"files": 0, "errors": 0, "needs_ocr": 0, "bill_rows": 0, "table_rows": 0}
    try:
        for n, path in enumerate(files, 1):
            meta = manifest.get(path.name, {})
            try:
                inv = parse_pdf(path, meta, w) if path.suffix.lower() == ".pdf" \
                    else parse_spreadsheet(path, args.out_dir)
            except Exception as e:
                inv = {"error": f"{type(e).__name__}: {e}"[:300]}
                totals["errors"] += 1
            w["pdf_inventory"].writerow({
                "filename": path.name, "source_url": meta.get("source_url", ""),
                "title": meta.get("title", ""), "date": inv.get("date") or meta.get("date", ""),
                "category": meta.get("category", ""), "file_type": path.suffix.lower().lstrip("."),
                "parsed_at": now(), **{k: v for k, v in inv.items() if k != "date"}})
            totals["files"] += 1
            totals["needs_ocr"] += bool(inv.get("needs_ocr"))
            totals["bill_rows"] += inv.get("bill_rows", 0)
            totals["table_rows"] += inv.get("table_rows", 0)
            print(f"[{n}/{len(files)}] {path.name}: pages={inv.get('pages', 0)} "
                  f"tables={inv.get('tables', 0)} bills={inv.get('bill_rows', 0)}"
                  f"{' NEEDS_OCR' if inv.get('needs_ocr') else ''}"
                  f"{' ERROR ' + inv['error'] if inv.get('error') else ''}")
    finally:
        w.close()
    print("\nDone:", totals, "->", args.out_dir)


if __name__ == "__main__":
    main()
