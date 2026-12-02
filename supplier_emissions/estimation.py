import logging
from dataclasses import dataclass
from statistics import median

from .classification import isic_section
from .common import NameIndex, fnum, read_csv
from .models import EmissionsEstimate, Tier
from .reported import load_reported

log = logging.getLogger(__name__)


def entity_ids(r):
    e = r.entity
    return {"lei": e.lei, "company_number": e.uk_company_number, "cik": e.cik} if e else {}


def entity_names(r):
    return [n for n in ((r.entity.legal_name if r.entity else None), r.supplier.raw_name) if n]


def _truthy(v):
    return str(v or "").strip().lower() in ("true", "1", "yes", "y")

# ---------------------------------------------------------------- Tier 1


class ReportedEmissionsSource:
    """Tier 1: published corporate Scope 1+2, keyed on LEI only (no name matching).
    Lookup order: matched entity, direct parent, ultimate parent. The first LEI with a row for the
    exact reporting year wins. Emissions and revenue come from the same row (same entity, same year),
    so group emissions are never divided by a subsidiary's revenue."""
    tier = Tier.T1
    INTENSITY_RANGE = (0.001, 5.0)   # kg CO2e per USD; outside this, suspect a unit error

    def __init__(self, ref, cfg, path):
        self.ref, self.cfg = ref, cfg
        self.rows = load_reported(cfg.reporting_year, cfg.scope2_basis, path=path)

    def estimate(self, r):
        e = r.entity
        if not e:
            return None
        seen = set()
        for level, lei in (("entity", e.lei), ("direct_parent", e.direct_parent_lei),
                           ("ultimate_parent", e.ultimate_parent_lei)):
            if not lei or lei.upper() in seen:
                continue
            seen.add(lei.upper())
            rep = self.rows.get(lei.upper())
            if rep:
                return self._to_estimate(r, rep, level)
        return None

    def _to_estimate(self, r, rep, level):
        rev_usd = self.ref.to_usd(rep.revenue, rep.revenue_currency, rep.reporting_year)
        if rev_usd is None:
            r.log.append(f"T1 row for {rep.lei} not used: no {rep.revenue_currency} FX rate for "
                         f"{rep.reporting_year}")
            return None
        verified = rep.assurance.lower() in ("limited", "reasonable")
        notes = [f"Reported Scope 1+2 ({rep.scope2_basis}-based Scope 2) for {rep.entity_name} [{level}]",
                 f"Source: {rep.source_doc}, p. {rep.source_page}",
                 f"Assurance: {rep.assurance or 'not stated'}; consolidation: {rep.boundary or 'not stated'}"]
        if level != "entity":
            notes.append("Group-level figures: attributed as client spend / group revenue x group emissions")
        k = rep.scope12_tco2e * 1000 / rev_usd
        lo, hi = self.INTENSITY_RANGE
        if not lo <= k <= hi:
            msg = f"CHECK UNITS: implied intensity {k:.4f} kg/USD is outside {lo}-{hi}"
            notes.append(msg)
            log.warning("%s (%s): %s", rep.entity_name, rep.lei, msg)
        return EmissionsEstimate(
            tier=Tier.T1, method=f"reported:{level}", total_t=rep.scope12_tco2e, boundary="scope1_2",
            year=rep.reporting_year, scope1_t=rep.scope1_tco2e, scope2_t=rep.scope2_tco2e,
            verified=verified, method_confidence=0.95 if verified else 0.85,
            sources=[rep.source_url], notes=notes, revenue_usd=rev_usd,
            revenue_source=f"reported with emissions ({rep.source_url})", scope2_basis=rep.scope2_basis)


