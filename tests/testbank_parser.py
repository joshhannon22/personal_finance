"""A synthetic parser for a fictional bank. Exercises the registry/parse/golden harness only;
it is NOT a model of any real institution's email format."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from fin.models import AlertTransaction, RawEmail

_RE = re.compile(
    r"Card ending (?P<last4>\d{4}) was used for \$(?P<amt>[\d,]+\.\d{2}) at (?P<merchant>.+?) "
    r"on (?P<when>\d{2}/\d{2}/\d{4} \d{1,2}:\d{2} [AP]M)"
)


class TestBankParser:
    __test__ = False
    name = "testbank_email"
    institution = "testbank"
    PARSER_VERSION = 1

    def matches(self, email: RawEmail) -> bool:
        return (email.from_addr or "").endswith("@testbank.test")

    def parse(self, email: RawEmail) -> AlertTransaction | None:
        m = _RE.search(email.body_text or "")
        if not m:
            return None
        when = datetime.strptime(m["when"], "%m/%d/%Y %I:%M %p").replace(
            tzinfo=ZoneInfo("America/New_York")
        )
        return AlertTransaction(
            source_message_id=email.message_id,
            institution=self.institution,
            account_hint=m["last4"],
            merchant_raw=m["merchant"],
            amount=Decimal(m["amt"].replace(",", "")),
            direction="debit",
            alert_type="purchase",
            occurred_at=when.astimezone(UTC),
            parser_name=self.name,
            parser_version=self.PARSER_VERSION,
            parsed_at=datetime.now(UTC),
        )
