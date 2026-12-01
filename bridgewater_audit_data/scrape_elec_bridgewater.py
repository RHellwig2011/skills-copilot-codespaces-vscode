#!/usr/bin/env python3
"""
scrape_elec_bridgewater.py — NJ ELEC campaign finance for Bridgewater Twp / Somerset County.

Adapter around tools/campaign_finance (hderyke/state-level-campaign-finance).
That project's New Jersey scraper sweeps the whole state; this script reuses its
verified request builders for https://www.njelecefilesearch.com (the site's
server-side DataTables JSON API — the upstream author found Playwright is not
needed) and narrows the sweep to:

  * candidates whose ELEC location is Bridgewater Township or Somerset County
  * any candidate whose name matches --names (default: MOENCH — add council
    members' surnames as needed)
  * PACs / party committees whose name mentions Bridgewater or Somerset

Then it pulls every itemized contribution and expenditure for each match.

Writes ./elec_campaign/
    elec_entities.csv        matched candidates and committees (one row per cycle)
    elec_contributions.csv   itemized contributions
    elec_expenditures.csv    itemized expenditures
    elec_manifest.csv        one row per (entity, year, relation) request with row counts

Usage:
    python3 scrape_elec_bridgewater.py --start-year 2015
    python3 scrape_elec_bridgewater.py --names MOENCH KIRSH PEDROSO --start-year 2011
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import date

from _audit_common import ELEC_DIR, TOOLS_DIR, RateLimiter, ensure_dirs, log_block, now

PORTAL = "njelecefilesearch.com"
CF_ROOT = TOOLS_DIR / "campaign_finance"
if not (CF_ROOT / "src").exists():
    sys.exit(f"Missing {CF_ROOT} — run ./setup_tools.sh first.")
sys.path.insert(0, str(CF_ROOT))
from src.pipeline.scrapers import new_jersey as nj  # noqa: E402

LOCATION_TERMS = ("BRIDGEWATER", "SOMERSET")
DEFAULT_NAMES = ["MOENCH"]

ENTITY_COLS = ["eid", "entity_kind", "name", "location", "office_cmte", "party",
               "election_type", "election_year", "matched_on"]
MANIFEST_COLS = ["entity_name", "election_year", "relation", "row_count", "status", "fetched_at"]


def fetch_entities(session, limiter, kind: str, year: int, last_name: str = "") -> list[dict]:
    filters = nj._entity_filters(kind, year)
    if last_name:
        filters["LastName"] = last_name
    limiter.wait()
    return nj._fetch_all(session, nj.ENTITY_API, nj.REFERERS[kind], nj.ENTITY_COLUMNS, filters)


def to_entity(row: dict, kind: str, matched_on: str) -> dict:
    return {
        "eid": nj._eid_from(row), "entity_kind": kind,
        "name": nj._detag(nj._pick(row, "name")),
        "location": nj._detag(nj._pick(row, "location")),
        "office_cmte": nj._detag(nj._pick(row, "office_cmte")),
        "party": nj._detag(nj._pick(row, "party")),
        "election_type": nj._detag(nj._pick(row, "election_type")),
        "election_year": nj._pick(row, "election_year"),
        "matched_on": matched_on,
    }


def flatten(row: dict) -> dict:
    return {k: (nj._detag(v) if isinstance(v, str) else json.dumps(v) if isinstance(v, (dict, list)) else v)
            for k, v in row.items()}


def write_rows(path, rows: list[dict], lead: list[str]):
    keys = list(lead)
    for r in rows:
        for k in r:
            if k not in keys:
                keys.append(k)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, keys)
        w.writeheader()
        w.writerows(rows)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--start-year", type=int, default=2015)
    ap.add_argument("--end-year", type=int, default=date.today().year)
    ap.add_argument("--names", nargs="*", default=DEFAULT_NAMES,
                    help="candidate surnames to include regardless of location")
    ap.add_argument("--delay", type=float, default=1.5)
    ap.add_argument("--entities-only", action="store_true")
    args = ap.parse_args()
    ensure_dirs()
    limiter = RateLimiter(max(args.delay, 1.5))
    names = [n.upper() for n in args.names]

    try:
        session = nj._make_session()
    except Exception as e:
        log_block(PORTAL, nj.BASE, "network_denied", e)
        sys.exit(2)

    entities: dict[tuple, dict] = {}
    for year in range(args.start_year, args.end_year + 1):
        for kind in ("candidate", "pac"):
            try:
                rows = fetch_entities(session, limiter, kind, year)
            except Exception as e:
                msg = str(e)
                kind_blk = "network_denied" if "403" in msg or "Tunnel" in msg or "Proxy" in msg \
                    else "session_block_or_error"
                log_block(PORTAL, nj.ENTITY_API, kind_blk, f"{year} {kind}: {msg}")
                if kind_blk == "network_denied":
                    sys.exit(2)
                continue
            hits = 0
            for row in rows:
                ent = to_entity(row, kind, "")
                blob_loc = f"{ent['location']} {ent['office_cmte']}".upper()
                surname = ent["name"].split(",")[0].upper()
                if kind == "candidate" and any(t in blob_loc for t in LOCATION_TERMS):
                    ent["matched_on"] = "location"
                elif kind == "candidate" and any(n == surname or n in ent["name"].upper().split() for n in names):
                    ent["matched_on"] = "name"
                elif kind == "pac" and any(t in f"{ent['name']} {blob_loc}".upper() for t in LOCATION_TERMS):
                    ent["matched_on"] = "committee_name_or_location"
                else:
                    continue
                # The non-PAC-only=false listing returns candidates too; keep the
                # candidate-pass record so entity_kind / matched_on stay accurate.
                key = (ent["eid"], ent["name"], ent["election_year"], ent["election_type"])
                if key not in entities:
                    entities[key] = ent
                    hits += 1
            print(f"{year} {kind:<9} listed={len(rows):>5} matched={hits}")

    ents = sorted(entities.values(), key=lambda e: (e["election_year"], e["name"]))
    write_rows(ELEC_DIR / "elec_entities.csv", ents, ENTITY_COLS)
    print(f"\n{len(ents)} matching entity-cycles -> elec_entities.csv")
    if args.entities_only or not ents:
        return

    # ELEC scopes transactions by (EntityName, ElectionYear) — dedupe on that pair.
    targets = sorted({(e["name"], e["election_year"]) for e in ents if e["name"]})
    manifest, out = [], {"contributions": [], "expenditures": []}
    for i, (name, year) in enumerate(targets, 1):
        for relation, api, cols in (
                ("contributions", nj.CONTRIBUTION_API, nj.CONTRIBUTION_COLUMNS),
                ("expenditures", nj.EXPENSE_API, nj.EXPENSE_COLUMNS)):
            limiter.wait()
            try:
                rows = nj._fetch_all(session, api, nj.REFERERS[relation], cols,
                                     nj._transaction_filters(relation, name, year))
                status = "ok"
            except Exception as e:
                rows, status = [], f"error: {e}"[:200]
                log_block(PORTAL, api, "session_block_or_error", f"{name} {year}: {e}")
            for r in rows:
                out[relation].append({"entity_name": name, "election_year": year, **flatten(r)})
            manifest.append({"entity_name": name, "election_year": year, "relation": relation,
                             "row_count": len(rows), "status": status, "fetched_at": now()})
        print(f"[{i}/{len(targets)}] {name} {year}: "
              f"{manifest[-2]['row_count']} contributions, {manifest[-1]['row_count']} expenditures")

    write_rows(ELEC_DIR / "elec_contributions.csv", out["contributions"], ["entity_name", "election_year"])
    write_rows(ELEC_DIR / "elec_expenditures.csv", out["expenditures"], ["entity_name", "election_year"])
    write_rows(ELEC_DIR / "elec_manifest.csv", manifest, MANIFEST_COLS)
    print(f"\ncontributions={len(out['contributions'])} expenditures={len(out['expenditures'])} -> {ELEC_DIR}")


if __name__ == "__main__":
    main()
