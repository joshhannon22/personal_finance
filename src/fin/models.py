"""Pydantic models at every layer boundary."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, field_validator

Direction = Literal["debit", "credit"]
AlertType = Literal["purchase", "card_not_present", "refund", "payment", "other"]
TxnStatus = Literal["provisional", "posted", "email_only_stale"]
CategorySource = Literal["rule", "map", "csv", "llm", "manual"]


def _aware(v: datetime) -> datetime:
    if v.tzinfo is None:
        raise ValueError("datetime must be timezone-aware")
    return v


def _hint(v: str | None) -> str | None:
    if v is None:
        return None
    digits = "".join(ch for ch in v if ch.isdigit())
    if len(digits) > 5:
        raise ValueError("account_hint may hold at most the last 4-5 digits")
    return v


class RawEmail(BaseModel):
    """Bronze email row."""

    model_config = ConfigDict(frozen=True)

    message_id: str
    thread_id: str | None = None
    from_addr: str | None = None
    subject: str | None = None
    received_at: datetime
    body_text: str | None = None
    body_html: str | None = None
    label: str | None = None
    content_sha256: str

    _check_received = field_validator("received_at")(_aware)


class CsvTransaction(BaseModel):
    """Silver row parsed from one CSV line. `amount` is always a positive magnitude."""

    model_config = ConfigDict(frozen=True)

    institution: str
    account_hint: str | None = None
    posted_date: date
    description_raw: str
    amount: Decimal
    direction: Direction
    csv_category: str | None = None
    natural_ref: str | None = None  # institution-provided unique id, if any

    _check_hint = field_validator("account_hint")(_hint)

    @field_validator("amount")
    @classmethod
    def _positive(cls, v: Decimal) -> Decimal:
        if v < 0:
            raise ValueError("amount must be a non-negative magnitude; use direction")
        return v


class AlertTransaction(BaseModel):
    """Silver row parsed from one alert email."""

    model_config = ConfigDict(frozen=True)

    source_message_id: str
    institution: str
    account_hint: str | None = None
    merchant_raw: str | None = None
    amount: Decimal
    currency: str = "USD"
    direction: Direction
    alert_type: AlertType
    occurred_at: datetime
    parser_name: str
    parser_version: int
    parsed_at: datetime
    needs_review: bool = False

    _check_hint = field_validator("account_hint")(_hint)
    _check_times = field_validator("occurred_at", "parsed_at")(_aware)

    @field_validator("amount")
    @classmethod
    def _positive(cls, v: Decimal) -> Decimal:
        if v < 0:
            raise ValueError("amount must be a non-negative magnitude; use direction")
        return v
