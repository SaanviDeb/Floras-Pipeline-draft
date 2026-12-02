import logging
from datetime import date

from rapidfuzz import fuzz, process

from .common import domain_of, name_similarity, normalize_name
from .models import Candidate, ResolvedEntity, SupplierInput

log = logging.getLogger(__name__)

GLEIF = "https://api.gleif.org/api/v1"
CH = "https://api.company-information.service.gov.uk"
OC = "https://api.opencorporates.com/v0.4"
UK_COMPANIES_HOUSE_RA = "RA000585"   # GLEIF registration-authority code for Companies House (verify against GLEIF RA list)
INACTIVE = {"inactive", "dissolved", "closed", "liquidation", "retired", "converted-closed"}

# ---------------------------------------------------------------- scoring

WEIGHTS = {"name": 0.55, "domain": 0.20, "country": 0.15, "address": 0.10}


def score_candidate(sup: SupplierInput, c: Candidate) -> float:
    names = [c.name, *c.extra.get("other_names", [])]
    signals = {"name": max(name_similarity(sup.raw_name, n) for n in names)}
    if sup.country and c.country:
        signals["country"] = float(sup.country.upper() == c.country.upper())
    d1, d2 = domain_of(sup.website), domain_of(c.website)
    if d1 and d2:
        signals["domain"] = float(d1 == d2 or d1.endswith("." + d2) or d2.endswith("." + d1))
    if sup.address and c.address:
        signals["address"] = fuzz.token_set_ratio(normalize_name(sup.address), normalize_name(c.address)) / 100

    wsum = sum(WEIGHTS[k] for k in signals)
    score = sum(WEIGHTS[k] * v for k, v in signals.items()) / wsum
    score *= 0.75 + 0.25 * wsum            # name-only agreement shouldn't look as certain as name+domain+country
    if signals.get("country") == 0.0:
        score *= 0.6
    if str(c.extra.get("status", "")).lower() in INACTIVE:
        score *= 0.85
    c.score, c.evidence = round(score, 4), {k: round(v, 3) for k, v in signals.items()}
    return c.score


def same_entity(a: Candidate, b: Candidate) -> bool:
    if a.lei and b.lei:
        return a.lei == b.lei
    if a.country and b.country and a.country.upper() != b.country.upper():
        return False
    return name_similarity(a.name, b.name) >= 0.95

# ---------------------------------------------------------------- registry clients


class GleifClient:
    name = "gleif"

    def __init__(self, http):
        self.http = http

    @staticmethod
    def _to_candidate(rec) -> Candidate:
        a = rec["attributes"]
        e = a["entity"]
        addr = e.get("legalAddress") or {}
        return Candidate(
            source="gleif", source_id=a["lei"], lei=a["lei"], name=e["legalName"]["name"],
            country=addr.get("country"),
            address=", ".join(x for x in [*addr.get("addressLines", []), addr.get("city"), addr.get("postalCode")] if x),
            extra={
                "other_names": [o["name"] for o in (e.get("otherNames") or [])],
                "registered_as": e.get("registeredAs"),
                "registration_authority": (e.get("registeredAt") or {}).get("id"),
                "status": e.get("status"),
            })

    def search(self, sup: SupplierInput) -> list[Candidate]:
        out, seen = [], set()
        queries = [{"filter[entity.legalName]": sup.raw_name, "page[size]": 10},
                   {"filter[fulltext]": sup.raw_name, "page[size]": 20}]
        for params in queries:
            data = self.http.get_json(f"{GLEIF}/lei-records", params=params)
            for rec in (data or {}).get("data", []):
                c = self._to_candidate(rec)
                if c.lei not in seen:
                    seen.add(c.lei)
                    out.append(c)
        return out

    def parent(self, lei: str, kind: str = "ultimate"):
        data = self.http.get_json(f"{GLEIF}/lei-records/{lei}/{kind}-parent")
        if not data or not data.get("data"):
            return None   # none reported, or a reporting exception
        c = self._to_candidate(data["data"])
        return c.lei, c.name


