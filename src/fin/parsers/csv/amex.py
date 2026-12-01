"""American Express activity CSV export.

Header: Date,Description,Amount,Extended Details,Appears On Your Statement As,Address,
        City/State,Zip Code,Country,Reference,Category
Sign: positive = charge (debit), negative = payment/refund/credit.
Date: MM/DD/YYYY (transaction date). Reference: quoted with a leading apostrophe, unique per txn.
Description is fixed width (20-char merchant, 20-char city, 2-char state). v2 keeps it
verbatim so normalization can slice the merchant field (v1 collapsed the spacing).
"""

from __future__ import annotations

from datetime import datetime

from fin.models import CsvTransaction
from fin.money import parse_amount
from fin.parsers.csv import register

HEADER = [
    "Date",
    "Description",
    "Amount",
    "Extended Details",
    "Appears On Your Statement As",
    "Address",
    "City/State",
    "Zip Code",
    "Country",
    "Reference",
    "Category",
]


class AmexCsvParser:
    name = "amex_csv"
    institution = "amex"
    PARSER_VERSION = 2

    def matches_header(self, header: list[str]) -> bool:
        return [h.strip() for h in header] == HEADER

    def parse_row(self, row: dict[str, str], account_hint: str | None) -> CsvTransaction | None:
        signed = parse_amount(row["Amount"])
        ref = row["Reference"].strip().strip("'").strip()
        return CsvTransaction(
            institution=self.institution,
            account_hint=account_hint,
            posted_date=datetime.strptime(row["Date"].strip(), "%m/%d/%Y").date(),
            description_raw=row["Description"].strip("\r\n"),
            amount=abs(signed),
            direction="debit" if signed > 0 else "credit",
            csv_category=row["Category"].strip() or None,
            natural_ref=ref or None,
        )


register(AmexCsvParser())
