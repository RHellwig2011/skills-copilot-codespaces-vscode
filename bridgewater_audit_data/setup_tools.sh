#!/usr/bin/env bash
# setup_tools.sh — install Python deps and clone the two open-source tools into ../tools/.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TOOLS="$HERE/../tools"
mkdir -p "$TOOLS" "$HERE"/{bridgewater_pdfs,elec_campaign,nj_parcels,processed_csv}

python3 -m pip install -q playwright pandas pdfplumber beautifulsoup4 requests openpyxl xlrd tqdm zipfile-deflate64
# Only download a browser if no pre-installed Chromium exists.
[ -e /opt/pw-browsers/chromium ] || python3 -m playwright install chromium

[ -d "$TOOLS/campaign_finance/.git" ] || \
  git clone --depth 50 https://github.com/hderyke/state-level-campaign-finance.git "$TOOLS/campaign_finance"
[ -d "$TOOLS/nj_parcels/.git" ] || \
  git clone --depth 50 https://github.com/johnjreiser/NJParcelTools.git "$TOOLS/nj_parcels"

# NJParcelTools is Python 2. Port the two parser modules to Python 3 (idempotent).
cd "$TOOLS/nj_parcels"
sed -i -E \
  -e 's/^([[:space:]]*)print ([^(].*)$/\1print(\2)/' \
  -e 's/\.iteritems\(\)/.items()/g' \
  -e 's/except Exception, e:/except Exception as e:/' \
  TaxListParser.py SR1AParser.py
python3 -c "import sys; sys.path.insert(0, '.'); import TaxListParser, SR1AParser; print('NJParcelTools parsers import OK')"
echo "Tools ready in $TOOLS"
