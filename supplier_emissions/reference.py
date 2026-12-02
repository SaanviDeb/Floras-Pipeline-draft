import logging

from .common import read_csv

log = logging.getLogger(__name__)


class ReferenceData:
    """Published reference data only. Every lookup returns None when data is missing:
    nothing is defaulted, interpolated, prefix-averaged, or borrowed from another year."""

    def __init__(self, data_dir):
        f, cw = data_dir / "factors", data_dir / "crosswalks"
        self.cpi = {int(r["year"]): float(r["index"]) for r in read_csv(f / "us_cpi.csv")}
        self.fx = {(int(r["year"]), r["currency"].upper()): float(r["units_per_usd"]) for r in read_csv(f / "fx.csv")}
        self.useeio = {r["bea_code"]: (float(r["kg_co2e_per_usd"]), int(r["base_year"]))
                       for r in read_csv(f / "useeio.csv")}
        self.naics_bea = {r["naics"]: r["bea_code"] for r in read_csv(cw / "naics2017_bea2012.csv")}
        self.exio = {(r["region"].upper(), r["sector"]): (float(r["kg_co2e_per_eur"]), int(r["base_year"]))
                     for r in read_csv(f / "exiobase.csv")}
        self.isic_exio = {r["isic"]: r["sector"] for r in read_csv(f / "isic_exiobase_map.csv")}
        self.exio_region = {r["country"].upper(): r["region"].upper()
                            for r in read_csv(f / "exiobase_country_region.csv")}
        self._warned = set()
        if not self.useeio:
            self._warn("useeio.csv missing or empty: no US sector factors available")
        if not self.exio:
            self._warn("exiobase.csv missing or empty: no non-US sector factors available")

    def _warn(self, msg):
        if msg not in self._warned:
            self._warned.add(msg)
            log.warning(msg)

    def deflate_usd(self, amount, from_year, to_year):
        """Convert nominal USD of `from_year` to USD of `to_year` using US CPI-U. None if either year is missing."""
        if from_year == to_year:
            return amount
        if from_year not in self.cpi or to_year not in self.cpi:
            self._warn(f"No CPI for {from_year} or {to_year}: value not converted")
            return None
        return amount * self.cpi[to_year] / self.cpi[from_year]

    def _rate(self, currency, year):
        r = self.fx.get((year, currency))
        if r is None:
            self._warn(f"No {currency} FX rate for {year}: value not converted")
        return r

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
        """Exact concordance lookup: NAICS 2017 -> BEA 2012 detail code -> EPA factor."""
        if not naics:
            return None
        bea = self.naics_bea.get(naics) or (naics if naics in self.useeio else None)
        if not bea or bea not in self.useeio:
            self._warn(f"No USEEIO factor mapped for NAICS {naics}: add it to data/crosswalks/naics2017_bea2012.csv")
            return None
        f, y = self.useeio[bea]
        return f, y, f"{naics}->{bea}"

    def exio_factor(self, isic, country):
        if not isic or not country:
            return None
        sector = next((self.isic_exio[isic[:n]] for n in (4, 3, 2) if isic[:n] in self.isic_exio), None)
        if not sector:
            self._warn(f"No EXIOBASE sector mapped for ISIC {isic}")
            return None
        region = country.upper()
        if (region, sector) not in self.exio:
            region = self.exio_region.get(region)
            if not region:
                self._warn(f"No EXIOBASE region for country {country}")
                return None
        hit = self.exio.get((region, sector))
        return (hit[0], hit[1], f"{region}/{sector}") if hit else None
