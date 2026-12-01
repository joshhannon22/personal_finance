"""Email parser registry.

Each institution module defines a parser with `name`, `institution`, `PARSER_VERSION`,
`matches(email) -> bool` and `parse(email) -> AlertTransaction | None`, and registers it.

Only parsers built from a real sample (data/samples/emails/<institution>/ or raw_emails) are
registered. Known-sender emails that no parser handles quarantine as `no_parser:<institution>`,
unless an ignore rule marks them as a non-transaction notice (statement ready, new device, ...).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Protocol

from fin.models import AlertTransaction, RawEmail


class EmailParser(Protocol):
    name: str
    institution: str
    PARSER_VERSION: int

    def matches(self, email: RawEmail) -> bool: ...

    def parse(self, email: RawEmail) -> AlertTransaction | None: ...


REGISTRY: list[EmailParser] = []

# Sender domains per institution. Used only to label quarantine reasons, never to parse.
KNOWN_SENDER_DOMAINS: dict[str, str] = {
    "americanexpress.com": "amex",
    "aexp.com": "amex",
    "pnc.com": "pnc",
}


@dataclass(frozen=True)
class IgnoreRule:
    institution: str
    sender: re.Pattern[str]
    subject: re.Pattern[str]
    reason: str


IGNORE_RULES: list[IgnoreRule] = []


def register_ignore(institution: str, sender_regex: str, subject_regex: str, reason: str) -> None:
    IGNORE_RULES.append(
        IgnoreRule(
            institution,
            re.compile(sender_regex, re.IGNORECASE),
            re.compile(subject_regex, re.IGNORECASE),
            reason,
        )
    )


def ignore_reason(email: RawEmail) -> str | None:
    for rule in IGNORE_RULES:
        if rule.sender.search(email.from_addr or "") and rule.subject.search(email.subject or ""):
            return rule.reason
    return None


def register(parser: EmailParser) -> EmailParser:
    if any(p.name == parser.name for p in REGISTRY):
        raise ValueError(f"duplicate email parser {parser.name}")
    REGISTRY.append(parser)
    return parser


def unregister(name: str) -> None:
    REGISTRY[:] = [p for p in REGISTRY if p.name != name]


def find_parser(email: RawEmail) -> EmailParser | None:
    return next((p for p in REGISTRY if p.matches(email)), None)


def institution_for_sender(from_addr: str | None) -> str | None:
    if not from_addr or "@" not in from_addr:
        return None
    domain = from_addr.rsplit("@", 1)[1].lower()
    for known, inst in KNOWN_SENDER_DOMAINS.items():
        if domain == known or domain.endswith("." + known):
            return inst
    return None


# Institution modules self-register on import.
from fin.parsers.email import amex, pnc  # noqa: E402, F401
