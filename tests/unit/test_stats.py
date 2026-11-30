from __future__ import annotations

from datetime import date
from decimal import Decimal

from accounting.application.invoicing.queries import InvoiceFilter, filter_invoices
from accounting.application.reporting.stats import build_overview
from accounting.domain.invoicing.invoice import LineItem
from tests.unit.test_invoice import invoice


def amount(value: int) -> tuple[LineItem, ...]:
    return (LineItem("Práce", Decimal(value)),)


INVOICES = [
    invoice(
        "20250001", date(2025, 11, 20), items=amount(100)
    ),  # exactly 1 year before → outside window
    invoice("20250002", date(2025, 11, 21), items=amount(200)),  # first day inside the window
    invoice("20260001", date(2026, 3, 10), items=amount(1000), client_id="retainer"),
    invoice("20260002", date(2026, 3, 15), items=amount(500)),
    invoice("20260003", date(2026, 11, 20), items=amount(50), client_id="retainer"),
    invoice("20260004", date(2026, 11, 20), items=amount(999), currency="EUR"),
]
TODAY = date(2026, 11, 20)


def test_rolling_window_boundaries() -> None:
    o = build_overview(INVOICES, today=TODAY)
    assert o.rolling_12m_from == date(2025, 11, 20)
    assert o.rolling_12m_total == Decimal(200 + 1000 + 500 + 50)
    assert o.rolling_12m_count == 4


def test_other_currencies_are_excluded_not_mixed() -> None:
    o = build_overview(INVOICES, today=TODAY)
    assert o.total == Decimal(100 + 200 + 1000 + 500 + 50)
    assert o.excluded_other_currency == 1


def test_by_year_and_by_client() -> None:
    o = build_overview(INVOICES, today=TODAY)
    assert [(b.key, b.total, b.count) for b in o.by_year] == [
        ("2025", Decimal(300), 2),
        ("2026", Decimal(1550), 3),
    ]
    assert [(b.key, b.total) for b in o.by_client] == [
        ("retainer", Decimal(1050)),
        ("acme", Decimal(800)),
    ]


def test_year_filter_gives_twelve_months_and_scoped_totals() -> None:
    o = build_overview(INVOICES, today=TODAY, year=2026)
    assert len(o.by_month) == 12
    march = next(b for b in o.by_month if b.key == "2026-03")
    assert (march.total, march.count) == (Decimal(1500), 2)
    assert o.total == Decimal(1550)
    assert len(o.by_year) == 2  # the year view is never filtered
    cells = {(c.period, c.client_id): c.total for c in o.by_month_client}
    assert cells[("2026-03", "retainer")] == Decimal(1000)


def test_without_year_months_span_first_to_last_with_gaps_filled() -> None:
    o = build_overview(INVOICES, today=TODAY)
    keys = [b.key for b in o.by_month]
    assert keys[0] == "2025-11" and keys[-1] == "2026-11" and len(keys) == 13


def test_client_filter_applies_to_rolling_window_too() -> None:
    o = build_overview(INVOICES, today=TODAY, client_id="retainer")
    assert o.total == Decimal(1050)
    assert o.rolling_12m_total == Decimal(1050)


def test_empty_overview() -> None:
    o = build_overview([], today=TODAY)
    assert o.total == 0 and o.by_month == () and o.by_client == ()


def test_filter_invoices_newest_first_and_text_search() -> None:
    result = filter_invoices(INVOICES, InvoiceFilter(year=2026))
    assert [str(i.number) for i in result] == ["20260004", "20260003", "20260002", "20260001"]
    assert [str(i.number) for i in filter_invoices(INVOICES, InvoiceFilter(text="paušál"))] == [
        "20260003",
        "20260001",
    ]
