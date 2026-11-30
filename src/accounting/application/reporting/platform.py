"""Overview of platform income (Stripe) — shown NEXT TO invoice statistics, never summed into
them (docs/decisions/0009)."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal

from accounting.domain.income.platform import PlatformMonth
from accounting.localization.cs import MONTH_NAMES

ZERO = Decimal(0)


@dataclass
class PlatformBucket:
    key: str  # "2026" or "2026-10"
    label: str
    gross: Decimal = ZERO
    fees: Decimal = ZERO
    net: Decimal = ZERO
    payouts: Decimal = ZERO
    refunds: Decimal = ZERO
    charge_count: int = 0
    months: int = 0

    def add(self, m: PlatformMonth) -> None:
        self.gross += m.gross
        self.fees += m.fees
        self.net += m.net
        self.payouts += m.payouts
        self.refunds += m.refunds
        self.charge_count += m.charge_count
        self.months += 1


@dataclass
class PlatformOverview:
    platform: str
    currency: str
    total: PlatformBucket
    by_year: list[PlatformBucket] = field(default_factory=list)
    by_month: list[PlatformBucket] = field(default_factory=list)  # filtered by `year`
    last_period: str | None = None


def build_platform_overview(
    months: Iterable[PlatformMonth], platform: str, year: int | None = None
) -> PlatformOverview | None:
    own = sorted((m for m in months if m.platform == platform), key=lambda m: m.period)
    if not own:
        return None
    currency = own[0].currency
    total = PlatformBucket("total", "Celkem")
    years: dict[int, PlatformBucket] = {}
    by_month: list[PlatformBucket] = []
    for m in own:
        total.add(m)
        years.setdefault(m.period.year, PlatformBucket(str(m.period.year), str(m.period.year))).add(
            m
        )
        if year is None or m.period.year == year:
            bucket = PlatformBucket(
                str(m.period), f"{MONTH_NAMES[m.period.month - 1]} {m.period.year}"
            )
            bucket.add(m)
            by_month.append(bucket)
    return PlatformOverview(
        platform=platform,
        currency=currency,
        total=total,
        by_year=[years[y] for y in sorted(years)],
        by_month=by_month,
        last_period=str(own[-1].period),
    )
