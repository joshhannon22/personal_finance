from __future__ import annotations

import pytest

from fin.normalize import merchant_key, normalize_merchant


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("TST* EXAMPLE BISTRO       NEW YORK NY", "Example Bistro"),
        ("EXAMPLE BISTRO NEW YORK NY", "Example Bistro"),
        ("STARBUCKS STORE 01234 NEW YORK NY", "Starbucks"),
        ("SQ *EXAMPLE COFFEE BROOKLYN NY", "Example Coffee"),
        ("PAYPAL *EXAMPLESHOP", "Exampleshop"),
        ("AplPay EXAMPLE OUTFITTERS", "Example Outfitters"),
        ("AMAZON.COM          AMZN.COM/BILL WA", "Amazon.Com"),
        ("EXAMPLE GROCER #0042", "Example Grocer"),
        ("UBER   *TRIP            HELP.UBER.COM CA", "Uber"),
        ("TACO BELL 739NEW YORK NY", "Taco Bell"),
        ("URBANOUTFITTEPHILADELPHIA PA", "Urbanoutfitte"),
        ("STARBUCKS-- WA", "Starbucks"),
        (None, None),
        ("", None),
    ],
)
def test_normalize(raw: str | None, expected: str | None) -> None:
    assert normalize_merchant(raw) == expected


def test_key() -> None:
    assert merchant_key("TST* Example-Bistro #12") == merchant_key("EXAMPLE BISTRO")


def test_map_word_boundary() -> None:
    from decimal import Decimal
    from pathlib import Path

    from fin.categorize import TxnFacts, load_categorizer

    cat = load_categorizer(Path("/nonexistent/rules.yaml"))

    def f(raw: str) -> TxnFacts:
        return TxnFacts("amex", raw, None, Decimal("5"), "debit", None)

    assert cat.map_category(f("AplPay CVS/PHARMACY NEW YORK NY")) == "Health/Fitness"
    assert cat.map_category(f("MACY'S 34TH ST")) == "Clothing"
    assert cat.map_category(f("AMEX EPAYMENT ACH PMT")) == "Transfers"
