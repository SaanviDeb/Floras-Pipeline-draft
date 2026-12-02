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
- `data/reported/`, `data/facilities/`, `data/activity/`, `data/peers/`, and `data/financials/` are
  header-only templates. Add real disclosures and facility data there to enable Tiers 1, 2, and 4.
- Spend figures in `suppliers.csv` are sample values.
