from dataclasses import dataclass
from statistics import median

from .classification import isic_section
from .common import NameIndex, fnum, read_csv
from .models import EmissionsEstimate, Tier


def entity_ids(r):
    e = r.entity
    return {"lei": e.lei, "company_number": e.uk_company_number, "cik": e.cik} if e else {}


def entity_names(r):
    return [n for n in ((r.entity.legal_name if r.entity else None), r.supplier.raw_name) if n]


def _truthy(v):
    return str(v or "").strip().lower() in ("true", "1", "yes", "y")

# ---------------------------------------------------------------- Tier 1


class ReportedEmissionsSource:
    """Corporate-level disclosures: CDP (public), CSRD/ESRS E1, sustainability reports, UK SECR,
    Australia NGER, Japan mandatory reporting, etc. Each regime is ETL'd into one normalized CSV."""
    tier = Tier.T1
    PRIORITY = {"cdp": 1, "csrd_esrs_e1": 1, "sustainability_report": 2, "uk_secr": 2,
                "au_nger": 2, "jp_ghg": 2, "ca_ghgrp_corporate": 3}

    def __init__(self, path):
        self.idx = NameIndex(read_csv(path), ("entity_name",), ("lei", "company_number", "cik"))

    def _best(self, rows, country=None):
        if country:
            rows = [x for x in rows if not x.get("country") or x["country"].upper() == country.upper()]
        rows = [x for x in rows if fnum(x.get("scope1_t")) is not None]
        if not rows:
            return None
        return max(rows, key=lambda x: (int(x["year"]), _truthy(x.get("verified")),
                                        -self.PRIORITY.get(x.get("source", ""), 9)))

    def estimate(self, r):
        row = self._best(self.idx.lookup(entity_ids(r), entity_names(r)), r.tags.country)
        if row:
            return self._to_estimate(row, 1.0, "corporate_disclosure")
        # Subsidiary without its own report: allocate the group's reported footprint by revenue share.
        e = r.entity
        if e and not e.is_ultimate_parent and r.financials.revenue_usd:
            prow = self._best(self.idx.lookup({"lei": e.ultimate_parent_lei}, [e.ultimate_parent_name or ""]))
            prev = fnum(prow.get("revenue_usd")) if prow else None
            if prow and prev:
                share = min(1.0, r.financials.revenue_usd / prev)
                est = self._to_estimate(prow, share, "parent_disclosure_revenue_allocated")
                est.method_confidence *= 0.65
                est.notes.append(f"Allocated {share:.2%} of parent group footprint by revenue share")
                return est
        return None

    @staticmethod
    def _to_estimate(row, share, method):
        s1 = fnum(row["scope1_t"])
        s2 = fnum(row.get("scope2_market_t"))
        s2 = s2 if s2 is not None else fnum(row.get("scope2_location_t"))
        s3 = fnum(row.get("scope3_t"))
        verified = _truthy(row.get("verified"))
        conf, notes = (0.95 if verified else 0.85), []
        if s2 is None:
            conf -= 0.10
            notes.append("Scope 2 not disclosed")
        return EmissionsEstimate(
            tier=Tier.T1, method=f"{method}:{row.get('source')}", total_t=(s1 + (s2 or 0)) * share,
            boundary="scope1_2", year=int(row["year"]), scope1_t=s1 * share,
            scope2_t=s2 * share if s2 is not None else None, scope3_t=s3 * share if s3 is not None else None,
            verified=verified, method_confidence=conf,
            sources=[row.get("url") or row.get("source")], notes=notes)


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

# ---------------------------------------------------------------- Tier 2 activity models

# (capacity factor, tCO2e per MWh) -- placeholders; replace with IPCC/EIA-derived values per country/technology.
POWER_DEFAULTS = {"coal": (0.55, 0.95), "lignite": (0.60, 1.10), "gas": (0.45, 0.40), "oil": (0.15, 0.75)}


