"""American Express emails (sender AmericanExpress@welcome.americanexpress.com).

Built from real samples (redacted fixtures in tests/fixtures/emails/amex/):
  * "We've received your payment" -> card payment: credit on the card, categorized Transfers.
    The email names no merchant, so merchant_raw is the descriptive label below.
  * "Large Purchase Approved" (> $1 threshold) -> debit purchase. Unlabeled block:
    MERCHANT line, "$12.34*" line (* = may be a pre-auth), "Tue, Dec 1, 2026" line.
Non-transaction notices are ignored (see bottom).
"""

from __future__ import annotations

import re
from datetime import UTC

from fin.db import utcnow
from fin.models import AlertTransaction, RawEmail
from fin.parsers.email import register, register_ignore
from fin.parsers.email.common import field, last_digits, money, occurred_at, parse_date

SENDER = re.compile(r"@(?:[\w-]+\.)*americanexpress\.com$", re.IGNORECASE)
PAYMENT_RECEIVED = re.compile(r"received your payment", re.IGNORECASE)
LARGE_PURCHASE = re.compile(r"Large Purchase Approved", re.IGNORECASE)
PAYMENT_LABEL = "AMEX PAYMENT RECEIVED"
_AMOUNT_LINE = re.compile(r"^\$[\d,]+\.\d{2}\*?$")


class AmexEmailParser:
    name = "amex_email"
    institution = "amex"
    PARSER_VERSION = 2

    def matches(self, email: RawEmail) -> bool:
        subject = email.subject or ""
        return bool(SENDER.search(email.from_addr or "")) and bool(
            PAYMENT_RECEIVED.search(subject) or LARGE_PURCHASE.search(subject)
        )

    def parse(self, email: RawEmail) -> AlertTransaction | None:
        if LARGE_PURCHASE.search(email.subject or ""):
            return self._large_purchase(email)
        return self._payment(email)

    def _large_purchase(self, email: RawEmail) -> AlertTransaction | None:
        lines = [ln.strip() for ln in (email.body_text or "").splitlines() if ln.strip()]
        i = next((n for n, ln in enumerate(lines) if _AMOUNT_LINE.match(ln)), None)
        if i is None or i == 0:
            return None
        amount = money(lines[i])
        if amount is None:
            return None
        stated = parse_date(lines[i + 1]) if i + 1 < len(lines) else None
        return AlertTransaction(
            source_message_id=email.message_id,
            institution=self.institution,
            account_hint=last_digits(field(email.body_text or "", "Account Ending"), 5),
            merchant_raw=lines[i - 1],
            amount=amount,
            direction="debit",
            alert_type="purchase",
            occurred_at=occurred_at(stated, email.received_at).astimezone(UTC),
            parser_name=self.name,
            parser_version=self.PARSER_VERSION,
            parsed_at=utcnow(),
        )

    def _payment(self, email: RawEmail) -> AlertTransaction | None:
        text = email.body_text or ""
        amount = money(field(text, "Payment amount"))
        if amount is None:
            return None
        stated = parse_date(field(text, "Processed on"))
        return AlertTransaction(
            source_message_id=email.message_id,
            institution=self.institution,
            account_hint=last_digits(field(text, "Account Ending"), 5),
            merchant_raw=PAYMENT_LABEL,
            amount=amount,
            direction="credit",
            alert_type="payment",
            occurred_at=occurred_at(stated, email.received_at).astimezone(UTC),
            parser_name=self.name,
            parser_version=self.PARSER_VERSION,
            parsed_at=utcnow(),
        )


register(AmexEmailParser())

for _subject, _reason in [
    (r"Payment Reminder", "amex:payment_reminder"),
    (r"statement is ready", "amex:statement_ready"),
    (r"Terms of Service|updating our .*terms", "amex:terms_update"),
    # Benefit notice: says a statement credit is coming; the credit itself arrives in the CSV.
    (r"earned an? .* credit", "amex:benefit_credit_notice"),
]:
    register_ignore("amex", SENDER.pattern, _subject, _reason)
