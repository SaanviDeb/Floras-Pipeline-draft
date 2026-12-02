"""Build data/factors/useeio.csv from EPA Supply Chain GHG Emission Factors v1.0 (DOI 10.23719/1517769).
usage: python scripts/build_useeio.py [sheet]   (default 2016_Detail_Commodity)"""
import csv, re, sys
from collections import defaultdict
from openpyxl import load_workbook

SRC = "data/raw/SupplyChainEmissionFactorsforUSIndustriesCommodities.xlsx"
SHEET = sys.argv[1] if len(sys.argv) > 1 else "2016_Detail_Commodity"
GWP = {"carbon dioxide": 1, "methane": 25, "nitrous oxide": 298, "other GHGs": 1}   # IPCC AR4, as in source
FACTOR_COL = "Supply Chain Emission Factors with Margins"

rows = list(load_workbook(SRC, read_only=True)[SHEET].iter_rows(values_only=True))
hdr = {name: i for i, name in enumerate(rows[0]) if name}
si, ui, fi = hdr["Substance"], hdr["Unit"], hdr[FACTOR_COL]

total, names, gases, units = defaultdict(float), {}, defaultdict(set), set()
for r in rows[1:]:
    if not r[0]:
        continue
    code, gas = str(r[0]).strip(), r[si]
    if gas not in GWP:
        sys.exit(f"unexpected substance {gas!r} for {code}")
    if r[fi] is None:
        sys.exit(f"missing factor for {code} / {gas}")
    total[code] += float(r[fi]) * GWP[gas]
    names[code], units = r[1], units | {r[ui]}
    gases[code].add(gas)

incomplete = [c for c, g in gases.items() if g != set(GWP)]
if incomplete:
    sys.exit(f"codes missing gas rows: {incomplete[:10]}")
years = {m.group(1) for u in units for m in [re.search(r"(\d{4}) USD", u)] if m}
if len(years) != 1 or not all("purchaser price" in u for u in units):
    sys.exit(f"unexpected units: {units}")
base_year = int(years.pop())

with open("data/factors/useeio.csv", "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["bea_code", "name", "kg_co2e_per_usd", "base_year", "source"])
    for code in sorted(total):
        w.writerow([code, names[code], round(total[code], 4), base_year,
                    f"EPA Supply Chain GHG EF v1.0 (DOI 10.23719/1517769), {SHEET}, with margins, AR4 GWP"])

with open("data/crosswalks/naics2017_bea2012.csv", newline="") as f:
    cw = list(csv.DictReader(f))
missing = [x["bea_code"] for x in cw if x["bea_code"] not in total]
if missing:
    sys.exit(f"crosswalk codes not in {SHEET}: {missing}")
print(f"{len(total)} sectors written, base year {base_year} USD ({SHEET})")
for x in cw:
    print(f"  NAICS {x['naics']} -> {x['bea_code']}: {total[x['bea_code']]:.3f} kg CO2e / {base_year} USD")
