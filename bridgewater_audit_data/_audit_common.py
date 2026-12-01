"""Shared helpers for the Bridgewater public-records pipeline."""
from __future__ import annotations

import csv
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent
TOOLS_DIR = REPO / "tools"
# AUDIT_DATA_ROOT redirects all output (used for dry runs against a test site).
DATA = Path(os.environ.get("AUDIT_DATA_ROOT") or ROOT)
PDF_DIR = DATA / "bridgewater_pdfs"
ELEC_DIR = DATA / "elec_campaign"
PARCEL_DIR = DATA / "nj_parcels"
CSV_DIR = DATA / "processed_csv"
BLOCK_LOG = DATA / "blocked_portals.csv"

# Honest, identifiable user agent for a public-records research crawler.
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/136.0.0.0 Safari/537.36 public-records-research-crawler"
)

BLOCK_COLS = ["logged_at", "portal", "url", "kind", "detail"]

CAPTCHA_MARKERS = (
    "captcha", "cf-challenge", "cf_chl_", "just a moment...", "attention required",
    "access denied", "request blocked", "are you a robot", "unusual traffic",
    "incapsula", "perimeterx", "px-captcha", "datadome", "akamai bot",
)


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ensure_dirs() -> None:
    for d in (PDF_DIR, ELEC_DIR, PARCEL_DIR, CSV_DIR):
        d.mkdir(parents=True, exist_ok=True)


def log_block(portal: str, url: str, kind: str, detail: str = "") -> None:
    """Record a CAPTCHA / session block / network denial for manual export."""
    new = not BLOCK_LOG.exists()
    with BLOCK_LOG.open("a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(BLOCK_COLS)
        w.writerow([now(), portal, url, kind, str(detail)[:500]])
    print(f"  [BLOCKED] {portal} {kind}: {url} {str(detail)[:120]}")


def looks_blocked(status: int | None, body: str = "") -> str | None:
    """Return a block kind if the response looks like a bot wall, else None."""
    if status in (401, 403):
        return f"http_{status}"
    if status == 429:
        return "rate_limited_429"
    head = body[:6000].lower()
    for m in CAPTCHA_MARKERS:
        if m in head:
            return f"captcha_or_bot_wall({m})"
    return None


class RateLimiter:
    """Guarantees at least `delay` seconds between consecutive requests."""

    def __init__(self, delay: float = 1.5):
        self.delay = delay
        self._last = 0.0

    def wait(self) -> None:
        gap = time.monotonic() - self._last
        if gap < self.delay:
            time.sleep(self.delay - gap)
        self._last = time.monotonic()


def proxy_server() -> str | None:
    return os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")


def safe_name(text: str, maxlen: int = 150) -> str:
    text = re.sub(r"[^\w.\-]+", "_", text, flags=re.UNICODE).strip("._")
    return text[:maxlen] or "file"


_MONTHS = ("january|february|march|april|may|june|july|august|september|october|"
           "november|december|jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec")
_DATE_PATTERNS = [
    (re.compile(r"(20\d{2}|19\d{2})[-_./](\d{1,2})[-_./](\d{1,2})"), "ymd"),
    (re.compile(r"(?<!\d)(\d{1,2})[-_./](\d{1,2})[-_./](20\d{2}|19\d{2})(?!\d)"), "mdy"),
    (re.compile(r"(?<!\d)(\d{1,2})[-_./](\d{1,2})[-_./](\d{2})(?!\d)"), "mdy2"),
    (re.compile(rf"({_MONTHS})\.?[\s_-]+(\d{{1,2}})(?:st|nd|rd|th)?,?[\s_-]+(20\d{{2}}|19\d{{2}})", re.I), "Mdy"),
    (re.compile(r"(?<!\d)(20\d{2})(\d{2})(\d{2})(?!\d)"), "ymd"),
    (re.compile(r"(?<!\d)(\d{2})(\d{2})(20\d{2})(?!\d)"), "mdy"),
]
_MONTH_NUM = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def guess_date(*texts: str) -> str:
    """Best-effort ISO date pulled from a link title or file name ('' if none)."""
    for text in texts:
        if not text:
            continue
        for rx, kind in _DATE_PATTERNS:
            m = rx.search(text)
            if not m:
                continue
            try:
                if kind == "ymd":
                    y, mo, d = int(m[1]), int(m[2]), int(m[3])
                elif kind == "mdy":
                    mo, d, y = int(m[1]), int(m[2]), int(m[3])
                elif kind == "mdy2":
                    mo, d, y = int(m[1]), int(m[2]), 2000 + int(m[3])
                else:
                    mo, d, y = _MONTH_NUM[m[1][:3].lower()], int(m[2]), int(m[3])
                return datetime(y, mo, d).strftime("%Y-%m-%d")
            except (ValueError, KeyError):
                continue
        m = re.search(r"(?<!\d)(20[0-3]\d|199\d)(?!\d)", text)
        if m:
            return m[1]
    return ""
