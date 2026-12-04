"""Optional Claude fallbacks (opt-in; need ANTHROPIC_API_KEY or an `ant auth login` profile).

* categorize (API mode, off by default; the /categorize Claude Code skill is the default way):
  Uncategorized transactions + rich context (see fin.suggest) -> suggested category with
  confidence and reason, stored with category_source='llm', needs_review=1 for `fin review`.
* parse: quarantined emails from a *known* financial sender -> AlertTransaction with
  parser_name='llm', needs_review=1, as evidence for writing a real parser.

Privacy: categorization sends descriptions, amounts, bank fields and similar past descriptions
(long digit runs masked). Email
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


def _call(
    client: LLMClient,
    prompt: str,
    schema: type[BaseModel],
    max_tokens: int,
    model: str | None = None,
) -> Any:
    resp = client.messages.parse(
        model=model or model_id(),
        max_tokens=max_tokens,
        output_config={"effort": "low"},
        messages=[{"role": "user", "content": prompt}],
        output_format=schema,
    )
    if getattr(resp, "stop_reason", None) == "refusal":
        return None
    return resp.parsed_output


class CategorySuggestion(BaseModel):
    category: str = Field(description="Exactly one category name from the provided list.")
    confidence: Literal["high", "medium", "low"]
    reason: str = Field(description="One short sentence citing the evidence used.")


@dataclass
class LLMCategorizeResult:
    attempted: int = 0
    categorized: int = 0
    rejected: int = 0


CATEGORIZE_INSTRUCTIONS = (
    "You categorize one personal bank/card transaction for a spending tracker. Choose exactly "
    "one category from `categories`. Use every clue: the description, the bank's own fields "
    "(address, bank category, extended details) and especially `similar_past_transactions` - "
    "how this person categorized look-alike charges before. If the evidence is thin, still pick "
    "the most likely category but set confidence to low. Reply with the category, confidence and "
    "a one-sentence reason naming the evidence.\n\n"
)


def categorize_uncategorized(
    conn: sqlite3.Connection, client: LLMClient, limit: int = 50, model: str | None = None
) -> LLMCategorizeResult:
    """API mode: store a suggestion per item (category_source='llm', needs_review=1) for
    `fin review` to confirm. Items whose suggestion the user rejected are not retried."""
    import json

    from fin import suggest

    cats = suggest.categories(conn)
    allowed = {c["name"] for c in cats}
    result = LLMCategorizeResult()
    for row in suggest.pending(conn, limit):
        if row["category_source"] == "llm":
            continue  # already suggested, waiting for review
        ctx = suggest.item_context(conn, row)
        prompt = CATEGORIZE_INSTRUCTIONS + json.dumps(
            {"categories": cats, "transaction": ctx}, indent=1
        )
        result.attempted += 1
        choice = _call(client, prompt, CategorySuggestion, 512, model)
        if choice is None or choice.category not in allowed:
            result.rejected += 1
            continue
        with conn:
            conn.execute(
                "UPDATE transactions SET category=?, category_source='llm', needs_review=1,"
                " updated_at=? WHERE txn_id=?",
                (choice.category, iso(utcnow()), row["txn_id"]),
            )
            suggest.record(
                conn,
                row["txn_id"],
                choice.category,
                choice.confidence,
                choice.reason,
                "api",
                model or model_id(),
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
