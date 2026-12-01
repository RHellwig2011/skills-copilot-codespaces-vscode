#!/usr/bin/env bash
# run_pipeline.sh — full collection run. Safe to re-run: every step resumes.
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
YEAR_NOW=$(date +%Y)
./setup_tools.sh
python3 crawl_bridgewater.py "$@"                       || echo "crawl step failed (see blocked_portals.csv)"
python3 scrape_elec_bridgewater.py --start-year 2015    || echo "ELEC step failed (see blocked_portals.csv)"
python3 fetch_nj_parcels.py --year $((YEAR_NOW-1)) "$YEAR_NOW" || echo "parcel step failed (see blocked_portals.csv)"
python3 parse_pdfs_to_csv.py
python3 build_inventory.py
