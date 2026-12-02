import argparse
import logging
from pathlib import Path

from .common import fnum, read_csv
from .config import Config
from .models import SupplierInput
from .pipeline import Pipeline


def load_suppliers(path) -> list[SupplierInput]:
    out = []
    for i, r in enumerate(read_csv(Path(path))):
        out.append(SupplierInput(
            isic_hint=(r.get("isic") or "").strip() or None,
            cik=(r.get("cik") or "").strip() or None,
            reporting_lei=(r.get("reporting_lei") or "").strip().upper() or None,
            supplier_id=r.get("supplier_id") or str(i), raw_name=r["name"].strip(),
            country=(r.get("country") or "").strip().upper() or None, address=r.get("address") or None,
            website=r.get("website") or None, client_spend=fnum(r.get("spend")),
            spend_currency=(r.get("currency") or "USD").upper(),
            spend_year=int(r["spend_year"]) if r.get("spend_year") else None,
            employees=int(fnum(r["employees"])) if fnum(r.get("employees")) else None))
    return out


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    p = argparse.ArgumentParser(prog="supplier_emissions")
    sub = p.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run")
    run.add_argument("suppliers_csv")
    run.add_argument("--out", default="supplier_emissions_results.csv")
    rc = sub.add_parser("recheck")
    rc.add_argument("--out", default="recheck_results.csv")
    args = p.parse_args()

    pipe = Pipeline(Config())
    results = pipe.run(load_suppliers(args.suppliers_csv)) if args.cmd == "run" else pipe.recheck()
    pipe.export_csv(results, args.out)
    resolved = sum(1 for r in results if r.entity)
    by_tier = {}
    for r in results:
        k = r.estimate.tier.value if r.estimate else "none"
        by_tier[k] = by_tier.get(k, 0) + 1
    print(f"{len(results)} suppliers | resolved {resolved} | by tier {by_tier} | -> {args.out}")


if __name__ == "__main__":
    main()