# Floras-Pipeline-draft

Supplier emissions estimation pipeline: resolves suppliers to legal entities (GLEIF, SEC EDGAR),
classifies them by industry (ISIC/NAICS/NACE), and estimates emissions using a tiered hierarchy
(T1 reported -> T2 activity-based -> T3 revenue x EEIO factor -> T4 peer median), with spend
attribution and confidence scoring.

## Run
    pip install -r requirements.txt
    export SEC_USER_AGENT="Your Name you@example.com"
    python -m supplier_emissions run suppliers.csv --out results.csv

## Data status
- Entity matches, LEIs, CIKs, and SEC revenues come from live APIs and are real.
- `data/factors/useeio.csv` is real: EPA Supply Chain GHG Emission Factors v1.0 (DOI 10.23719/1517769),
  2016_Detail_Commodity, with margins, kg CO2e per 2018 USD, AR4 GWPs. Built by `scripts/build_useeio.py`
  from `data/raw/`. USEEIO is applied only to suppliers whose resolved entity has a US country, which for
  SEC-matched entities is the SEC business address (so Bermuda-incorporated Nabors, headquartered in
  Houston, and Weatherford's US subsidiary get the US factor). `exiobase.csv` is not
  yet built, so non-US suppliers are unestimated.
- Tier 1 reads `data/reported/corporate_emissions.csv`: published Scope 1+2 for the exact reporting year,
  keyed on LEI, with revenue, source URL, and page from the same report. Rows missing any of these are
  skipped. Scope 2 basis is set by `SE_SCOPE2_BASIS` (default location) and is never substituted.
- Client spend in `suppliers.csv` is SAMPLE data; attributed tCO2e is not reportable.
- `data/reported/`, `data/peers/`, and `data/financials/filed_accounts.csv` are header-only templates.
- Tier 1 facility (EPA GHGRP, EU ETS, Canada GHGRP), Tier 2 activity, and bill-of-lading files are not
  included; the pipeline skips those tiers when the files are absent. Required columns are defined in
  `estimation.py` and `attribution.py`.
- `data/factors/us_cpi.csv` (BLS CPI-U NSA via FRED, annual mean; 2025 averages the 11 published months
  because October 2025 was not collected) and `data/factors/fx.csv` (Federal Reserve G.5A annual averages)
  are real. Regenerate with `python scripts/fetch_cpi_fx.py`.
- Spend figures in `suppliers.csv` are sample values.
