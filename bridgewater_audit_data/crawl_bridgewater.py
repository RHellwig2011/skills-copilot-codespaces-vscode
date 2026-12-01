#!/usr/bin/env python3
"""
crawl_bridgewater.py — polite Playwright crawler for Bridgewater Township, NJ.

Crawls https://www.bridgewaternj.gov, following only pages whose URL or link
text relates to Finance, Budgets, Audits, Council agendas/minutes, Resolutions,
Ordinances and the Planning/Zoning Boards, and downloads every unique PDF and
spreadsheet it finds into ./bridgewater_pdfs/.

  * >= 1.5 s between every request (pages and downloads share one limiter)
  * honours robots.txt
  * resumable: re-running skips URLs already in download_manifest.csv
  * CAPTCHA / 403 / 429 responses are written to blocked_portals.csv

Usage:
    python3 crawl_bridgewater.py                     # full crawl
    python3 crawl_bridgewater.py --max-pages 50      # quick sample
    python3 crawl_bridgewater.py --start-url http://127.0.0.1:8000/  # test site
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import re
import sys
import time
import urllib.robotparser
from collections import deque
from pathlib import Path
from urllib.parse import urljoin, urlparse, urldefrag, unquote

from playwright.sync_api import sync_playwright, Error as PWError

from _audit_common import (PDF_DIR, USER_AGENT, RateLimiter, ensure_dirs, guess_date,
                           log_block, looks_blocked, now, proxy_server, safe_name)

START_URL = "https://www.bridgewaternj.gov/"
PORTAL = "bridgewaternj.gov"
MANIFEST = PDF_DIR / "download_manifest.csv"
MANIFEST_COLS = ["filename", "source_url", "found_on_page", "title", "date",
                 "category", "content_type", "bytes", "sha256", "last_modified",
                 "downloaded_at"]

DOC_EXTS = (".pdf", ".xls", ".xlsx", ".xlsm", ".csv", ".ods")
# CMS "document handler" URLs that serve files without an extension.
DOC_URL_HINTS = re.compile(
    r"(documentcenter/view|showpublisheddocument|showdocument|/viewfile/|"
    r"/download/|wpdmdl=|/files/|fileticket=|/agendacenter/viewfile|"
    r"getfile|downloadfile|attachment|/\d+-[^/?#]+/file(?:\?|$))", re.I)
# Bridgewater runs Joomla + DOCman: the whole library lives under these paths,
# folders are plain links and every document is served at ".../<id>-<slug>/file".
LIBRARY_PATHS = re.compile(
    r"^/(government/(documents|forms|landuse|news|mayor)|documents|"
    r"departments/(administrator|assessor|clerk|tax|planning|zoning-department|engineering|"
    r"economic|code-enforcement))(/|$)", re.I)
DOC_DETAIL = re.compile(r"^/government/(documents|forms)/.*/\d+-[^/]+/?$", re.I)
GENERIC_TITLE = re.compile(r"^(download|view|open|file|pdf|click here|here|read more)?$", re.I)
DOC_TYPES = {
    "application/pdf": ".pdf",
    "application/vnd.ms-excel": ".xls",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "application/vnd.ms-excel.sheet.macroenabled.12": ".xlsm",
    "text/csv": ".csv",
    "application/vnd.oasis.opendocument.spreadsheet": ".ods",
}

# category -> keywords matched against URL + link text
CATEGORIES = {
    "finance":     ["finance", "financial", "cfo", "treasur", "tax-collector", "purchasing",
                    "bid", "rfp", "procurement", "debt", "bond"],
    "budget":      ["budget"],
    "audit":       ["audit", "annual-financial", "annual financial", "afs", "acfr", "cafr",
                    "debt statement", "user-friendly"],
    "bills":       ["bill list", "bills list", "bill-list", "bills-list", "check register",
                    "claims"],
    "council":     ["council", "agenda", "minutes", "meeting", "governing"],
    "resolution":  ["resolution"],
    "ordinance":   ["ordinance", "code"],
    "planning":    ["planning", "master plan", "master-plan", "redevelop"],
    "zoning":      ["zoning", "board of adjustment", "board-of-adjustment", "variance"],
    "clerk":       ["clerk", "opra", "public-records", "public records", "contracts",
                    "archive", "document", "legal notice", "legal-notice"],
}
ALL_KEYWORDS = [k for kws in CATEGORIES.values() for k in kws]
SKIP_URL = re.compile(
    r"(mailto:|tel:|javascript:|/login|/signin|/wp-admin|/wp-json|/feed|/cart|/calendar/|"
    r"/government/documents/file$|[?&](format|tmpl|print|layout)=|"
    r"\.(jpg|jpeg|png|gif|svg|webp|ico|css|js|mp3|mp4|mov|zip|ics)(\?|$)|"
    r"facebook\.com|twitter\.com|x\.com|instagram\.com|youtube\.com|linkedin\.com)", re.I)


def categorize(*texts: str) -> str:
    blob = " ".join(t for t in texts if t).lower().replace("_", "-")
    blob_sp = blob.replace("-", " ")
    for cat in ("bills", "audit", "budget", "resolution", "ordinance", "zoning",
                "planning", "council", "finance", "clerk"):
        for kw in CATEGORIES[cat]:
            if kw in blob or kw in blob_sp:
                return cat
    return ""


def relevant(url: str, text: str) -> bool:
    blob = (unquote(url) + " " + (text or "")).lower()
    blob_sp = blob.replace("-", " ").replace("_", " ")
    return any(k in blob or k in blob_sp for k in ALL_KEYWORDS)


def is_doc_url(url: str) -> bool:
    path = urlparse(url).path.lower()
    return path.endswith(DOC_EXTS) or bool(DOC_URL_HINTS.search(url))


def norm(url: str) -> str:
    url = urldefrag(url)[0].strip()
    return url[:-1] if url.endswith("/") and urlparse(url).path != "/" else url


class Crawler:
    def __init__(self, args):
        self.args = args
        self.start = args.start_url
        self.host = urlparse(self.start).netloc.lower()
        self.hosts = {self.host, self.host.removeprefix("www."), "www." + self.host.removeprefix("www.")}
        self.hosts |= {h.lower() for h in args.extra_hosts}
        self.limiter = RateLimiter(args.delay)
        self.queue: deque[tuple[str, int, str]] = deque()
        self.seen_pages: set[str] = set()
        self.seen_docs: set[str] = set()
        self.hashes: dict[str, str] = {}
        self.stats = {"pages": 0, "downloaded": 0, "duplicates": 0, "errors": 0,
                      "blocked": 0, "robots_skipped": 0}
        self.robots = urllib.robotparser.RobotFileParser()
        self.robots_loaded = False
        self.held = 0
        ensure_dirs()
        self._load_manifest()

    # ---------------------------------------------------------------- manifest
    def _load_manifest(self):
        if not MANIFEST.exists():
            with MANIFEST.open("w", newline="", encoding="utf-8") as f:
                csv.writer(f).writerow(MANIFEST_COLS)
            return
        with MANIFEST.open(newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                self.seen_docs.add(norm(row["source_url"]))
                if row.get("sha256"):
                    self.hashes[row["sha256"]] = row["filename"]
        print(f"Resuming: {len(self.seen_docs)} documents already in manifest")

    def _record(self, row: dict):
        with MANIFEST.open("a", newline="", encoding="utf-8") as f:
            csv.DictWriter(f, MANIFEST_COLS).writerow(row)

    # ---------------------------------------------------------------- robots
    def _load_robots(self, request):
        url = urljoin(self.start, "/robots.txt")
        self.limiter.wait()
        try:
            r = request.get(url, timeout=30000)
            if r.ok and "user-agent" in r.text().lower() and "<html" not in r.text().lower():
                self.robots.parse(r.text().splitlines())
                self.robots_loaded = True
                print(f"robots.txt loaded ({len(r.text())} bytes)")
                for line in r.text().splitlines():
                    if line.lower().startswith("sitemap:"):
                        self._load_sitemap(request, line.split(":", 1)[1].strip())
            else:
                print(f"robots.txt: HTTP {r.status} (treating as allow-all)")
        except PWError as e:
            print(f"robots.txt unavailable: {str(e)[:100]}")
        for guess in ("/sitemap.xml", "/sitemap_index.xml", "/wp-sitemap.xml"):
            self._load_sitemap(request, urljoin(self.start, guess))

    def _load_sitemap(self, request, url: str, depth: int = 0):
        if depth > 2 or url in self.seen_pages:
            return
        self.seen_pages.add(url)
        self.limiter.wait()
        try:
            r = request.get(url, timeout=30000)
            if not r.ok:
                return
            locs = re.findall(r"<loc>\s*(?:<!\[CDATA\[)?([^<\]]+)", r.text())
        except PWError:
            return
        added = 0
        for loc in locs:
            loc = loc.strip()
            if loc.lower().endswith(".xml") or "sitemap" in loc.lower():
                self._load_sitemap(request, loc, depth + 1)
            elif is_doc_url(loc) and urlparse(loc).path.lower().endswith(DOC_EXTS):
                self._doc_candidates.append((loc, "", url))
                added += 1
            elif relevant(loc, ""):
                self._enqueue(loc, 1, url)
                added += 1
        if added:
            print(f"sitemap {url}: queued {added} relevant URLs")

    def allowed(self, url: str) -> bool:
        if not self.robots_loaded or self.args.ignore_robots:
            return True
        ok = self.robots.can_fetch(USER_AGENT, url) and self.robots.can_fetch("*", url)
        if not ok:
            self.stats["robots_skipped"] += 1
        return ok

    # ---------------------------------------------------------------- queue
    def canon(self, url: str) -> str:
        """Normalise and fold www / bare-host variants onto the start host."""
        url = norm(url)
        u = urlparse(url)
        if u.netloc.lower() in self.hosts and u.netloc.lower() != self.host:
            url = u._replace(netloc=self.host, scheme=urlparse(self.start).scheme).geturl()
        return url

    def _enqueue(self, url: str, depth: int, parent: str):
        url = self.canon(url)
        if url in self.seen_pages or SKIP_URL.search(url):
            return
        if urlparse(url).netloc.lower() not in self.hosts:
            return
        if depth > self.args.max_depth or DOC_DETAIL.match(urlparse(url).path):
            return
        self.seen_pages.add(url)
        self.queue.append((url, depth, parent))

    # ---------------------------------------------------------------- download
    def download(self, request, url: str, title: str, page_url: str):
        url = self.canon(url)
        if url in self.seen_docs or SKIP_URL.search(url):
            return
        self.seen_docs.add(url)
        if self.args.max_files and self.stats["downloaded"] >= self.args.max_files:
            return
        if urlparse(url).netloc.lower() in self.hosts and not self.allowed(url):
            return
        r, e = None, None
        for attempt in range(3):            # dropped connections are retried, politely
            self.limiter.wait()
            try:
                r = request.get(url, timeout=180000, headers={"Referer": page_url})
                break
            except PWError as exc:
                e = exc
                time.sleep(5 * (attempt + 1))
        if r is None:
            self.stats["errors"] += 1
            kind = "network_denied" if "403" in str(e) or "tunnel" in str(e).lower() else "download_error"
            log_block(urlparse(url).netloc, url, kind, str(e).splitlines()[0])
            return
        ctype = r.headers.get("content-type", "").split(";")[0].strip().lower()
        if not r.ok:
            kind = looks_blocked(r.status) or f"http_{r.status}"
            if kind.startswith(("http_401", "http_403", "rate", "captcha")):
                self.stats["blocked"] += 1
                log_block(urlparse(url).netloc, url, kind, f"linked from {page_url}")
            else:
                self.stats["errors"] += 1
            return
        body = r.body()
        path_ext = Path(urlparse(url).path).suffix.lower()
        ext = DOC_TYPES.get(ctype) or (path_ext if path_ext in DOC_EXTS else "")
        if body[:5] == b"%PDF-":
            ext = ".pdf"
        if not ext:
            if "html" in ctype:
                kind = looks_blocked(r.status, body[:6000].decode("utf-8", "ignore"))
                if kind:
                    self.stats["blocked"] += 1
                    log_block(urlparse(url).netloc, url, kind, f"linked from {page_url}")
                else:  # an HTML landing page, not a file: crawl it instead
                    self.seen_docs.discard(url)
                    self._enqueue(url, 1, page_url)
            return
        sha = hashlib.sha256(body).hexdigest()
        if sha in self.hashes:
            self.stats["duplicates"] += 1
            return
        cd = r.headers.get("content-disposition", "")
        m = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)", cd, re.I)
        base = unquote(m[1]) if m else unquote(Path(urlparse(url).path).name) or title
        stem = safe_name(Path(base).stem or title or "document")
        fname = f"{stem}{ext}"
        if (PDF_DIR / fname).exists():
            fname = f"{stem}__{sha[:8]}{ext}"
        (PDF_DIR / fname).write_bytes(body)
        self.hashes[sha] = fname
        title = re.sub(r"\s+", " ", title or "").strip()
        if GENERIC_TITLE.match(title):      # DOCman buttons say "Download": use the slug
            m2 = re.search(r"/\d+-([^/]+)/file", urlparse(url).path)
            title = (m2[1].replace("-", " ") if m2 else Path(base).stem.replace("_", " ")).strip()
        self._record({
            "filename": fname, "source_url": url, "found_on_page": page_url,
            "title": title or stem.replace("_", " "),
            "date": guess_date(title, base, unquote(url)),
            "category": categorize(title, url, page_url),
            "content_type": ctype, "bytes": len(body), "sha256": sha,
            "last_modified": r.headers.get("last-modified", ""),
            "downloaded_at": now(),
        })
        self.stats["downloaded"] += 1
        print(f"  [{self.stats['downloaded']:>5}] {fname}  ({len(body)//1024} KB)")

    @staticmethod
    def _clear_check(page):
        for _ in range(10):
            try:
                if "moment" not in page.title().lower():
                    return
            except PWError:
                pass
            page.wait_for_timeout(3000)

    # ---------------------------------------------------------------- crawl
    def run(self):
        ensure_dirs()
        self._doc_candidates: list[tuple[str, str, str]] = []
        launch = {"headless": True}
        chrome = Path("/opt/pw-browsers/chromium")
        if chrome.exists() and self.args.system_chromium:
            launch["executable_path"] = str(chrome)
            launch["args"] = ["--no-sandbox"]
        proxy = proxy_server()
        if proxy and self.host.split(":")[0] not in ("127.0.0.1", "localhost"):
            launch["proxy"] = {"server": proxy}
        with sync_playwright() as pw:
            browser = pw.chromium.launch(**launch)
            ctx = browser.new_context(user_agent=USER_AGENT, accept_downloads=False)
            ctx.route(re.compile(r"\.(png|jpe?g|gif|svg|webp|woff2?|ttf|mp4|css)(\?|$)", re.I),
                      lambda route: route.abort())
            page = ctx.new_page()
            request = ctx.request
            # Visit the start page first so the session passes the host's automatic
            # browser check before robots.txt and the sitemaps are requested.
            self.limiter.wait()
            try:
                page.goto(self.start, wait_until="domcontentloaded", timeout=45000)
                self._clear_check(page)
            except PWError:
                pass
            self._load_robots(request)
            self.seen_pages.add(norm(self.start))
            self.queue.appendleft((norm(self.start), 0, ""))
            for url, title, src in self._doc_candidates:
                self.download(request, url, title, src)

            while self.queue and self.stats["pages"] < self.args.max_pages:
                url, depth, parent = self.queue.popleft()
                if not self.allowed(url):
                    continue
                self.limiter.wait()
                try:
                    resp = page.goto(url, wait_until="domcontentloaded", timeout=45000)
                except PWError as e:
                    msg = str(e).splitlines()[0]
                    if "Download is starting" in msg or "net::ERR_ABORTED" in msg:
                        self.download(request, url, "", parent)  # URL was a file
                        continue
                    self.stats["errors"] += 1
                    kind = "network_denied" if "TUNNEL" in msg or "PROXY" in msg else "page_error"
                    log_block(PORTAL, url, kind, msg)
                    if depth == 0:
                        print("Start page unreachable — aborting crawl.")
                        break
                    continue
                self.stats["pages"] += 1
                status = resp.status if resp else None
                ctype = (resp.headers.get("content-type", "") if resp else "").lower()
                if ctype.startswith("application/pdf"):
                    self.download(request, url, "", parent)
                    continue
                try:
                    page.wait_for_load_state("networkidle", timeout=4000)
                except PWError:
                    pass
                # The host shows an automatic "One moment, please..." browser check that
                # reloads itself; give it time to finish like any visitor's browser would.
                self._clear_check(page)
                html = page.content()
                if "one moment, please" in html[:3000].lower():
                    # The host is holding this session on its wait page. Back off for a
                    # minute and try the page once more; if several pages in a row stay
                    # held, stop and report it rather than push against the block.
                    print(f"  wait page held on {url} — backing off 60 s")
                    page.wait_for_timeout(60000)
                    try:
                        resp = page.goto(url, wait_until="domcontentloaded", timeout=45000)
                        self._clear_check(page)
                        html = page.content()
                        status = resp.status if resp else status
                    except PWError:
                        pass
                if "one moment, please" in html[:3000].lower():
                    self.stats["blocked"] += 1
                    self.held += 1
                    log_block(PORTAL, url, "browser_check_not_cleared", f"HTTP {status}")
                    if depth == 0 or self.held >= 3:
                        print("Session held on the host's browser check — stopping crawl.")
                        break
                    continue
                self.held = 0
                kind = looks_blocked(status, html if status and status >= 400 or len(html) < 20000 else "")
                if kind:
                    self.stats["blocked"] += 1
                    log_block(PORTAL, url, kind, f"HTTP {status}")
                    if depth == 0:
                        print("Start page is blocked — aborting crawl.")
                        break
                    continue
                if status and status >= 400:
                    self.stats["errors"] += 1
                    continue
                links = page.eval_on_selector_all(
                    "a[href], iframe[src], embed[src], object[data]",
                    """els => els.map(e => ({
                        href: e.href || e.src || e.data || '',
                        text: (e.innerText || e.getAttribute('title') ||
                               e.getAttribute('aria-label') || '').trim().slice(0, 300)}))""")
                ndocs = 0
                for link in links:
                    href, text = link.get("href") or "", link.get("text") or ""
                    if not href.startswith("http"):
                        continue
                    if is_doc_url(href):
                        ndocs += 1
                        self.download(request, href, text, url)
                    elif relevant(href, text) or LIBRARY_PATHS.match(urlparse(href).path):
                        self._enqueue(href, depth + 1, url)
                    # children of an already-relevant page (e.g. year archives)
                    elif relevant(url, "") and depth < self.args.max_depth:
                        if re.search(r"(20\d{2}|19\d{2}|page[=/]\d+|archive)", href, re.I):
                            self._enqueue(href, depth + 1, url)
                print(f"[page {self.stats['pages']:>4} d{depth}] {url}  links={len(links)} docs={ndocs} "
                      f"queue={len(self.queue)}")
            browser.close()
        print("\nCrawl finished:", self.stats)
        print(f"Manifest: {MANIFEST}")
        return self.stats


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--start-url", default=START_URL)
    ap.add_argument("--delay", type=float, default=1.5, help="seconds between requests (min 1.5)")
    ap.add_argument("--max-pages", type=int, default=3000)
    ap.add_argument("--max-files", type=int, default=0, help="0 = unlimited")
    ap.add_argument("--max-depth", type=int, default=8)
    ap.add_argument("--extra-hosts", nargs="*", default=[],
                    help="additional hosts whose pages may be crawled (e.g. a document portal)")
    ap.add_argument("--ignore-robots", action="store_true")
    ap.add_argument("--no-system-chromium", dest="system_chromium", action="store_false",
                    help="use Playwright's own browser instead of /opt/pw-browsers/chromium")
    args = ap.parse_args()
    if urlparse(args.start_url).netloc.split(":")[0] not in ("127.0.0.1", "localhost"):
        args.delay = max(args.delay, 1.5)
    stats = Crawler(args).run()
    sys.exit(0 if stats["pages"] else 2)


if __name__ == "__main__":
    main()
