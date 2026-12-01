"""Optional Claude fallbacks (opt-in; need ANTHROPIC_API_KEY or an `ant auth login` profile).

* categorize: Uncategorized transactions -> one of our categories, stored with
  category_source='llm' and needs_review=1. `fin review` confirms and offers a rule.
* parse: quarantined emails from a *known* financial sender -> AlertTransaction with
  parser_name='llm', needs_review=1, as evidence for writing a real parser.

Privacy: only merchant/amount/institution/bank-category are sent for categorization. Email
bodies are sent for parse fallback with every run of 6+ digits masked first.
"""

from __future__ import annotations

import os
import re
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal, Protocol, cast

from pydantic import BaseModel, Field

from fin.categorize import UNCATEGORIZED, facts, known_categories
from fin.db import iso, utcnow
from fin.models import AlertTransaction, RawEmail
from fin.parse import _row_to_email, upsert_alert
from fin.parsers.email import institution_for_sender

DEFAULT_MODEL = "claude-opus-5-5"
LLM_PARSER_NAME = "llm"
LLM_PARSER_VERSION = 1
_LONG_DIGITS = re.compile(r"\d{6,}")


def model_id() -> str:
    return os.environ.get("FIN_LLM_MODEL", DEFAULT_MODEL)


class MessagesAPI(Protocol):
    def parse(self, **kwargs: Any) -> Any: ...


class LLMClient(Protocol):
    @property
    def messages(self) -> MessagesAPI: ...


def default_client() -> LLMClient:
    import anthropic

    return cast(LLMClient, anthropic.Anthropic())


class CategoryChoice(BaseModel):
    category: str = Field(description="Exactly one category name from the allowed list.")


class AlertExtraction(BaseModel):
    is_transaction_alert: bool = Field(description="False for marketing/statement/other mail.")
    amount: str | None = Field(None, description="Amount as digits, e.g. '12.34'.")
    direction: Literal["debit", "credit"] | None = None
    merchant: str | None = None
    account_last4: str | None = Field(None, description="Last 4 digits of card/account if shown.")
    alert_type: Literal["purchase", "card_not_present", "refund", "payment", "other"] = "other"
    occurred_at: str | None = Field(
        None, description="ISO-8601 with UTC offset if the email states a time, else null."
    )


def _call(client: LLMClient, prompt: str, schema: type[BaseModel], max_tokens: int) -> Any:
    resp = client.messages.parse(
        model=model_id(),
        max_tokens=max_tokens,
        output_config={"effort": "low"},
        messages=[{"role": "user", "content": prompt}],
        output_format=schema,
    )
    if getattr(resp, "stop_reason", None) == "refusal":
        return None
    return resp.parsed_output


@dataclass
class LLMCategorizeResult:
    attempted: int = 0
    categorized: int = 0
    rejected: int = 0


def categorize_uncategorized(
    conn: sqlite3.Connection, client: LLMClient, limit: int = 50
) -> LLMCategorizeResult:
    allowed = sorted(known_categories(conn) - {UNCATEGORIZED})
    rows = conn.execute(
        "SELECT * FROM transactions WHERE category = ? AND category_source IS NULL"
        " AND matched_txn_id IS NULL ORDER BY posted_date DESC LIMIT ?",
        (UNCATEGORIZED, limit),
    ).fetchall()
    result = LLMCategorizeResult()
    for r in rows:
        f = facts(r)
        prompt = (
            "Categorize this personal bank/card transaction for a spending budget.\n"
            f"Allowed categories: {', '.join(allowed)}\n"
            "Transfers = moving money between own accounts, card payments, P2P. "
            "Income = pay/deposits.\n\n"
            f"Institution: {f.institution}\nDescription: {f.merchant_raw}\n"
            f"Normalized merchant: {f.merchant_normalized}\n"
            f"Amount: {f.amount} ({'money out' if f.direction == 'debit' else 'money in'})\n"
            f"Bank category: {f.csv_category or 'none'}"
        )
        result.attempted += 1
        choice = _call(client, prompt, CategoryChoice, 256)
        if choice is None or choice.category not in allowed:
            result.rejected += 1
            continue
        with conn:
            conn.execute(
                "UPDATE transactions SET category=?, category_source='llm', needs_review=1,"
                " updated_at=? WHERE txn_id=?",
                (choice.category, iso(utcnow()), r["txn_id"]),
            )
        result.categorized += 1
    return result


def mask_digits(text: str) -> str:
    return _LONG_DIGITS.sub(lambda m: "#" * (len(m.group()) - 4) + m.group()[-4:], text)


def _to_alert(email: RawEmail, inst: str, x: AlertExtraction) -> AlertTransaction | None:
    if not x.is_transaction_alert or not x.amount or not x.direction:
        return None
    try:
        amount = abs(Decimal(x.amount.replace(",", "").replace("$", "")))
    except InvalidOperation:
        return None
    occurred = email.received_at
    if x.occurred_at:
        try:
            parsed = datetime.fromisoformat(x.occurred_at)
            occurred = parsed if parsed.tzinfo else occurred
        except ValueError:
            pass
    hint = "".join(ch for ch in (x.account_last4 or "") if ch.isdigit())[-4:] or None
    return AlertTransaction(
        source_message_id=email.message_id,
        institution=inst,
        account_hint=hint,
        merchant_raw=x.merchant,
        amount=amount,
        direction=x.direction,
        alert_type=x.alert_type,
        occurred_at=occurred.astimezone(UTC),
        parser_name=LLM_PARSER_NAME,
        parser_version=LLM_PARSER_VERSION,
        parsed_at=utcnow(),
        needs_review=True,
    )


@dataclass
class LLMParseResult:
    attempted: int = 0
    extracted: int = 0
    not_transactions: int = 0


def parse_quarantined(
    conn: sqlite3.Connection, client: LLMClient, limit: int = 25
) -> LLMParseResult:
    rows = conn.execute(
        "SELECT e.* FROM parse_quarantine q JOIN raw_emails e ON e.message_id = q.message_id"
        " WHERE q.reason LIKE 'no_parser:%' AND q.reason != 'no_parser:unknown_sender'"
        " ORDER BY e.received_at DESC LIMIT ?",
        (limit,),
    ).fetchall()
    result = LLMParseResult()
    for row in rows:
        email = _row_to_email(row)
        inst = institution_for_sender(email.from_addr)
        if inst is None:
            continue
        result.attempted += 1
        body = mask_digits((email.body_text or "")[:8000])
        prompt = (
            f"This is an email from {inst}. If it is an alert about a single transaction, "
            "extract its fields; otherwise set is_transaction_alert=false. Do not guess "
            "missing fields - use null.\n\n"
            f"Subject: {email.subject}\nReceived: {iso(email.received_at)}\n\n{body}"
        )
        extraction = _call(client, prompt, AlertExtraction, 1024)
        txn = _to_alert(email, inst, extraction) if extraction else None
        if txn is None:
            result.not_transactions += 1
            continue
        with conn:
            upsert_alert(conn, txn)
        result.extracted += 1
    return result
