import csv
import logging
from datetime import datetime, timedelta, timezone

from .attribution import SpendAttributor
from .classification import Crosswalk, IndustryClassifier, intensity_tier, size_tier
from .estimation import (FacilityEmissionsSource, PeerMedianEstimator, ReportedEmissionsSource,
                         RevenueBasedEstimator, SbtiDashboard)
from .financials import FinancialsResolver
from .http_utils import HttpClient
from .llm import LLM
from .models import Attribution, SupplierResult, Tier
from .reference import ReferenceData
from .resolution import CompaniesHouseClient, EntityResolver, GleifClient, OpenCorporatesClient, SecClient
from .store import ResultStore

log = logging.getLogger(__name__)
UNRESOLVED_MATCH_CONF = 0.3


SPEND_ONLY_CONF = 0.45


def data_quality_tier(r) -> str:
    e, a = r.estimate, r.attribution
    if not e:
        return "D" if a and a.attributed_t is not None else "none"
    if e.tier == Tier.T1:
        return "A" if e.verified and e.coverage == "full" else "B"
    if e.tier == Tier.T2:
        return "B" if e.verified else "C"
    if e.tier == Tier.T3:
        return "D" if r.financials.revenue_is_estimated else "C"
    return "E"


def overall_confidence(r) -> float:
    """Every step inherits upstream error, so confidences multiply."""
    match = r.entity.match_confidence if r.entity else UNRESOLVED_MATCH_CONF
    a = r.attribution
    if r.estimate:
        method = r.estimate.method_confidence
        uses_sector = r.estimate.tier in (Tier.T3, Tier.T4)
    elif a and a.attributed_t is not None:
        method, uses_sector = SPEND_ONLY_CONF, True   # pure spend x sector factor
    else:
        return 0.0
    ind = (r.industry.confidence if r.industry else 0.0) if uses_sector else 1.0
    attr = a.confidence if a else 1.0
    return round(match * ind * method * attr, 3)

