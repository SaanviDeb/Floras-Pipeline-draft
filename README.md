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
- `data/factors/` contains ILLUSTRATIVE placeholder emission factors. tCO2e figures are NOT reportable
  until `useeio.csv` and `exiobase.csv` are replaced with the real EPA USEEIO and EXIOBASE data.
- `data/reported/`, `data/peers/`, and `data/financials/filed_accounts.csv` are header-only templates.
- Tier 1 facility (EPA GHGRP, EU ETS, Canada GHGRP), Tier 2 activity, and bill-of-lading files are not
  included; the pipeline skips those tiers when the files are absent. Required columns are defined in
  `estimation.py` and `attribution.py`.
- `data/factors/us_cpi.csv` (BLS CPI-U NSA via FRED, annual mean; 2025 averages the 11 published months
  because October 2025 was not collected) and `data/factors/fx.csv` (Federal Reserve G.5A annual averages)
  are real. Regenerate with `python scripts/fetch_cpi_fx.py`.
- Spend figures in `suppliers.csv` are sample values.
