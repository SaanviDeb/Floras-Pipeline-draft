"""Tier 1: load and validate reported corporate emissions (data/reported/corporate_emissions.csv).

Real published data only. A row is used only if it has an LEI, the exact reporting year, Scope 1,
Scope 2 on the configured basis, revenue with currency from the same report, an https source_url,
and a source_page. Anything else is skipped with a logged reason. Nothing is substituted.

Enter emissions in tCO2e and revenue in full currency units. If the report prints "thousand tCO2e"
or "$ million", convert when entering and say so in `notes`.
"""
from __future__ import annotations

import csv
import logging
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

PATH = Path(__file__).resolve().parent.parent / "data" / "reported" / "corporate_emissions.csv"

FIELDS = [
    "lei", "entity_name", "reporting_year", "fiscal_year_end",
    "scope1_tco2e", "scope2_location_tco2e", "scope2_market_tco2e",
    "boundary", "assurance", "revenue", "revenue_currency",
    "source_doc", "source_url", "source_page", "retrieved_date", "notes",
]
SCOPE2_BASES = ("location", "market")


@dataclass(frozen=True)
class ReportedEmissions:
    lei: str
    entity_name: str
    reporting_year: int
    fiscal_year_end: str
    scope1_tco2e: float
    scope2_tco2e: float
    scope2_basis: str
    boundary: str
    assurance: str
    revenue: float
    revenue_currency: str
    source_doc: str
    source_url: str
    source_page: str

    @property
    def scope12_tco2e(self) -> float:
        return self.scope1_tco2e + self.scope2_tco2e


def _num(x: str | None) -> float | None:
    x = (x or "").replace(",", "").strip()
    return float(x) if x else None


def load_reported(year: int, scope2_basis: str = "location",
                  path: Path = PATH) -> dict[str, ReportedEmissions]:
    if scope2_basis not in SCOPE2_BASES:
        raise ValueError(f"scope2_basis must be one of {SCOPE2_BASES}, got {scope2_basis!r}")
    out: dict[str, ReportedEmissions] = {}
    path = Path(path)
    if not path.exists():
        log.warning("Reported emissions file not found: %s", path)
        return out

    with path.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        missing = set(FIELDS) - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"{path.name} missing columns: {sorted(missing)}")

        for line, row in enumerate(reader, start=2):
            row = {k: (v or "").strip() for k, v in row.items() if k}
            lei = row["lei"].upper()
            label = lei or row["entity_name"] or "?"

            def skip(why: str) -> None:
                log.warning("%s line %d (%s): %s; skipped", path.name, line, label, why)

            if not lei:
                skip("no LEI"); continue
            try:
                ry = int(row["reporting_year"])
            except ValueError:
                skip("bad reporting_year"); continue
            if ry != year:
                continue  # other years may be kept for reference; never used
            if not row["source_url"].startswith("https://"):
                skip("source_url missing or not https"); continue
            if not row["source_page"]:
                skip("source_page missing"); continue
            try:
                s1 = _num(row["scope1_tco2e"])
                s2 = _num(row[f"scope2_{scope2_basis}_tco2e"])
                rev = _num(row["revenue"])
            except ValueError as e:
                skip(f"non-numeric value ({e})"); continue
            if s1 is None:
                skip("scope1 missing"); continue
            if s2 is None:
                skip(f"scope2 {scope2_basis}-based missing (other basis is not substituted)"); continue
            if rev is None or not row["revenue_currency"]:
                skip("revenue or revenue_currency missing (needed as the attribution denominator)"); continue
            if s1 < 0 or s2 < 0 or rev <= 0:
                skip("negative or zero value"); continue
            if lei in out:
                skip("duplicate LEI for this year"); continue
            if rev < 1e6:
                log.warning("%s line %d (%s): revenue %s looks like it is in thousands or millions; "
                            "enter full units", path.name, line, label, row["revenue"])

            out[lei] = ReportedEmissions(
                lei=lei, entity_name=row["entity_name"], reporting_year=ry,
                fiscal_year_end=row["fiscal_year_end"],
                scope1_tco2e=s1, scope2_tco2e=s2, scope2_basis=scope2_basis,
                boundary=row["boundary"], assurance=row["assurance"],
                revenue=rev, revenue_currency=row["revenue_currency"].upper(),
                source_doc=row["source_doc"], source_url=row["source_url"],
                source_page=row["source_page"],
            )
    log.info("Loaded %d reported-emissions rows for %d (%s-based Scope 2)", len(out), year, scope2_basis)
    return out
