from __future__ import annotations

import pytest

from fin.normalize import merchant_key, normalize_merchant


def fw(merchant: str, city: str, state: str) -> str:
    """Amex fixed-width description: 20-char merchant, 20-char city, 2-char state."""
    return f"{merchant[:20]:<20}{city[:20]:<20}{state}"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("TST* EXAMPLE BISTRO       NEW YORK NY", "Example Bistro"),
        ("EXAMPLE BISTRO NEW YORK NY", "Example Bistro"),
        ("STARBUCKS STORE 01234 NEW YORK NY", "Starbucks"),
        ("SQ *EXAMPLE COFFEE BROOKLYN NY", "Example Coffee"),
        ("PAYPAL *EXAMPLESHOP", "Exampleshop"),
        ("AplPay EXAMPLE OUTFITTERS", "Example Outfitters"),
        ("AMAZON.COM          AMZN.COM/BILL WA", "Amazon"),
        ("EXAMPLE GROCER #0042", "Example Grocer"),
        ("UBER   *TRIP            HELP.UBER.COM CA", "Uber"),
        ("TACO BELL 739NEW YORK NY", "Taco Bell"),
        ("URBANOUTFITTEPHILADELPHIA PA", "Urban Outfitters"),
        ("STARBUCKS-- WA", "Starbucks"),
        # Amex fixed-width layout (20-char merchant, 20-char city, 2-char state).
        (fw("AplPay EX CLEANER 74", "NEW YORK", "NY"), "Ex Cleaner"),
        (fw("AplPay MORTON WILLIA", "NEW YORK", "NY"), "Morton Williams"),
        (fw("WHOLE FOODS HOU 1023", "866-216-1072", "DE"), "Whole Foods"),
        (fw("AplPay TST* EXAMPLE", "NEW YORK", "NY"), "Example"),
        (fw("TST* EXAMPLE 0000463", "NEW YORK", "NY"), "Example"),
        (fw("AplPay SP EXAMPL CLO", "LOS ANGELES", "CA"), "Exampl Clo"),
        (fw("AplPay 2ND AVE GOURM", "MANHATTAN", "NY"), "2nd Ave Gourm"),
        (fw("AplPay EXAMPLE CO", "855-280-0278", "CA"), "Example Co"),
        ("MOBILE PAYMENT - THANK YOU", "Mobile Payment - Thank You"),
        ("VENMO PAYMENT ACH WEB xxxxxxxxx1234", "Venmo Payment Ach Web"),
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
