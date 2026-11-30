"""Turnover for the VAT-registration check: the issuer's own invoices + platform income (gross),
per month, rolling 12 months and calendar year to date. Read-only, per profile."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from accounting.domain.income.platform import PlatformMonth
from accounting.domain.income.vat_threshold import IMMEDIATE_THRESHOLD, REGISTRATION_THRESHOLD
from accounting.domain.invoicing.invoice import Invoice
from accounting.domain.shared.periods import YearMonth

ZERO = Decimal(0)


@dataclass(frozen=True, slots=True)
class TurnoverMonth:
    period: YearMonth
    invoiced: Decimal
    platform: Decimal
    rolling_12: Decimal  # total of the 12 months ending with this one

    @property
    def total(self) -> Decimal:
        return self.invoiced + self.platform


@dataclass(frozen=True, slots=True)
class Turnover:
    currency: str
    months: tuple[TurnoverMonth, ...]  # from the first activity to the current month
    year: int
    year_to_date: Decimal
    rolling_12: Decimal  # ending with the current month
    rolling_12_from: YearMonth
    rolling_12_peak: TurnoverMonth | None
    platform_until: YearMonth | None  # platform data is complete up to this month
    registration_threshold: Decimal = REGISTRATION_THRESHOLD
    immediate_threshold: Decimal = IMMEDIATE_THRESHOLD


def _back(period: YearMonth, months: int) -> YearMonth:
    index = period.year * 12 + period.month - 1 - months
    return YearMonth(index // 12, index % 12 + 1)


def build_turnover(
    invoices: Iterable[Invoice],
    platform_months: Iterable[PlatformMonth],
    today: date,
    currency: str = "CZK",
) -> Turnover:
    invoiced: dict[YearMonth, Decimal] = {}
    for inv in invoices:
        if inv.currency == currency:
            key = YearMonth.of(inv.issue_date)
            invoiced[key] = invoiced.get(key, ZERO) + inv.total
    platform: dict[YearMonth, Decimal] = {}
    platform_until: YearMonth | None = None
    for m in platform_months:
        if m.currency.upper() == currency:
            platform[m.period] = platform.get(m.period, ZERO) + m.gross
            platform_until = max(platform_until, m.period) if platform_until else m.period
    current = YearMonth.of(today)
    first = min([*invoiced, *platform, current])
    periods: list[YearMonth] = []
    period = first
    while period <= current:
        periods.append(period)
        period = period.next()
    totals = {p: invoiced.get(p, ZERO) + platform.get(p, ZERO) for p in periods}
    months = tuple(
        TurnoverMonth(
            period=p,
            invoiced=invoiced.get(p, ZERO),
            platform=platform.get(p, ZERO),
            rolling_12=sum((totals.get(_back(p, k), ZERO) for k in range(12)), ZERO),
        )
        for p in periods
    )
    latest = months[-1]
    return Turnover(
        currency=currency,
        months=months,
        year=today.year,
        year_to_date=sum((m.total for m in months if m.period.year == today.year), ZERO),
        rolling_12=latest.rolling_12,
        rolling_12_from=_back(current, 11),
        rolling_12_peak=max(months, key=lambda m: m.rolling_12) if months else None,
        platform_until=platform_until,
    )
