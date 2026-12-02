from .common import fnum, name_similarity, read_csv
from .http_utils import html_to_text
import re

SPEND_CONF = {"client_ledger": 1.0, "usaspending": 0.8, "10k_customer_disclosure": 0.7,
              "bill_of_lading": 0.6, "modeled_share": 0.3}


class SpendAttributor:
    def __init__(self, cfg, http, ref, sec, tier3, data_dir):
        self.cfg, self.http, self.ref, self.sec, self.tier3 = cfg, http, ref, sec, tier3
        self.bol = read_csv(data_dir / "attribution" / "bill_of_lading.csv")

    def attribute(self, r):
        est, fin = r.estimate, r.financials
        spend, share, source, notes = self._spend(r)
        if spend is not None and share is None and fin.revenue_usd:
            share = min(1.0, spend / fin.revenue_usd)
        if spend is None and share is not None and fin.revenue_usd:
            spend = share * fin.revenue_usd
        conf = SPEND_CONF[source]
        attributed = None
        if est and share is not None:
            attributed = est.total_t * share
            if est.boundary != "cradle_to_gate":
                notes.append(f"Allocated supplier {est.boundary} only; excludes supplier's upstream emissions")
        elif spend is not None:
            hit = self.tier3.intensity_kg_per_usd(r, r.supplier.spend_year or self.cfg.reporting_year)
            if hit:
                attributed = spend * hit[0] / 1000
                conf *= 0.8
                notes.append(f"No supplier revenue: pure spend-based ({hit[1]})")
        return {"spend_usd": spend, "spend_source": source, "is_modeled": source == "modeled_share",
                "share_of_supplier": share, "attributed_t": attributed, "confidence": conf, "notes": notes}

    def _spend(self, r):
        s, cfg = r.supplier, self.cfg
        if s.client_spend:
            usd = self.ref.to_usd(s.client_spend, s.spend_currency, s.spend_year or cfg.reporting_year)
            if usd:
                return usd, None, "client_ledger", []
        if cfg.client_agency and r.entity:
            v = self._usaspending(r.entity.legal_name, cfg.client_agency, cfg.reporting_year)
            if v:
                return v, None, "usaspending", ["USAspending award obligations, not outlays"]
        if cfg.client_name and r.entity and r.entity.cik:
            pct = self._tenk_customer_share(r.entity.cik, cfg.client_name)
            if pct:
                return None, pct, "10k_customer_disclosure", ["Share parsed from supplier 10-K text; verify"]
        if cfg.client_name and self.bol:
            v = self._bol_value(r)
            if v:
                return v, None, "bill_of_lading", ["Declared import values; lower bound"]
        share = cfg.modeled_client_share.get(r.tags.size_tier, cfg.modeled_client_share["unknown"])
        return None, share, "modeled_share", [f"MODELED: assumed {share:.2%} client share of supplier output"]

    def _usaspending(self, recipient, agency, year):
        body = {"filters": {"recipient_search_text": [recipient],
                            "agencies": [{"type": "awarding", "tier": "toptier", "name": agency}],
                            "time_period": [{"start_date": f"{year}-01-01", "end_date": f"{year}-12-31"}],
                            "award_type_codes": ["A", "B", "C", "D"]},
                "fields": ["Award ID", "Recipient Name", "Award Amount"], "limit": 100, "page": 1}
        try:
            data = self.http.post_json("https://api.usaspending.gov/api/v2/search/spending_by_award/", body) or {}
        except Exception:
            return None
        total = sum(x.get("Award Amount") or 0 for x in data.get("results", [])
                    if name_similarity(x.get("Recipient Name", ""), recipient) >= 0.9)
        return total or None

    def _tenk_customer_share(self, cik, client_name):
        sub = self.sec.submissions(cik) or {}
        recent = (sub.get("filings") or {}).get("recent") or {}
        forms = recent.get("form", [])
        if "10-K" not in forms:
            return None
        i = forms.index("10-K")
        acc, doc = recent["accessionNumber"][i].replace("-", ""), recent["primaryDocument"][i]
        try:
            text = html_to_text(self.http.get_text(f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc}/{doc}"))
        except Exception:
            return None
        for m in re.finditer(re.escape(client_name), text, re.I):
            window = text[max(0, m.start() - 300): m.end() + 300]
            pct = re.search(r"(\d{1,2}(?:\.\d+)?)\s?%", window)
            if pct:
                return float(pct.group(1)) / 100
        return None

    def _bol_value(self, r):
        names = [n for n in ((r.entity.legal_name if r.entity else None), r.supplier.raw_name) if n]
        year = str(self.cfg.reporting_year)
        total = sum(fnum(x.get("value_usd")) or 0 for x in self.bol
                    if str(x.get("date", "")).startswith(year)
                    and name_similarity(x.get("consignee", ""), self.cfg.client_name) >= 0.9
                    and any(name_similarity(x.get("shipper", ""), n) >= 0.9 for n in names))
        return total or None
    