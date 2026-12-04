"""Runtime configuration. Paths default to the repo checkout; override with FIN_HOME."""

from __future__ import annotations

import os
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from pydantic import BaseModel, Field

REPO_ROOT = Path(__file__).resolve().parents[2]
REPORT_TZ = ZoneInfo("America/New_York")
DEFAULT_GMAIL_LABEL = "personal_finance/alerts"


class Settings(BaseModel):
    home: Path
    # Gmail label the alert filter applies. Override with FIN_GMAIL_LABEL or data/config.yaml.
    gmail_label: str = DEFAULT_GMAIL_LABEL
    initial_lookback_days: int = 90
    # Per-institution account hint for CSVs that have no account column (last 4-5 digits max).
    account_hints: dict[str, str | None] = Field(default_factory=dict)
    # Automatic AI categorization through the Claude API (needs an API key; billed separately
    # from a Claude subscription). Off: use the /categorize Claude Code skill instead.
    llm_autocategorize: bool = False
    llm_model: str = "claude-haiku-5-5"
    llm_max_per_run: int = 25

    @property
    def data_dir(self) -> Path:
        return self.home / "data"

    @property
    def secrets_dir(self) -> Path:
        return self.home / "secrets"

    @property
    def db_path(self) -> Path:
        env = os.environ.get("FIN_DB_PATH")
        return Path(env) if env else self.data_dir / "fin.db"

    @property
    def imports_dir(self) -> Path:
        return self.data_dir / "imports"

    @property
    def samples_dir(self) -> Path:
        return self.data_dir / "samples" / "emails"

    @property
    def rules_path(self) -> Path:
        """User categorization rules (personal, so they live under gitignored data/)."""
        return self.data_dir / "rules.yaml"

    @property
    def reports_dir(self) -> Path:
        return self.data_dir / "reports"

    @property
    def gmail_client_path(self) -> Path:
        return self.secrets_dir / "gmail_client.json"

    @property
    def gmail_token_path(self) -> Path:
        return self.secrets_dir / "gmail_token.json"

    @property
    def migrations_dir(self) -> Path:
        return REPO_ROOT / "migrations"


def load_settings(home: Path | None = None) -> Settings:
    root = home or Path(os.environ.get("FIN_HOME", REPO_ROOT))
    cfg_file = root / "data" / "config.yaml"
    overrides: dict[str, object] = {}
    if cfg_file.exists():
        loaded = yaml.safe_load(cfg_file.read_text()) or {}
        if isinstance(loaded, dict):
            overrides = loaded
    if os.environ.get("FIN_GMAIL_LABEL"):
        overrides["gmail_label"] = os.environ["FIN_GMAIL_LABEL"]
    return Settings.model_validate({**overrides, "home": root})
