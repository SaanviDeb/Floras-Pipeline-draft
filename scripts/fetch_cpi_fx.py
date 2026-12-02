import csv, io, urllib.request
from collections import defaultdict
from pathlib import Path

OUT = Path("data/factors")
FIRST, LAST = 2015, 2025
# FRED series -> (currency, quoted as USD per unit?)
FX = {"AEXUSEU": ("EUR", True), "AEXUSUK": ("GBP", True), "AEXNOUS": ("NOK", False),
      "AEXCAUS": ("CAD", False), "AEXSZUS": ("CHF", False)}

def fred(series):
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}"
    req = urllib.request.Request(url, headers={"User-Agent": "floras-pipeline"})
    rows = list(csv.reader(io.StringIO(urllib.request.urlopen(req, timeout=30).read().decode())))[1:]
    return [(d, float(v)) for d, v in rows if v not in ("", ".")]

monthly = defaultdict(list)
for d, v in fred("CPIAUCNS"):
    monthly[int(d[:4])].append(v)
with open(OUT / "us_cpi.csv", "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["year", "index", "source"])
    for y in range(FIRST, LAST + 1):
        n_m = len(monthly[y])
        if n_m == 12:
            w.writerow([y, round(sum(monthly[y]) / 12, 3), "BLS CPI-U NSA via FRED CPIAUCNS, annual mean"])
        elif n_m >= 11:
            w.writerow([y, round(sum(monthly[y]) / n_m, 3),
                        f"BLS CPI-U NSA via FRED CPIAUCNS, mean of {n_m} published months (gap in BLS series)"])
            print(f"NOTE: CPI {y} averaged over {n_m} months")
        else:
            print(f"WARNING: CPI {y} incomplete ({len(monthly[y])} months), skipped")

n = 0
with open(OUT / "fx.csv", "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["year", "currency", "units_per_usd", "source"])
    for sid, (ccy, usd_per_unit) in FX.items():
        for d, v in fred(sid):
            y = int(d[:4])
            if FIRST <= y <= LAST:
                w.writerow([y, ccy, round(1 / v if usd_per_unit else v, 6), f"Fed G.5A via FRED {sid}"])
                n += 1
print(f"done: {n} FX rows")