class FacilityEmissionsSource:
    """Installation/asset-level datasets aggregated to the owner: EPA GHGRP, EU ETS, Canada GHGRP (Tier 1);
    Climate TRACE and EU MRV ships (Tier 2)."""

    def __init__(self, path, tier, name, verified, base_conf):
        rows = read_csv(path)
        self.tier, self.name, self.verified, self.base_conf = tier, name, verified, base_conf
        self.owner_idx = NameIndex(rows, ("owner_name",), ("owner_lei",))
        self.parent_idx = NameIndex(rows, ("parent_name",), ("parent_lei",))

    def estimate(self, r):
        e = r.entity
        rows = self.owner_idx.lookup({"owner_lei": e.lei} if e else {}, entity_names(r))
        if not rows and e and e.is_ultimate_parent:
            rows = self.parent_idx.lookup({"parent_lei": e.lei}, [e.legal_name])
        if not rows:
            return None
        year = max(int(x["year"]) for x in rows)
        latest = [x for x in rows if int(x["year"]) == year]
        total = 0.0
        for x in latest:
            share = fnum(x.get("ownership_share"))
            t = (fnum(x.get("co2e_t")) or 0.0) * (1.0 if share is None else share)
            total += t
            r.tags.facilities.append({"source": self.name, "id": x.get("facility_id"), "name": x.get("facility_name"),
                                      "country": x.get("country"), "lat": x.get("lat"), "lon": x.get("lon"),
                                      "co2e_t": t})
        return EmissionsEstimate(
            tier=self.tier, method=f"facility_sum:{self.name}", total_t=total, boundary="scope1_facilities",
            year=year, scope1_t=total, verified=self.verified, coverage="partial",
            method_confidence=self.base_conf, sources=[self.name],
            notes=[f"{len(latest)} assets; covers only assets in this dataset (thresholds apply)"])


def combine_facility_estimates(ests, tier):
    """Tier 1 facility registries cover disjoint jurisdictions (US / EU / CA), so they sum."""
    ests = [e for e in ests if e]
    if not ests:
        return None
    return EmissionsEstimate(
        tier=tier, method="facility_sum:" + "+".join(e.method.split(":")[1] for e in ests),
        total_t=sum(e.total_t for e in ests), boundary="scope1_facilities", year=max(e.year for e in ests),
        scope1_t=sum(e.total_t for e in ests), verified=all(e.verified for e in ests), coverage="partial",
        method_confidence=min(e.method_confidence for e in ests),
        sources=[s for e in ests for s in e.sources], notes=[n for e in ests for n in e.notes])

# ---------------------------------------------------------------- Tier 3


class RevenueBasedEstimator:
    """Revenue x sector/region EEIO factor. EEIO factors are cradle-to-gate (supplier's own emissions
    plus its upstream). USEEIO is used only for US suppliers; EXIOBASE only for regions it covers.
    A US factor is applied abroad only if SE_ALLOW_US_PROXY=1, and is labeled as a proxy."""
    tier = Tier.T3

    def __init__(self, ref, cfg):
        self.ref, self.cfg = ref, cfg

    def intensity_kg_per_usd(self, r, year):
        """Return (kgCO2e per nominal USD of `year`, factor label, notes), or None if no real factor applies."""
        ind = r.industry
        country = (r.tags.country or "").upper()
        if not ind or not ind.isic or not country:
            return None
        order = ["useeio"] if country == "US" else ["exio"] + (["useeio"] if self.cfg.allow_us_proxy else [])
        for src in order:
            if src == "useeio":
                hit = self.ref.useeio_factor(ind.naics)
                if not hit:
                    continue
                f, base, label = hit
                d = self.ref.deflate_usd(1.0, year, base)          # year-USD -> base-year USD
                if d is None:
                    continue
                notes = [] if country == "US" else [f"PROXY: US factor applied to {country} supplier, unadjusted"]
                return f * d, f"useeio:{label}@{base}USD", notes
            hit = self.ref.exio_factor(ind.isic, country)
            if not hit:
                continue
            f, base, label = hit
            d = self.ref.deflate_usd(1.0, year, base)
            eur = self.ref.usd_to(d, "EUR", base) if d is not None else None
            if eur is not None:
                return f * eur, f"exiobase:{label}@{base}EUR", ["EXIOBASE multiplier at basic prices"]
        return None

    def estimate(self, r):
        fin = r.financials
        if not fin.revenue_usd:
            return None
        year = fin.revenue_year or self.cfg.reporting_year
        hit = self.intensity_kg_per_usd(r, year)
        if not hit:
            return None
        k, label, notes = hit
        return EmissionsEstimate(
            tier=Tier.T3, method=f"revenue_x_eeio:{label}", total_t=fin.revenue_usd * k / 1000,
            boundary="cradle_to_gate", year=year,
            method_confidence=0.35 if fin.revenue_is_estimated else 0.50,
            sources=[label, fin.revenue_source], notes=notes + [f"revenue basis: {fin.revenue_source}"],
            revenue_usd=fin.revenue_usd, revenue_source=fin.revenue_source)


