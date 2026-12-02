from .common import NameIndex, fnum, read_csv
from .models import Financials


class FinancialsResolver:
    """Revenue cascade: SEC filings -> filed accounts (e.g. Companies House) -> profit / benchmark margin
    -> headcount x sector revenue-per-employee (SUSB or national equivalent)."""

    def __init__(self, sec, ref, cfg, data_dir):
        self.sec, self.ref, self.cfg = sec, ref, cfg
        self.filed = NameIndex(read_csv(data_dir / "financials" / "filed_accounts.csv"),
                               ("entity_name",), ("lei", "company_number", "cik"))

    def resolve(self, r) -> Financials:
        f, e, ind = Financials(), r.entity, r.industry
        country = r.tags.country

        if e and e.cik:
            got = self.sec.annual_financials(e.cik)
            if got:
                year = int(got["period_end"][:4])
                f.revenue_usd = self.ref.to_usd(got["revenue"], got["currency"], year)
                f.revenue_year, f.revenue_source = year, "sec_xbrl"
                if got["operating_income"] is not None and got["revenue"]:
                    f.operating_margin = got["operating_income"] / got["revenue"]
                    f.margin_source = "sec_xbrl"

        if f.revenue_usd is None and e:
            rows = self.filed.lookup({"lei": e.lei, "company_number": e.uk_company_number, "cik": e.cik},
                                     [e.legal_name], threshold=95)
            if rows:
                row = max(rows, key=lambda x: int(x["year"]))
                year, ccy = int(row["year"]), row.get("currency") or "USD"
                if fnum(row.get("turnover")):
                    f.revenue_usd = self.ref.to_usd(fnum(row["turnover"]), ccy, year)
                    f.revenue_year, f.revenue_source = year, "filed_accounts"
                if fnum(row.get("operating_profit")) is not None:
                    f.operating_profit_usd = self.ref.to_usd(fnum(row["operating_profit"]), ccy, year)
                    f.revenue_year = f.revenue_year or year
                if fnum(row.get("employees")):
                    f.employees, f.employees_source = int(fnum(row["employees"])), "filed_accounts"

        if f.employees is None and r.supplier.employees:
            f.employees, f.employees_source = r.supplier.employees, "client_input"

        if f.operating_margin is None and ind and ind.isic:
            m = self.ref.margins.get(ind.isic[:2])
            if m is not None:
                f.operating_margin, f.margin_source = m, "damodaran_benchmark"

        # Small UK companies often file abridged accounts without turnover: back out revenue from profit.
        if (f.revenue_usd is None and f.operating_profit_usd and f.operating_profit_usd > 0
                and f.operating_margin and f.operating_margin > 0.02):
            f.revenue_usd = f.operating_profit_usd / f.operating_margin
            f.revenue_source, f.revenue_is_estimated = f"operating_profit/{f.margin_source}", True

        if f.revenue_usd is None and f.employees and ind and ind.naics:
            hit = self.ref.rev_per_employee(ind.naics, country)
            if hit:
                rpe, rpe_year, basis = hit
                f.revenue_year = self.cfg.reporting_year
                f.revenue_usd = f.employees * self.ref.deflate_usd(rpe, rpe_year, f.revenue_year)
                proxy = "" if basis == (country or "US").upper() else "_us_proxy"
                f.revenue_source, f.revenue_is_estimated = f"headcount_x_rev_per_employee{proxy}", True
        return f