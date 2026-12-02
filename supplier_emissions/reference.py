from statistics import mean

from .common import fnum, read_csv


class ReferenceData:
    """Emission factors and economic reference series. All files are optional; lookups return None if absent."""

    def __init__(self, data_dir):
        f = data_dir / "factors"
        self.cpi = {int(r["year"]): float(r["index"]) for r in read_csv(f / "us_cpi.csv")}
        self.fx = {(int(r["year"]), r["currency"].upper()): float(r["units_per_usd"]) for r in read_csv(f / "fx.csv")}
        self.useeio = {r["naics"]: (float(r["kg_co2e_per_usd"]), int(r["base_year"])) for r in read_csv(f / "useeio.csv")}
        self.exio = {(r["region"].upper(), r["sector"]): (float(r["kg_co2e_per_eur"]), int(r["base_year"]))
                     for r in read_csv(f / "exiobase.csv")}
        self.isic_exio = {r["isic"]: r["sector"] for r in read_csv(f / "isic_exiobase_map.csv")}
        self.exio_region = {r["country"].upper(): r["region"].upper() for r in read_csv(f / "exiobase_country_region.csv")}
        self.grid = {r["country"].upper(): float(r["kg_co2e_per_kwh"]) for r in read_csv(f / "grid_intensity.csv")}
        self.defra = {r["key"]: float(r["kg_co2e_per_unit"]) for r in read_csv(f / "defra_desnz.csv")}
        self.rpe = {(r["naics"], (r.get("country") or "US").upper()): (float(r["rev_per_employee_usd"]), int(r["year"]))
                    for r in read_csv(f / "rev_per_employee.csv")}
        self.margins = {r["isic_division"].zfill(2): float(r["operating_margin"])
                        for r in read_csv(f / "margins_damodaran.csv") if fnum(r.get("operating_margin")) is not None}

    def deflate_usd(self, amount, from_year, to_year):
        """Convert nominal USD of `from_year` to USD of `to_year` using US CPI."""
        if from_year == to_year or from_year not in self.cpi or to_year not in self.cpi:
            return amount
        return amount * self.cpi[to_year] / self.cpi[from_year]

    def _rate(self, currency, year):
        if (year, currency) in self.fx:
            return self.fx[(year, currency)]
        years = sorted(y for y, c in self.fx if c == currency)
        return self.fx[(min(years, key=lambda y: abs(y - year)), currency)] if years else None

    def to_usd(self, amount, currency, year):
        c = (currency or "USD").upper()
        if c == "USD":
            return amount
        r = self._rate(c, year)
        return amount / r if r else None

    def usd_to(self, amount, currency, year):
        c = currency.upper()
        if c == "USD":
            return amount
        r = self._rate(c, year)
        return amount * r if r else None

    def useeio_factor(self, naics):
        if not naics:
            return None
        if naics in self.useeio:
            f, y = self.useeio[naics]
            return f, y, naics
        for n in range(len(naics) - 1, 1, -1):
            vals = [v for k, v in self.useeio.items() if k.startswith(naics[:n])]
            if vals:
                return mean(v[0] for v in vals), vals[0][1], naics[:n] + "*"
        return None

    def exio_factor(self, isic, country):
        if not isic:
            return None
        sector = next((self.isic_exio[isic[:n]] for n in (4, 3, 2) if isic[:n] in self.isic_exio), None)
        if not sector:
            return None
        region = (country or "").upper()
        if (region, sector) not in self.exio:
            region = self.exio_region.get(region, "WL")   # EXIOBASE rest-of-world fallback
        hit = self.exio.get((region, sector))
        return (hit[0], hit[1], f"{region}/{sector}") if hit else None

    def rev_per_employee(self, naics, country):
        if not naics:
            return None
        for ctry in ((country or "US").upper(), "US"):
            for n in range(len(naics), 1, -1):
                if (naics[:n], ctry) in self.rpe:
                    v, y = self.rpe[(naics[:n], ctry)]
                    return v, y, ctry
        return None