"""CSV parser registry. One module per institution; register with @register."""

from __future__ import annotations

from typing import Protocol

from fin.models import CsvTransaction


class CsvParser(Protocol):
    name: str
    institution: str
    PARSER_VERSION: int

    def matches_header(self, header: list[str]) -> bool: ...

    def parse_row(self, row: dict[str, str], account_hint: str | None) -> CsvTransaction | None:
        """Return a transaction, or None for rows that must be skipped (e.g. pending)."""
        ...


REGISTRY: dict[str, CsvParser] = {}


def register(parser: CsvParser) -> CsvParser:
    REGISTRY[parser.institution] = parser
    return parser


def find_parser(header: list[str], institution_hint: str | None = None) -> CsvParser | None:
    if institution_hint and institution_hint in REGISTRY:
        p = REGISTRY[institution_hint]
        if p.matches_header(header):
            return p
    return next((p for p in REGISTRY.values() if p.matches_header(header)), None)


# Import modules so they self-register.
from fin.parsers.csv import amex, pnc  # noqa: E402, F401