class SecClient:
    name = "sec"
    REVENUE_TAGS = ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
                    "SalesRevenueNet", "RevenueFromContractWithCustomerIncludingAssessedTax"]

    def __init__(self, http):
        self.http, self._tickers, self._norm = http, None, None

    def _load(self):
        if self._tickers is None:
            data = self.http.get_json("https://www.sec.gov/files/company_tickers.json") or {}
            self._tickers = [(str(v["cik_str"]).zfill(10), v["title"], v["ticker"]) for v in data.values()]
            self._norm = [normalize_name(t[1]) for t in self._tickers]

    def submissions(self, cik: str):
        return self.http.get_json(f"https://data.sec.gov/submissions/CIK{cik}.json")

    def search(self, sup: SupplierInput) -> list[Candidate]:
        self._load()
        hits = process.extract(normalize_name(sup.raw_name), self._norm,
                               scorer=fuzz.token_sort_ratio, limit=5, score_cutoff=80)
        out, seen = [], set()
        for _, _, idx in hits:
            cik, title, ticker = self._tickers[idx]
            if cik in seen:
                continue
            seen.add(cik)
            sub = self.submissions(cik) or {}
            biz = (sub.get("addresses") or {}).get("business") or {}
            out.append(Candidate(
                source="sec", source_id=cik, name=sub.get("name") or title,
                country="US" if biz.get("isForeignLocation") == 0 else None,
                address=", ".join(x for x in [biz.get("street1"), biz.get("city"),
                                              biz.get("stateOrCountry"), biz.get("zipCode")] if x),
                website=sub.get("website") or None, extra={"ticker": ticker}))
        return out

    def annual_financials(self, cik: str) -> dict | None:
        facts = self.http.get_json(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json")
        if not facts:
            return None
        f = facts.get("facts", {})

        def latest(taxonomy, tags):
            best = None
            for tag in tags:
                for unit, rows in f.get(taxonomy, {}).get(tag, {}).get("units", {}).items():
                    for x in rows:
                        if x.get("form") not in ("10-K", "10-K/A", "20-F", "40-F") or not x.get("start"):
                            continue
                        days = (date.fromisoformat(x["end"]) - date.fromisoformat(x["start"])).days
                        if 330 <= days <= 400 and (best is None or x["end"] > best[2]):
                            best = (x["val"], unit, x["end"])
            return best

        rev = latest("us-gaap", self.REVENUE_TAGS) or latest("ifrs-full", ["Revenue"])
        if not rev:
            return None
        op = latest("us-gaap", ["OperatingIncomeLoss"]) or latest("ifrs-full", ["ProfitLossFromOperatingActivities"])
        return {"revenue": rev[0], "currency": rev[1], "period_end": rev[2],
                "operating_income": op[0] if op and op[2] == rev[2] else None}


class CompaniesHouseClient:
    name = "companies_house"

    def __init__(self, http, key):
        self.http, self.auth = http, (key, "")

    def search(self, sup: SupplierInput) -> list[Candidate]:
        if sup.country and sup.country.upper() not in ("GB", "UK"):
            return []
        data = self.http.get_json(f"{CH}/search/companies",
                                  params={"q": sup.raw_name, "items_per_page": 10}, auth=self.auth)
        return [Candidate(source="companies_house", source_id=it["company_number"], name=it["title"],
                          country="GB", address=it.get("address_snippet"),
                          extra={"status": it.get("company_status")})
                for it in (data or {}).get("items", [])]

    def profile(self, number: str):
        return self.http.get_json(f"{CH}/company/{number}", auth=self.auth)


class OpenCorporatesClient:
    name = "opencorporates"

    def __init__(self, http, token):
        self.http, self.token = http, token

    def search(self, sup: SupplierInput) -> list[Candidate]:
        params = {"q": sup.raw_name, "per_page": 10, "api_token": self.token}
        if sup.country:
            params["country_code"] = sup.country.lower()
        data = self.http.get_json(f"{OC}/companies/search", params=params)
        out = []
        for item in ((data or {}).get("results") or {}).get("companies", []):
            c = item["company"]
            codes = [{"scheme": ic["industry_code"].get("code_scheme_id", ""), "code": ic["industry_code"].get("code")}
                     for ic in c.get("industry_codes") or []]
            out.append(Candidate(
                source="opencorporates", source_id=f'{c["jurisdiction_code"]}/{c["company_number"]}',
                name=c["name"], country=c["jurisdiction_code"][:2].upper(),
                address=c.get("registered_address_in_full"),
                extra={"industry_codes": codes, "status": c.get("current_status")}))
        return out

# ---------------------------------------------------------------- resolver


class EntityResolver:
    def __init__(self, sources, gleif, sec, ch, llm, cfg):
        self.sources, self.gleif, self.sec, self.ch, self.llm, self.cfg = sources, gleif, sec, ch, llm, cfg

    def resolve(self, sup: SupplierInput) -> ResolvedEntity | None:
        cands: list[Candidate] = []
        for src in self.sources:
            try:
                cands += src.search(sup)
            except Exception as ex:
                log.warning("%s search failed for %r: %s", src.name, sup.raw_name, ex)
        if not cands:
            return None
        for c in cands:
            score_candidate(sup, c)
        cands.sort(key=lambda c: c.score, reverse=True)

        best = cands[0]
        runner = next((c for c in cands[1:] if not same_entity(c, best)), None)
        gap = best.score - (runner.score if runner else 0.0)
        conf = best.score * (0.8 + 0.2 * min(1.0, gap / 0.15))   # ambiguity penalty
        method = "deterministic"

        if self.llm.available and self.cfg.review_band_low <= conf < self.cfg.auto_accept:
            picked = self._llm_pick(sup, cands[:6])
            if picked == "none":
                conf *= 0.7
                method = "llm_rejected_all"
            elif picked:
                cand, llm_conf, reason = picked
                best = cand
                conf = 0.5 * conf + 0.5 * min(llm_conf, cand.score + 0.2)
                method = "llm_adjudicated"
                best.evidence["llm_reason"] = reason

        ent = self._build(best, cands, conf, method)
        ent.accepted = conf >= self.cfg.review_band_low
        if ent.accepted:
            self._link_lei(ent)
            self._link_cik(ent, sup)
            self._enrich(ent)
            self._parents(ent)
        return ent

    def _llm_pick(self, sup, cands):
        lines = [f"{i}. [{c.source}] {c.name} | country={c.country} | address={c.address} | "
                 f"website={c.website} | id={c.source_id}" for i, c in enumerate(cands)]
        prompt = (
            "Match a supplier name from a procurement list to a registered legal entity.\n"
            f"Supplier as given: name={sup.raw_name!r}, country={sup.country}, "
            f"address={sup.address}, website={sup.website}\n\nCandidates:\n" + "\n".join(lines) +
            '\n\nReturn only JSON: {"index": <int, or null if none match>, "confidence": <0-1>, '
            '"reason": "<short>"}. Prefer the operating entity the buyer most plausibly transacts with; '
            "do not choose a holding company unless the supplier name indicates it.")
        out = self.llm.complete_json(prompt)
        if not out:
            return None
        if out.get("index") is None:
            return "none"
        try:
            i = int(out["index"])
            return (cands[i], float(out.get("confidence", 0.5)), out.get("reason", "")) if 0 <= i < len(cands) else None
        except (ValueError, TypeError):
            return None

    def _build(self, best, cands, conf, method) -> ResolvedEntity:
        ent = ResolvedEntity(legal_name=best.name, country=best.country, address=best.address,
                             website=best.website, match_confidence=round(conf, 3), match_method=method,
                             match_source=best.source, match_evidence=best.evidence)
        for c in [best] + [c for c in cands if c is not best and same_entity(c, best)]:
            self._absorb(ent, c)
        ent.alternates = [{"source": c.source, "id": c.source_id, "name": c.name, "score": c.score}
                          for c in cands[:6] if c is not best]
        return ent

    @staticmethod
    def _absorb(ent: ResolvedEntity, c: Candidate):
        if c.source == "gleif":
            ent.lei = ent.lei or c.lei
            if c.extra.get("registration_authority") == UK_COMPANIES_HOUSE_RA and c.extra.get("registered_as"):
                ent.uk_company_number = ent.uk_company_number or c.extra["registered_as"]
        elif c.source == "sec":
            ent.cik = ent.cik or c.source_id
            ent.ticker = ent.ticker or c.extra.get("ticker")
        elif c.source == "companies_house":
            ent.uk_company_number = ent.uk_company_number or c.source_id
        elif c.source == "opencorporates":
            ent.opencorporates_id = ent.opencorporates_id or c.source_id
            ent.raw_industry_codes += [{**ic, "source": "opencorporates"} for ic in c.extra.get("industry_codes", [])]
        ent.website = ent.website or c.website
        ent.country = ent.country or c.country

    def _link_lei(self, ent: ResolvedEntity):
        if ent.lei:
            return
        probe = SupplierInput(supplier_id="", raw_name=ent.legal_name, country=ent.country)
        for c in self.gleif.search(probe):
            if name_similarity(c.name, ent.legal_name) >= 0.95 and (not ent.country or c.country == ent.country):
                self._absorb(ent, c)
                return
    def _link_cik(self, ent: ResolvedEntity, sup: SupplierInput):
        """Attach an SEC CIK even when a GLEIF record won the match."""
        if sup.cik:
            ent.cik = sup.cik.strip().zfill(10)
            ent.match_evidence["cik_link"] = "client_override"
            return
        if ent.cik:
            return
        self.sec._load()
        best = None
        for name in {ent.legal_name, sup.raw_name}:
            for _, score, idx in process.extract(normalize_name(name), self.sec._norm,
                                                 scorer=fuzz.token_sort_ratio, limit=3, score_cutoff=92):
                if best is None or score > best[0]:
                    best = (score, idx)
        if best:
            cik, title, ticker = self.sec._tickers[best[1]]
            ent.cik, ent.ticker = cik, ticker
            ent.match_evidence["cik_link"] = f"{title} (score {best[0]:.0f})"
    def _enrich(self, ent: ResolvedEntity):
        if ent.cik:
            sub = self.sec.submissions(ent.cik) or {}
            if sub.get("sic"):
                ent.raw_industry_codes.append({"scheme": "us_sic", "code": sub["sic"], "source": "sec"})
            ent.website = ent.website or sub.get("website") or None
        if ent.uk_company_number and self.ch:
            prof = self.ch.profile(ent.uk_company_number) or {}
            for code in prof.get("sic_codes") or []:
                ent.raw_industry_codes.append({"scheme": "uk_sic_2007", "code": code, "source": "companies_house"})

    def _parents(self, ent: ResolvedEntity):
        if ent.lei:
            dp, up = self.gleif.parent(ent.lei, "direct"), self.gleif.parent(ent.lei, "ultimate")
            if dp:
                ent.direct_parent_lei, ent.direct_parent_name = dp
            if up:
                ent.ultimate_parent_lei, ent.ultimate_parent_name = up
                ent.is_ultimate_parent = up[0] == ent.lei
        if not ent.ultimate_parent_name:
            ent.ultimate_parent_lei, ent.ultimate_parent_name = ent.lei, ent.legal_name
            ent.is_ultimate_parent = True
            ent.match_evidence["parent_basis"] = "none reported; assumed self (may be a GLEIF reporting exception)"