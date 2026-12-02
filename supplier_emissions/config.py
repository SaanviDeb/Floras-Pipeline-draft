import os
from dataclasses import dataclass, field
from pathlib import Path


def _flag(name):
    return os.getenv(name, "0").strip().lower() in ("1", "true", "yes")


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

    # LLM match adjudication and website classification are judgments, not data. Off unless SE_ALLOW_LLM=1.
    allow_llm: bool = _flag("SE_ALLOW_LLM")
    # Use a US (USEEIO) factor for a non-US supplier with no regional factor. Off unless SE_ALLOW_US_PROXY=1.
    allow_us_proxy: bool = _flag("SE_ALLOW_US_PROXY")
    # Tier 4 imputes from other companies' reported data. Off unless SE_ALLOW_PEER_MEDIAN=1.
    allow_peer_median: bool = _flag("SE_ALLOW_PEER_MEDIAN")

    client_name: str | None = os.getenv("SE_CLIENT_NAME")      # used for 10-K / bill-of-lading lookups
    client_agency: str | None = os.getenv("SE_CLIENT_AGENCY")  # US federal agency name, if public-sector client
    reporting_year: int = int(os.getenv("SE_REPORTING_YEAR", "2025"))
    # Tier 1 Scope 2 basis: "location" or "market". The other basis is never substituted.
    scope2_basis: str = os.getenv("SE_SCOPE2_BASIS", "location").strip().lower()

    # Entity resolution thresholds
    auto_accept: float = 0.85
    review_band_low: float = 0.60

    # Tier 4 (peer set is built only from reported Tier 1 data)
    min_peers: int = 3

    # Re-check cadence by tier (days)
    recheck_days: dict = field(default_factory=lambda: {
        "T1_reported": 365, "T2_activity": 180, "T3_spend_revenue": 90,
        "T4_peer_median": 60, "none": 30})
