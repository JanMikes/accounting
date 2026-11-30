"""Overview statistics: totals per year, per month, per client, rolling 12 months.

Rules (docs/domain.md#statistics):
- Statistics count invoices by *issue date* (accrual view, not cash received).
- Only one currency is summed at a time (default CZK); invoices in other currencies are counted
  in `excluded_other_currency` and never mixed in.
- External numbers (stubs without details) are not invoices and never appear here.
- Rolling 12 months = issue date in the window (today − 1 year, today].
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from accounting.domain.invoicing.invoice import Invoice
from accounting.domain.shared.periods import YearMonth


@dataclass(frozen=True, slots=True)
class Bucket:
    key: str  # '2026', '2026-03' or a client id
    label: str
    total: Decimal
    count: int


@dataclass(frozen=True, slots=True)
class MonthClientCell:
    period: str  # 'YYYY-MM'
    client_id: str
    total: Decimal


@dataclass(frozen=True, slots=True)
class Overview:
    currency: str
    total: Decimal
    count: int
    rolling_12m_total: Decimal
    rolling_12m_count: int
    rolling_12m_from: date
    by_year: tuple[Bucket, ...]
    by_month: tuple[Bucket, ...]
    by_client: tuple[Bucket, ...]
    by_month_client: tuple[MonthClientCell, ...]
    excluded_other_currency: int


def _one_year_before(day: date) -> date:
    try:
        return day.replace(year=day.year - 1)
    except ValueError:  # 29 February
        return day.replace(year=day.year - 1, day=28)


def build_overview(
    invoices: Iterable[Invoice],
    *,
    today: date,
    currency: str = "CZK",
    client_id: str | None = None,
    year: int | None = None,
) -> Overview:
    all_invoices = [i for i in invoices if client_id is None or i.client_id == client_id]
    same_currency = [i for i in all_invoices if i.currency == currency]
    excluded = len(all_invoices) - len(same_currency)

    window_start = _one_year_before(today)
    rolling = [i for i in same_currency if window_start < i.issue_date <= today]

    in_scope = [i for i in same_currency if year is None or i.issue_date.year == year]

    years: dict[int, list[Invoice]] = defaultdict(list)
    for inv in same_currency:  # year buckets ignore the year filter: they ARE the year view
        years[inv.issue_date.year].append(inv)

    months: dict[YearMonth, list[Invoice]] = defaultdict(list)
    for inv in in_scope:
        months[YearMonth.of(inv.issue_date)].append(inv)
    month_keys = _month_range(year, list(months))

    clients: dict[str, list[Invoice]] = defaultdict(list)
    for inv in in_scope:
        clients[inv.client_id].append(inv)

    cells: dict[tuple[YearMonth, str], Decimal] = defaultdict(Decimal)
    for inv in in_scope:
        cells[(YearMonth.of(inv.issue_date), inv.client_id)] += inv.total

    return Overview(
        currency=currency,
        total=_sum(in_scope),
        count=len(in_scope),
        rolling_12m_total=_sum(rolling),
        rolling_12m_count=len(rolling),
        rolling_12m_from=window_start,
        by_year=tuple(
            Bucket(str(y), str(y), _sum(items), len(items)) for y, items in sorted(years.items())
        ),
        by_month=tuple(
            Bucket(str(m), str(m), _sum(months.get(m, [])), len(months.get(m, [])))
            for m in month_keys
        ),
        by_client=tuple(
            sorted(
                (
                    Bucket(cid, _latest_name(items), _sum(items), len(items))
                    for cid, items in clients.items()
                ),
                key=lambda b: b.total,
                reverse=True,
            )
        ),
        by_month_client=tuple(
            MonthClientCell(str(m), cid, total) for (m, cid), total in sorted(cells.items())
        ),
        excluded_other_currency=excluded,
    )


def _sum(invoices: Iterable[Invoice]) -> Decimal:
    return sum((i.total for i in invoices), Decimal(0))


def _latest_name(invoices: list[Invoice]) -> str:
    return max(invoices, key=lambda i: i.number).client.name


def _month_range(year: int | None, present: list[YearMonth]) -> list[YearMonth]:
    """All 12 months of the selected year, or every month from first to last invoice."""
    if year is not None:
        return [YearMonth(year, m) for m in range(1, 13)]
    if not present:
        return []
    current, last = min(present), max(present)
    result = []
    while current <= last:
        result.append(current)
        current = current.next()
    return result
