from .common import NameIndex, fnum, read_csv
from .models import Financials


class FinancialsResolver:
    """Reported revenue only: SEC XBRL filings, then filed accounts (data/financials/filed_accounts.csv).
    No modeled revenue (no headcount x revenue-per-employee, no profit / benchmark-margin back-out)."""

    def __init__(self, sec, ref, cfg, data_dir):
        self.sec, self.ref, self.cfg = sec, ref, cfg
        self.filed = NameIndex(read_csv(data_dir / "financials" / "filed_accounts.csv"),
                               ("entity_name",), ("lei", "company_number", "cik"))

    def resolve(self, r) -> Financials:
        f, e = Financials(), r.entity

        if e and e.cik:
            got = self.sec.annual_financials(e.cik)
            if got:
                year = int(got["period_end"][:4])
                usd = self.ref.to_usd(got["revenue"], got["currency"], year)
                if usd is not None:
                    f.revenue_usd, f.revenue_year, f.revenue_source = usd, year, "sec_xbrl"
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
                    usd = self.ref.to_usd(fnum(row["turnover"]), ccy, year)
                    if usd is not None:
                        f.revenue_usd, f.revenue_year = usd, year
                        f.revenue_source = "filed_accounts" + (f" ({row['source_url']})" if row.get("source_url") else "")
                if fnum(row.get("operating_profit")) is not None:
                    f.operating_profit_usd = self.ref.to_usd(fnum(row["operating_profit"]), ccy, year)
                if fnum(row.get("employees")):
                    f.employees, f.employees_source = int(fnum(row["employees"])), "filed_accounts"

        if f.employees is None and r.supplier.employees:
            f.employees, f.employees_source = r.supplier.employees, "client_input"
        return f
