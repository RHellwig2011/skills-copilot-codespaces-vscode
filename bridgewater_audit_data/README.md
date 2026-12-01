# Bridgewater Township, NJ — public records harvesting pipeline

Collects publicly available financial, campaign-finance and property records for
Bridgewater Township (Somerset County, NJ) into searchable CSVs.

```
./run_pipeline.sh          # setup + all steps; every step is resumable
```

| Step | Script | Source | Output |
|---|---|---|---|
| tools | `setup_tools.sh` | clones `hderyke/state-level-campaign-finance` and `johnjreiser/NJParcelTools` into `../tools/`, ports the parcel parsers to Python 3 | `../tools/` |
| crawl | `crawl_bridgewater.py` | `www.bridgewaternj.gov` (finance, budgets, audits, council agendas/minutes, resolutions, ordinances, planning/zoning) | `bridgewater_pdfs/` + `download_manifest.csv` |
| ELEC | `scrape_elec_bridgewater.py` | `www.njelecefilesearch.com` JSON API, filtered to Bridgewater / Somerset / named officials | `elec_campaign/*.csv` |
| parcels | `fetch_nj_parcels.py` | NJ Division of Taxation statewide MOD-IV + SR1A zips (statdata.shtml), filtered to municipality 1806 | `nj_parcels/*.csv` |
| parse | `parse_pdfs_to_csv.py` | everything in `bridgewater_pdfs/` | `processed_csv/*.csv` |
| report | `build_inventory.py` | all of the above | `INVENTORY.md` |

Notes

* All collectors wait at least 1.5 s between requests; the crawler honours `robots.txt`.
* CAPTCHAs, 403/429 responses and network denials are appended to `blocked_portals.csv`
  so those sources can be exported by hand.
* The upstream NJ ELEC scraper uses the site's JSON API with `requests`, not Playwright;
  `scrape_elec_bridgewater.py` reuses its request builders rather than re-implementing them.
* `--names` on the ELEC script defaults to `MOENCH`; council members are picked up by the
  Bridgewater location match, and extra surnames can be added explicitly.
* Scanned PDFs with no text layer are flagged `needs_ocr=True` in `pdf_inventory.csv`.
* Bill-list extraction is heuristic: check `raw_line` in `bills_list_items.csv` before
  relying on a parsed vendor/amount.
* Required outbound hosts: `www.bridgewaternj.gov`, `www.njelecefilesearch.com`,
  `www.nj.gov`.
* bridgewaternj.gov is Joomla + DOCman: documents live under `/government/documents/` and are
  served at `.../<id>-<slug>/file`. The host shows an automatic "One moment, please..." browser
  check that clears by itself in the headless browser; the crawler waits for it.
* The State redacts owner, grantor and grantee names in the public MOD-IV and SR1A files.