class GEMPowerPlantEstimator:
    tier = Tier.T2

    def __init__(self, path):
        self.idx = NameIndex(read_csv(path), ("owner_name", "parent_name"), ("owner_lei",))

    def estimate(self, r):
        e = r.entity
        rows = [x for x in self.idx.lookup({"owner_lei": e.lei} if e else {}, entity_names(r))
                if (x.get("status") or "operating").lower() == "operating"]
        total, used = 0.0, 0
        for x in rows:
            cf, ef = POWER_DEFAULTS.get((x.get("fuel") or "").lower(), (None, None))
            cap = fnum(x.get("capacity_mw"))
            if cf is None or not cap:
                continue
            cf = fnum(x.get("capacity_factor")) or cf
            share = fnum(x.get("owner_share"))
            t = cap * 8760 * cf * ef * (1.0 if share is None else share)
            total += t
            used += 1
            r.tags.facilities.append({"source": "gem", "id": x.get("plant_id"), "name": x.get("plant_name"),
                                      "country": x.get("country"), "lat": x.get("lat"), "lon": x.get("lon"),
                                      "co2e_t": t})
        if not used:
            return None
        return EmissionsEstimate(
            tier=Tier.T2, method="gem_capacity_x_cf_x_ef", total_t=total, boundary="scope1_facilities",
            scope1_t=total, coverage="partial", method_confidence=0.55, sources=["global_energy_monitor"],
            notes=[f"{used} operating plants; default capacity factors"])


class FMCSATruckingEstimator:
    tier = Tier.T2

    def __init__(self, path, ref, cfg):
        self.idx = NameIndex(read_csv(path), ("legal_name", "dba_name"), ("dot_number",))
        self.ref, self.cfg = ref, cfg

    def estimate(self, r):
        if r.tags.country and r.tags.country.upper() != "US":
            return None
        rows = self.idx.lookup({}, entity_names(r), threshold=94)
        units = sum(fnum(x.get("power_units")) or 0 for x in rows)
        kg_per_km = self.ref.defra.get("hgv_diesel_avg_laden_kg_per_km")
        if units <= 0 or kg_per_km is None:
            return None
        km = self.ref.defra.get("hgv_annual_km_per_power_unit", 100_000)
        t = units * km * kg_per_km / 1000
        return EmissionsEstimate(
            tier=Tier.T2, method="fmcsa_power_units_x_km_x_defra", total_t=t, boundary="scope1_facilities",
            year=self.cfg.reporting_year, scope1_t=t, method_confidence=0.55,
            sources=["fmcsa_census", "defra_desnz"], notes=[f"{int(units)} power units"])

# ---------------------------------------------------------------- Tier 3


class RevenueBasedEstimator:
    """Revenue x sector/region EEIO factor. Note: EEIO factors are cradle-to-gate (supplier's own
    emissions plus its upstream), not just Scope 1+2."""
    tier = Tier.T3

    def __init__(self, ref, cfg):
        self.ref, self.cfg = ref, cfg

    def _grid_adjust(self, country):
        g_c, g_us = self.ref.grid.get(country), self.ref.grid.get("US")
        if not g_c or not g_us:
            return 1.0
        return 1 + self.cfg.electricity_share_default * (g_c / g_us - 1)

    def intensity_kg_per_usd(self, r, year):
        """Return (kgCO2e per nominal USD of `year`, factor label, notes)."""
        ind = r.industry
        if not ind or not ind.isic:
            return None
        country = (r.tags.country or "").upper()
        order = ["useeio", "exio"] if country in ("US", "") else ["exio", "useeio"]
        for src in order:
            if src == "useeio":
                hit = self.ref.useeio_factor(ind.naics)
                if not hit:
                    continue
                f, base, code = hit
                k = f * self.ref.deflate_usd(1.0, year, base)   # year-USD -> base-year USD
                notes = []
                if country and country != "US":
                    k *= self._grid_adjust(country)
                    notes.append("US EEIO factor applied abroad with grid-intensity adjustment")
                return k, f"useeio:{code}@{base}USD", notes
            hit = self.ref.exio_factor(ind.isic, country)
            if not hit:
                continue
            f, base, label = hit
            eur = self.ref.usd_to(self.ref.deflate_usd(1.0, year, base), "EUR", base)
            if eur is not None:
                return f * eur, f"exiobase:{label}@{base}EUR", []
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
            sources=[label, fin.revenue_source], notes=notes + [f"revenue basis: {fin.revenue_source}"])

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
                                       r.financials.revenue_usd, e.total_t))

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