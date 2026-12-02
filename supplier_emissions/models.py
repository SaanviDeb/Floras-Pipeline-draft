from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class Tier(str, Enum):
    T1 = "T1_reported"
    T2 = "T2_activity"
    T3 = "T3_spend_revenue"
    T4 = "T4_peer_median"


@dataclass
class SupplierInput:
    supplier_id: str
    raw_name: str
    country: Optional[str] = None        # ISO-3166 alpha-2
    address: Optional[str] = None
    website: Optional[str] = None
    client_spend: Optional[float] = None
    spend_currency: str = "USD"
    spend_year: Optional[int] = None
    employees: Optional[int] = None
    isic_hint: Optional[str] = None
    cik: Optional[str] = None
    reporting_lei: Optional[str] = None  # client override: LEI of the entity that publishes the report

@dataclass
class Candidate:
    source: str
    source_id: str
    name: str
    country: Optional[str] = None
    address: Optional[str] = None
    website: Optional[str] = None
    lei: Optional[str] = None
    extra: dict = field(default_factory=dict)
    score: float = 0.0
    evidence: dict = field(default_factory=dict)


@dataclass
class ResolvedEntity:
    legal_name: str
    country: Optional[str] = None
    address: Optional[str] = None
    website: Optional[str] = None
    lei: Optional[str] = None
    cik: Optional[str] = None
    uk_company_number: Optional[str] = None
    opencorporates_id: Optional[str] = None
    ticker: Optional[str] = None
    direct_parent_lei: Optional[str] = None
    direct_parent_name: Optional[str] = None
    ultimate_parent_lei: Optional[str] = None
    ultimate_parent_name: Optional[str] = None
    is_ultimate_parent: bool = True
    accepted: bool = True
    match_confidence: float = 0.0
    match_method: str = ""
    match_source: str = ""
    match_evidence: dict = field(default_factory=dict)
    alternates: list = field(default_factory=list)
    raw_industry_codes: list = field(default_factory=list)   # [{"scheme","code","source"}]


@dataclass
class IndustryCode:
    isic: Optional[str]
    naics: Optional[str]
    nace: Optional[str]
    source: str
    confidence: float
    description: str = ""


@dataclass
class Tags:
    country: Optional[str] = None
    facility_countries: list = field(default_factory=list)
    facilities: list = field(default_factory=list)
    size_tier: str = "unknown"
    size_basis: str = ""
    intensity_tier: str = "unknown"
    data_quality_tier: str = "none"


@dataclass
class Financials:
    revenue_usd: Optional[float] = None
    revenue_year: Optional[int] = None
    revenue_source: str = ""
    revenue_is_estimated: bool = False
    operating_profit_usd: Optional[float] = None
    operating_margin: Optional[float] = None
    margin_source: str = ""
    employees: Optional[int] = None
    employees_source: str = ""


@dataclass
class EmissionsEstimate:
    tier: Tier
    method: str
    total_t: float
    boundary: str                 # "scope1_2" | "scope1_facilities" | "cradle_to_gate"
    year: Optional[int] = None
    scope1_t: Optional[float] = None
    scope2_t: Optional[float] = None
    scope3_t: Optional[float] = None
    verified: bool = False
    coverage: str = "full"        # "full" | "partial"
    method_confidence: float = 0.0
    sources: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    revenue_usd: Optional[float] = None   # attribution denominator: same entity and year as total_t
    revenue_source: str = ""
    scope2_basis: str = ""


@dataclass
class Attribution:
    spend_usd: Optional[float]
    spend_source: str
    is_modeled: bool
    share_of_supplier: Optional[float]
    attributed_t: Optional[float]
    confidence: float
    notes: list = field(default_factory=list)


@dataclass
class SupplierResult:
    supplier: SupplierInput
    entity: Optional[ResolvedEntity] = None
    industry: Optional[IndustryCode] = None
    financials: Financials = field(default_factory=Financials)
    tags: Tags = field(default_factory=Tags)
    estimate: Optional[EmissionsEstimate] = None
    attribution: Optional[Attribution] = None
    sbti: Optional[dict] = None
    facility_floor: list = field(default_factory=list)   # verified registry Scope 1, latest year, lower bound
    overall_confidence: float = 0.0
    last_checked: Optional[str] = None
    next_check: Optional[str] = None
    log: list = field(default_factory=list)