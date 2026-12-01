"""American Express emails (sender AmericanExpress@welcome.americanexpress.com).

Built from real samples (redacted fixtures in tests/fixtures/emails/amex/):
  * "We've received your payment" -> card payment: credit on the card, categorized Transfers.
    The email names no merchant, so merchant_raw is the descriptive label below.
Not seen yet: the "Large Purchase" alert. It quarantines as `no_parser:amex` until a sample
exists (see HANDOFF.md). Non-transaction notices are ignored (see bottom).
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
PAYMENT_LABEL = "AMEX PAYMENT RECEIVED"


class AmexEmailParser:
    name = "amex_email"
    institution = "amex"
    PARSER_VERSION = 1

    def matches(self, email: RawEmail) -> bool:
        return bool(SENDER.search(email.from_addr or "")) and bool(
            PAYMENT_RECEIVED.search(email.subject or "")
        )

    def parse(self, email: RawEmail) -> AlertTransaction | None:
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