class Pipeline:
    def __init__(self, cfg):
        d = cfg.data_dir
        self.cfg = cfg
        self.http = HttpClient(d / ".cache", cfg.sec_user_agent)
        self.llm = LLM(cfg.anthropic_api_key if cfg.allow_llm else None, cfg.llm_model)
        self.gleif, self.sec = GleifClient(self.http), SecClient(self.http)
        self.ch = CompaniesHouseClient(self.http, cfg.companies_house_key) if cfg.companies_house_key else None
        self.oc = OpenCorporatesClient(self.http, cfg.opencorporates_token) if cfg.opencorporates_token else None
        sources = [s for s in (self.gleif, self.sec, self.ch, self.oc) if s]
        self.resolver = EntityResolver(sources, self.gleif, self.sec, self.ch, self.llm, cfg)
        self.classifier = IndustryClassifier(Crosswalk(d), self.llm, self.http)
        self.ref = ReferenceData(d)
        self.financials = FinancialsResolver(self.sec, self.ref, cfg, d)

        self.reported = ReportedEmissionsSource(self.ref, cfg, d / "reported" / "corporate_emissions.csv")
        self.sbti = SbtiDashboard(d / "reported" / "sbti_targets.csv")
        # Verified registries: Scope 1 at facilities above thresholds. A lower bound, never an estimate.
        self.facilities = [FacilityEmissionsSource(d / "facilities" / f"{n}.csv", n)
                           for n in ("epa_ghgrp", "eu_ets", "canada_ghgrp", "eu_mrv")]
        self.tier3 = RevenueBasedEstimator(self.ref, cfg)
        self.tier4 = PeerMedianEstimator(cfg, d / "peers" / "peer_seed.csv")
        self.attributor = SpendAttributor(cfg, self.http, self.ref, self.sec, self.tier3, d)
        self.store = ResultStore(cfg.db_path)

    # ---------------------------------------------------------- orchestration

    def run(self, suppliers):
        results = []
        for s in suppliers:
            try:
                results.append(self.process(s))
            except Exception as ex:
                log.exception("failed on %s", s.raw_name)
                r = SupplierResult(supplier=s)
                r.log.append(f"error: {ex}")
                results.append(r)
        # Tier 4 needs the full peer set, so it runs after every supplier has tried Tiers 1-3.
        if self.cfg.allow_peer_median:
            ids = {r.supplier.supplier_id for r in results}
            self.tier4.set_peers(self.store.peer_rows(ids), results)
        for r in results:
            if r.estimate is None and self.cfg.allow_peer_median:
                r.estimate = self.tier4.estimate(r)
                if r.estimate:
                    r.estimate.notes.insert(0, "OPT-IN (SE_ALLOW_PEER_MEDIAN=1): imputed from peers' reported data")
            self._finalize(r)
            self.store.upsert(r)
        return results

    def process(self, s) -> SupplierResult:
        r = SupplierResult(supplier=s)
        ent = self.resolver.resolve(s)
        if ent and ent.accepted:
            r.entity = ent
        else:
            r.log.append("UNRESOLVED: needs manual review" +
                         (f"; top candidates: {ent.alternates[:3]} best={ent.legal_name}" if ent else ""))
        r.tags.country = ((r.entity.country if r.entity else None) or s.country or "").upper() or None
        r.industry = self.classifier.classify(r.entity, s)
        r.financials = self.financials.resolve(r)
        r.tags.size_tier, r.tags.size_basis = size_tier(r.financials.revenue_usd, r.financials.employees)
        r.tags.intensity_tier = intensity_tier(r.industry.isic if r.industry else None)
        r.sbti = self.sbti.lookup(r)
        r.estimate = self._estimate(r)
        return r

    def _estimate(self, r):
        """Tier is decided by data availability: reported (exact year), else revenue x EEIO.
        Tier 4 runs later and only if SE_ALLOW_PEER_MEDIAN=1. Registries only add a floor."""
        est = self.reported.estimate(r) or self.tier3.estimate(r)
        r.facility_floor = [x for x in (s.floor(r) for s in self.facilities) if x]
        if est:
            ref_t = est.scope1_t if est.scope1_t is not None else est.total_t
            for fl in r.facility_floor:
                if fl["scope1_t"] > ref_t:
                    est.notes.append(
                        f"CHECK: {fl['registry']} {fl['year']} verified Scope 1 at {fl['n_facilities']} "
                        f"facilities ({fl['scope1_t']:,.0f} t) exceeds this {est.year} estimate ({ref_t:,.0f} t)")
        return est

    def _finalize(self, r):
        a = self.attributor.attribute(r)
        r.attribution = Attribution(**a)
        r.tags.facility_countries = sorted({f["country"] for f in r.tags.facilities if f.get("country")})
        r.tags.data_quality_tier = data_quality_tier(r)
        r.overall_confidence = overall_confidence(r)
        now = datetime.now(timezone.utc)
        r.last_checked = now.isoformat()
        key = r.estimate.tier.value if r.estimate else "none"
        r.next_check = (now + timedelta(days=self.cfg.recheck_days[key])).isoformat()

    def recheck(self):
        """Run from cron/Airflow. Refresh Tier 1 source CSVs first (new CDP/CSRD cycles) so suppliers can upgrade."""
        due = self.store.due(datetime.now(timezone.utc).isoformat())
        log.info("%d suppliers due for re-check", len(due))
        return self.run(due) if due else []

    # ---------------------------------------------------------- output

    @staticmethod
    def flatten(r) -> dict:
        e, ent, ind, a, f, t = r.estimate, r.entity, r.industry, r.attribution, r.financials, r.tags
        nace = ind.nace if ind else None
        return {
            "supplier_id": r.supplier.supplier_id, "input_name": r.supplier.raw_name,
            "legal_name": ent.legal_name if ent else "", "lei": ent.lei if ent else "",
            "cik": ent.cik if ent else "", "uk_company_number": ent.uk_company_number if ent else "",
            "ultimate_parent": ent.ultimate_parent_name if ent else "",
            "match_confidence": ent.match_confidence if ent else "", "match_method": ent.match_method if ent else "",
            "isic4": ind.isic if ind else "", "naics": ind.naics if ind else "",
            "nace2": f"{nace[:2]}.{nace[2:]}" if nace and len(nace) > 2 else (nace or ""),
            "industry_source": ind.source if ind else "", "industry_confidence": ind.confidence if ind else "",
            "country": t.country or "", "facility_countries": ";".join(t.facility_countries),
            "size_tier": t.size_tier, "intensity_tier": t.intensity_tier, "data_quality_tier": t.data_quality_tier,
            "revenue_usd": f.revenue_usd, "revenue_source": f.revenue_source,
            "tier": e.tier.value if e else ("spend_only" if a and a.attributed_t is not None else ""),
            "year": e.year if e else "", "supplier_total_tco2e": round(e.total_t, 1) if e else "",
            "boundary": e.boundary if e else "", "scope2_basis": e.scope2_basis if e else "",
            "denominator_revenue_usd": e.revenue_usd if e and e.revenue_usd else "",
            "emissions_source": ";".join(str(x) for x in e.sources if x) if e else "",
            "spend_usd": a.spend_usd if a else "", "spend_source": a.spend_source if a else "",
            "spend_modeled": a.is_modeled if a else "",
            "attributed_tco2e": round(a.attributed_t, 2) if a and a.attributed_t is not None else "",
            "overall_confidence": r.overall_confidence,
            "sbti_near_term": (r.sbti or {}).get("near_term", ""),
            "facility_scope1_floor": "; ".join(f'{x["registry"]} {x["year"]}: {x["scope1_t"]:,.0f} t '
                                               f'({x["n_facilities"]} facilities)' for x in r.facility_floor),
            "facility_matched_names": "; ".join(n for x in r.facility_floor for n in x["matched_names"]),
            "notes": " | ".join((e.notes if e else []) + (a.notes if a else []) + r.log),
        }

    def export_csv(self, results, path):
        rows = [self.flatten(r) for r in results]
        if not rows:
            return
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
