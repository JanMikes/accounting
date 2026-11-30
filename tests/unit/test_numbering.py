from __future__ import annotations

from datetime import date

import pytest

from accounting.domain.errors import ValidationError
from accounting.domain.invoicing.numbering import InvoiceNumber, next_invoice_number


def nums(*values: str) -> list[InvoiceNumber]:
    return [InvoiceNumber.parse(v) for v in values]


def test_first_invoice_ever() -> None:
    assert str(next_invoice_number([], date(2026, 5, 1))) == "20260001"


def test_increments_highest_number_of_the_year() -> None:
    assert (
        str(next_invoice_number(nums("20260005", "20260042", "20260017"), date(2026, 6, 15)))
        == "20260043"
    )


def test_year_rollover_resets_sequence() -> None:
    assert str(next_invoice_number(nums("20260042"), date(2027, 1, 2))) == "20270001"


def test_year_comes_from_issue_date_not_today() -> None:
    # Issuing a late-December invoice in early January still continues the old year.
    assert str(next_invoice_number(nums("20260042"), date(2026, 12, 31))) == "20260043"


def test_external_numbers_block_reuse() -> None:
    # Numbers used outside the app are passed in alongside real invoices.
    assert str(next_invoice_number(nums("20260011", "20260012"), date(2026, 5, 1))) == "20260013"


def test_cannot_go_back_to_an_older_year() -> None:
    with pytest.raises(ValidationError, match="continues in 2027"):
        next_invoice_number(nums("20270001"), date(2026, 12, 31))


def test_series_exhaustion() -> None:
    with pytest.raises(ValidationError, match="exhausted"):
        next_invoice_number(nums("20269999"), date(2026, 6, 1))


@pytest.mark.parametrize("bad", ["2026001", "2026ABCD", "202600000", "20260000"])
def test_parse_rejects_malformed(bad: str) -> None:
    with pytest.raises(ValidationError):
        InvoiceNumber.parse(bad)


def test_ordering_and_str_roundtrip() -> None:
    assert InvoiceNumber.parse("20260010") > InvoiceNumber.parse("20260009")
    assert str(InvoiceNumber.parse(20260042)) == "20260042"