# ---------------------------------------------------------------- Tier 4


@dataclass
class Peer:
    isic: str
    country: str
    size: str
    revenue: float | None
    total: float


class PeerMedianEstimator:
    tier = Tier.T4

    def __init__(self, cfg, seed_path):
        self.cfg = cfg
        self.seed = [Peer(x["isic"], (x.get("country") or "").upper(), x.get("size_tier") or "unknown",
                          fnum(x.get("revenue_usd")), fnum(x["total_t"]))
                     for x in read_csv(seed_path) if fnum(x.get("total_t"))]
        self.peers = list(self.seed)

    def set_peers(self, stored_rows, current_results):
        self.peers = list(self.seed)
        self.peers += [Peer(*row) for row in stored_rows if row[0] and row[4]]
        for r in current_results:
            e = r.estimate
            if e and e.tier == Tier.T1 and e.boundary == "scope1_2" and r.industry and r.industry.isic:
                self.peers.append(Peer(r.industry.isic, (r.tags.country or "").upper(), r.tags.size_tier,
                                       e.revenue_usd, e.total_t))

    def estimate(self, r):
        if not r.industry or not r.industry.isic:
            return None
        isic, c, s, rev = r.industry.isic, (r.tags.country or "").upper(), r.tags.size_tier, r.financials.revenue_usd
        div, sec = isic[:2], isic_section(isic)
        levels = [
            ("sector+country+size", lambda p: p.isic[:2] == div and p.country == c and p.size == s),
            ("sector+country", lambda p: p.isic[:2] == div and p.country == c),
            ("sector+size", lambda p: p.isic[:2] == div and p.size == s),
            ("sector", lambda p: p.isic[:2] == div),
            ("section+size", lambda p: isic_section(p.isic) == sec and p.size == s),
        ]
        for i, (label, fn) in enumerate(levels):
            group = [p for p in self.peers if fn(p)]
            conf = max(0.08, 0.25 - 0.04 * i)
            if rev:
                vals = [p.total / p.revenue for p in group if p.revenue]
                if len(vals) >= self.cfg.min_peers:
                    total, basis = median(vals) * rev, "median_intensity_x_revenue"
                else:
                    continue
            else:
                vals = [p.total for p in group if s != "unknown" and p.size == s]
                if len(vals) >= self.cfg.min_peers:
                    total, basis, conf = median(vals), "median_absolute", conf * 0.7
                else:
                    continue
            return EmissionsEstimate(
                tier=Tier.T4, method=f"peer_median:{label}:{basis}", total_t=total, boundary="scope1_2",
                year=self.cfg.reporting_year, method_confidence=conf, sources=["peer_set"],
                notes=[f"LOW CONFIDENCE: n={len(vals)} peers"])
        return None


class SbtiDashboard:
    def __init__(self, path):
        self.idx = NameIndex(read_csv(path), ("company_name",), ("lei",))

    def lookup(self, r):
        rows = self.idx.lookup({"lei": r.entity.lei} if r.entity else {}, entity_names(r), threshold=94)
        matched_on = "entity"
        if not rows and r.entity and not r.entity.is_ultimate_parent:
            rows = self.idx.lookup({"lei": r.entity.ultimate_parent_lei}, [r.entity.ultimate_parent_name or ""], 94)
            matched_on = "ultimate_parent"
        if not rows:
            return None
        x = rows[0]
        return {"near_term": x.get("near_term_status"), "net_zero": x.get("net_zero_status"),
                "target_year": x.get("target_year"), "matched_on": matched_on}