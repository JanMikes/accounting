from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest

from accounting.domain.errors import ValidationError
from accounting.domain.invoicing.invoice import Invoice, LineItem
from accounting.domain.invoicing.numbering import InvoiceNumber
from accounting.domain.invoicing.recurring import next_service_period
from accounting.domain.shared.periods import YearMonth
from tests.conftest import make_clients, make_supplier


def invoice(
    number: str = "20260001",
    issue: date = date(2026, 3, 10),
    due: date | None = None,
    items: tuple[LineItem, ...] = (LineItem("Práce", Decimal(1000)),),
    client_id: str = "acme",
    currency: str = "CZK",
    period: YearMonth | None = None,
) -> Invoice:
    supplier = make_supplier()
    client = next(c for c in make_clients() if c.id == client_id)
    return Invoice(
        number=InvoiceNumber.parse(number),
        supplier_id=supplier.id,
        client_id=client.id,
        supplier=supplier.snapshot(),
        client=client.snapshot(),
        issue_date=issue,
        due_date=due or issue,
        items=items,
        bank_account=supplier.bank_account,
        currency=currency,
        service_period=period,
    )


def test_total_sums_items_with_quantities() -> None:
    inv = invoice(
        items=(LineItem("A", Decimal("3000")), LineItem("B", Decimal("333.335"), Decimal(3)))
    )
    assert inv.total == Decimal("4000.01")  # 3 × 333.335 = 1000.005 → 1000.01


def test_variable_symbol_is_the_number() -> None:
    assert invoice("20260007").variable_symbol == "20260007"


def test_payment_request_carries_symbols_and_message() -> None:
    request = invoice("20260007").payment_request()
    assert request is not None
    assert request.variable_symbol == "20260007"
    assert request.constant_symbol == "0308"
    assert request.message == "Faktura 20260007"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"items": ()},
        {"due": date(2026, 3, 9)},
        {"number": "20250001"},  # number year must match issue year
    ],
)
def test_invariants(kwargs: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        invoice(**kwargs)  # type: ignore[arg-type]


@pytest.mark.parametrize("price,qty", [(Decimal(0), Decimal(1)), (Decimal(10), Decimal(0))])
def test_line_item_requires_positive_values(price: Decimal, qty: Decimal) -> None:
    with pytest.raises(ValidationError):
        LineItem("X", price, qty)


def test_amend_records_old_and_new_values() -> None:
    original = invoice(due=date(2026, 3, 20))
    at = datetime(2026, 3, 11, 9, 0)
    amended = original.amend(
        at=at,
        reason="Klient požádal",
        due_date=date(2026, 3, 24),
        items=(LineItem("Práce", Decimal(800)),),
    )
    assert amended.due_date == date(2026, 3, 24)
    assert amended.total == Decimal(800)
    (entry,) = amended.amendments
    assert entry.reason == "Klient požádal"
    assert {c.field for c in entry.changes} == {"due_date", "items"}
    assert next(c for c in entry.changes if c.field == "due_date").old == "2026-03-20"
    assert original.amendments == ()  # original untouched (immutable)


def test_amend_requires_reason_and_a_change() -> None:
    with pytest.raises(ValidationError):
        invoice().amend(at=datetime(2026, 1, 1), reason=" ", note="x")
    with pytest.raises(ValidationError, match="Nothing to amend"):
        invoice().amend(at=datetime(2026, 1, 1), reason="r")


def test_next_service_period() -> None:
    today = date(2026, 11, 20)
    assert next_service_period([], today) == YearMonth(2026, 11)
    history = [
        invoice("20260001", period=YearMonth(2026, 9)),
        invoice("20260002", period=YearMonth(2026, 10)),
        invoice("20260003"),
    ]
    assert next_service_period(history, today) == YearMonth(2026, 11)
    december = [invoice("20260004", period=YearMonth(2026, 12))]
    assert next_service_period(december, today) == YearMonth(2027, 1)


def test_recurring_description_uses_czech_month() -> None:
    client = next(c for c in make_clients() if c.id == "retainer")
    assert client.recurring is not None
    assert client.recurring.describe(YearMonth(2026, 10)) == "Měsíční podpora (Říjen 2026)"


def test_client_loose_matching_ignores_case_and_diacritics() -> None:
    client = next(c for c in make_clients() if c.id == "retainer")
    assert client.matches("pausal")
    assert client.matches("pau")
    assert client.matches("22222222")
    assert not client.matches("acme")
