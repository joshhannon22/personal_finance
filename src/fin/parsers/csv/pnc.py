"""PNC checking (Virtual Wallet) CSV export.

Header: Transaction Date,Transaction Description,Amount,Category
Amount: '+ $1234.56' (credit) / '- $9' (debit). Date: YYYY-MM-DD.
Pending rows look like 'PENDING - MM/DD/YYYY' with Category 'PENDING'; they are skipped in
silver because their content changes when they post (email alerts cover them meanwhile).
No transaction id column, so the importer builds a content key + occurrence index.
"""

from __future__ import annotations

from datetime import date

from fin.models import CsvTransaction
from fin.money import parse_amount
from fin.parsers.csv import register

HEADER = ["Transaction Date", "Transaction Description", "Amount", "Category"]


class PncCsvParser:
    name = "pnc_csv"
    institution = "pnc"
    PARSER_VERSION = 1

    def matches_header(self, header: list[str]) -> bool:
        return [h.strip() for h in header] == HEADER

    def parse_row(self, row: dict[str, str], account_hint: str | None) -> CsvTransaction | None:
        raw_date = row["Transaction Date"].strip()
        category = row["Category"].strip()
        if raw_date.upper().startswith("PENDING") or category.upper() == "PENDING":
            return None
        signed = parse_amount(row["Amount"])
        return CsvTransaction(
            institution=self.institution,
            account_hint=account_hint,
            posted_date=date.fromisoformat(raw_date),
            description_raw=" ".join(row["Transaction Description"].split()),
            amount=abs(signed),
            direction="credit" if signed > 0 else "debit",
            csv_category=category or None,
            natural_ref=None,
        )


register(PncCsvParser())
