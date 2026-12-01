"""Email parser registry.

Each institution module defines a parser with `name`, `institution`, `PARSER_VERSION`,
`matches(email) -> bool` and `parse(email) -> AlertTransaction | None`, and registers it.

Only parsers built from a real sample in data/samples/emails/<institution>/ are registered.
As of v1 there are no samples, so the registry is empty and known senders quarantine with
`no_parser:<institution>` (see HANDOFF.md).
"""

from __future__ import annotations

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


# Institution parser modules are imported here once they exist, e.g.:
# from fin.parsers.email import pnc
