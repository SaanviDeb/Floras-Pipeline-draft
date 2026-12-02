import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Config:
    data_dir: Path = Path(os.getenv("SE_DATA_DIR", "data"))
    db_path: Path = Path(os.getenv("SE_DB_PATH", "supplier_emissions.db"))

    # SEC requires a descriptive User-Agent with contact info.
    sec_user_agent: str = os.getenv("SEC_USER_AGENT", "YourOrg emissions-team@example.com")
    companies_house_key: str | None = os.getenv("COMPANIES_HOUSE_API_KEY")
    opencorporates_token: str | None = os.getenv("OPENCORPORATES_API_TOKEN")
    anthropic_api_key: str | None = os.getenv("ANTHROPIC_API_KEY")
    llm_model: str = os.getenv("SE_LLM_MODEL", "claude-sonnet-5-5")

    client_name: str | None = os.getenv("SE_CLIENT_NAME")      # used for 10-K / bill-of-lading lookups
    client_agency: str | None = os.getenv("SE_CLIENT_AGENCY")  # US federal agency name, if public-sector client
    reporting_year: int = int(os.getenv("SE_REPORTING_YEAR", "2025"))

    # Entity resolution thresholds
    auto_accept: float = 0.85       # above: accept without adjudication
    review_band_low: float = 0.60   # below: treat as unresolved; between: LLM adjudication if available

    # Tier 3: fraction of a sector's footprint assumed to come from purchased electricity,
    # used when a US factor is applied to a non-US supplier.
    electricity_share_default: float = 0.20

    # Tier 4
    min_peers: int = 3

    # Worst-case attribution: assumed client share of supplier output by size tier
    modeled_client_share: dict = field(default_factory=lambda: {
        "micro": 0.10, "small": 0.03, "mid": 0.005, "large": 0.0005, "unknown": 0.01})

    # Re-check cadence by tier (days). Lower tiers are re-checked more often
    # because they're the ones a new CDP/CSRD disclosure can upgrade.
    recheck_days: dict = field(default_factory=lambda: {
        "T1_reported": 365, "T2_activity": 180, "T3_spend_revenue": 90,
        "T4_peer_median": 60, "none": 30})