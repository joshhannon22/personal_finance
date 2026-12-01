"""PNC alert emails (sender pncalerts@pnc.com).

Built from real samples (fixtures in tests/fixtures/emails/pnc/ are redacted copies):
  * "A $X deposit was credited to your account."  -> credit; merchant = "Deposit made by" line
  * "You sent a Zelle® payment to NAME"            -> debit; merchant = recipient
  * "A preauthorized payment greater than $X was deducted ..." -> debit; merchant = "Payment To"
    (e.g. AMEX EPAYMENT, which categorizes as Transfers)
Not seen yet (no sample): withdrawal, transfer alerts. Those quarantine as
`no_parser:pnc` until a sample exists. Non-transaction notices are ignored (see bottom).
"""

from __future__ import annotations

import re
from datetime import UTC

from fin.db import utcnow
from fin.models import AlertTransaction, RawEmail
from fin.parsers.email import register, register_ignore
from fin.parsers.email.common import field, last_digits, money, occurred_at, parse_date

SENDER = re.compile(r"@pnc\.com$", re.IGNORECASE)
DEPOSIT = re.compile(r"deposit was credited to your account", re.IGNORECASE)
PREAUTH_PAYMENT = re.compile(r"pre-?authorized payment .* was deducted", re.IGNORECASE)
ZELLE_SENT = re.compile(r"You sent a Zelle.{0,3} payment to (?P<name>.+)$", re.IGNORECASE)
_ACCOUNT_SUFFIX = re.compile(r"\s+x\d{3,}$", re.IGNORECASE)


class PncEmailParser:
    name = "pnc_email"
    institution = "pnc"
    PARSER_VERSION = 2

    def matches(self, email: RawEmail) -> bool:
        subject = email.subject or ""
        return bool(SENDER.search(email.from_addr or "")) and bool(
            DEPOSIT.search(subject) or ZELLE_SENT.search(subject) or PREAUTH_PAYMENT.search(subject)
        )

    def parse(self, email: RawEmail) -> AlertTransaction | None:
        text = email.body_text or ""
        subject = email.subject or ""
        if DEPOSIT.search(subject):
            return self._deposit(email, text)
        if PREAUTH_PAYMENT.search(subject):
            return self._preauth_payment(email, text)
        m = ZELLE_SENT.search(subject)
        return self._zelle_sent(email, text, m["name"].strip()) if m else None

    def _txn(self, email: RawEmail, **kw: object) -> AlertTransaction:
        return AlertTransaction.model_validate(
            {
                "source_message_id": email.message_id,
                "institution": self.institution,
                "parser_name": self.name,
                "parser_version": self.PARSER_VERSION,
                "parsed_at": utcnow(),
                **kw,
            }
        )

    def _deposit(self, email: RawEmail, text: str) -> AlertTransaction | None:
        amount = money(field(text, "Amount"))
        if amount is None:
            return None
        payer = field(text, "Deposit made by")
        return self._txn(
            email,
            account_hint=last_digits(field(text, "Account ending in")),
            # Drop the trailing masked account (e.g. "x1234"); it adds noise to matching.
            merchant_raw=_ACCOUNT_SUFFIX.sub("", payer) if payer else None,
            amount=amount,
            direction="credit",
            alert_type="other",
            occurred_at=occurred_at(parse_date(field(text, "Date")), email.received_at).astimezone(
                UTC
            ),
        )

    def _preauth_payment(self, email: RawEmail, text: str) -> AlertTransaction | None:
        amount = money(field(text, "Amount"))
        if amount is None:
            return None
        return self._txn(
            email,
            account_hint=last_digits(field(text, "Account Ending In")),
            merchant_raw=field(text, "Payment To"),
            amount=amount,
            direction="debit",
            alert_type="payment",
            occurred_at=occurred_at(parse_date(field(text, "Date")), email.received_at).astimezone(
                UTC
            ),
        )

    def _zelle_sent(self, email: RawEmail, text: str, recipient: str) -> AlertTransaction | None:
        amount = money(field(text, "Amount"))
        if amount is None:
            return None
        return self._txn(
            email,
            account_hint=last_digits(field(text, "From Account")),
            merchant_raw=recipient,
            amount=amount,
            direction="debit",
            alert_type="payment",
            occurred_at=occurred_at(
                parse_date(field(text, "Payment Date")), email.received_at
            ).astimezone(UTC),
        )


register(PncEmailParser())

for _subject, _reason in [
    (r"Online Banking Alerts profile changed", "pnc:alerts_profile_changed"),
    (r"new device was used to access", "pnc:new_device"),
    (r"Account linking update", "pnc:account_linking"),
    (r"available balance is less than", "pnc:low_balance_notice"),
]:
    register_ignore("pnc", SENDER.pattern, _subject, _reason)
