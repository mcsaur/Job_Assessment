"""All runtime settings, read from env / .env with defaults (spec 03 'Errors and config').

Nothing else in the codebase hardcodes paths, model names, dates or FX rates.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Spec 01 §5 / 00-A1: local currency units per 1 USD. amount_usd = amount_local / rate.
LOCAL_PER_USD: dict[str, Decimal] = {
    "USD": Decimal("1.00"),
    "EUR": Decimal("1.08"),
    "GBP": Decimal("1.27"),
}


def _path(name: str, default: str) -> Path:
    p = Path(os.getenv(name, default))
    return p if p.is_absolute() else PROJECT_ROOT / p


@dataclass(frozen=True)
class Settings:
    data_path: Path
    db_path: Path
    log_path: Path
    as_of_date: date
    anthropic_api_key: str | None
    llm_model: str
    llm_max_tokens: int
    llm_effort: str
    max_rows: int
    display_rows: int
    max_question_chars: int
    local_per_usd: dict[str, Decimal] = field(default_factory=lambda: dict(LOCAL_PER_USD))


def get_settings() -> Settings:
    """Load settings from the environment (and `.env` at the project root, if present)."""
    load_dotenv(PROJECT_ROOT / ".env", override=False)
    return Settings(
        data_path=_path("DATA_PATH", "data/cloudnova_invoices.csv"),
        db_path=_path("DB_PATH", "data/cloudnova.duckdb"),
        log_path=_path("LOG_PATH", "logs/queries.jsonl"),
        as_of_date=date.fromisoformat(os.getenv("AS_OF_DATE", "2026-12-11")),
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY") or None,
        llm_model=os.getenv("LLM_MODEL", "claude-sonnet-5-5"),
        llm_max_tokens=int(os.getenv("LLM_MAX_TOKENS", "4096")),
        llm_effort=os.getenv("LLM_EFFORT", "medium"),
        max_rows=int(os.getenv("MAX_ROWS", "200")),
        display_rows=int(os.getenv("DISPLAY_ROWS", "20")),
        max_question_chars=int(os.getenv("MAX_QUESTION_CHARS", "500")),
    )
