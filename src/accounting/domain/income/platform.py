"""Income through a payment platform (Stripe): one reconciled settlement record per month.

Rules (docs/decisions/0009, docs/domain.md#platform-income):
- a month is stored only when the platform's reports reconcile — summary identities, itemized
  activity = summary, payouts = payout reconciliation;
- amounts are Decimal; `fees`, `payouts` and `refunds` are positive numbers (money that left);
- `gross` is customer activity before fees (payments minus refunds/disputes) — the headline
  income figure; `net` = gross − fees.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from accounting.domain.errors import ValidationError
from accounting.domain.shared.money import round_money
from accounting.domain.shared.periods import YearMonth

SUMMARY_CATEGORIES = frozenset(
    {
        "starting_balance",
        "activity_gross",
        "activity_fee",
        "activity",
        "payouts_gross",
        "payouts_fee",
        "payouts",
        "ending_balance",
    }
)
FEE_CATEGORIES = frozenset({"fee"})  # platform fees not tied to a payment (rows with gross only)
ZERO = Decimal(0)


class ReconciliationError(ValidationError):
    """The platform's reports do not add up — nothing may be stored."""


@dataclass(frozen=True, slots=True)
class ActivityRow:
    """One balance transaction from the itemized activity report."""

    category: str  # reporting_category: charge, refund, fee, …
    currency: str
    gross: Decimal
    fee: Decimal
    net: Decimal


@dataclass(frozen=True, slots=True)
class PayoutRow:
    """One balance transaction settled in a payout (payout reconciliation report)."""

    payout_id: str
    currency: str
    net: Decimal


@dataclass(frozen=True, slots=True)
class SourceFile:
    """A raw report archived next to the record (evidence; re-computable)."""

    report_type: str
    run_id: str
    path: str  # relative to the profile's book root
    sha256: str
    size: int


@dataclass(frozen=True, slots=True)
class PlatformMonth:
    platform: str  # "stripe"
    account_id: str
    period: YearMonth
    currency: str
    starting_balance: Decimal
    gross: Decimal
    fees: Decimal
    net: Decimal
    payouts: Decimal
    ending_balance: Decimal
    charge_count: int
    refunds: Decimal
    payout_count: int
    fee_invoice_amount: Decimal | None = None  # the platform's monthly fee tax invoice
    fee_invoice_tax: Decimal | None = None
    files: tuple[SourceFile, ...] = ()
    fetched_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.gross - self.fees != self.net:
            raise ReconciliationError(f"{self.period}: gross − fees ≠ net")
        if self.starting_balance + self.net - self.payouts != self.ending_balance:
            raise ReconciliationError(f"{self.period}: opening + net − payouts ≠ closing")


def _sum(values: Sequence[Decimal]) -> Decimal:
    return sum(values, ZERO)


def reconcile_month(
    *,
    platform: str,
    account_id: str,
    period: YearMonth,
    summary: Mapping[str, Decimal],
    summary_currency: str,
    activity: Sequence[ActivityRow],
    payouts: Sequence[PayoutRow],
    fee_invoice: tuple[Decimal, Decimal] | None,
    files: tuple[SourceFile, ...] = (),
    fetched_at: datetime | None = None,
) -> PlatformMonth:
    """Build a month from the platform's reports; raises ReconciliationError listing every
    identity that does not hold."""
    problems: list[str] = []
    unknown = set(summary) - SUMMARY_CATEGORIES
    if unknown:
        problems.append(f"unexpected summary categories: {', '.join(sorted(unknown))}")
    missing = {"starting_balance", "activity_gross", "activity_fee", "activity", "payouts"} - set(
        summary
    )
    if missing:
        problems.append(f"summary lacks: {', '.join(sorted(missing))}")
    currencies = {summary_currency} | {r.currency for r in activity} | {r.currency for r in payouts}
    if len(currencies) > 1:
        problems.append(f"more than one currency: {', '.join(sorted(currencies))}")
    if problems:
        raise ReconciliationError(f"{period}: " + "; ".join(problems))

    s = summary
    end = s.get("ending_balance", s["starting_balance"] + s["activity"] + s["payouts"])
    checks = [
        (
            "summary: gross + fees = activity",
            s["activity_gross"] + s["activity_fee"],
            s["activity"],
        ),
        (
            "summary: opening + activity + payouts = closing",
            s["starting_balance"] + s["activity"] + s["payouts"],
            end,
        ),
        ("itemized net = summary activity", _sum([r.net for r in activity]), s["activity"]),
        (
            "itemized gross (without fee rows) = summary gross",
            _sum([r.gross for r in activity if r.category not in FEE_CATEGORIES]),
            s["activity_gross"],
        ),
        ("payout reconciliation = summary payouts", _sum([r.net for r in payouts]), -s["payouts"]),
    ]
    for label, actual, expected in checks:
        if actual != expected:
            problems.append(f"{label}: {actual} ≠ {expected}")
    if problems:
        raise ReconciliationError(f"{period}: " + "; ".join(problems))

    return PlatformMonth(
        platform=platform,
        account_id=account_id,
        period=period,
        currency=summary_currency.upper(),
        starting_balance=s["starting_balance"],
        gross=s["activity_gross"],
        fees=-s["activity_fee"],
        net=s["activity"],
        payouts=-s["payouts"],
        ending_balance=end,
        charge_count=sum(1 for r in activity if r.category == "charge"),
        refunds=-_sum([r.gross for r in activity if r.category == "refund"]),
        payout_count=len({r.payout_id for r in payouts if r.payout_id}),
        fee_invoice_amount=round_money(fee_invoice[0]) if fee_invoice else None,
        fee_invoice_tax=round_money(fee_invoice[1]) if fee_invoice else None,
        files=files,
        fetched_at=fetched_at,
    )


def check_continuity(previous: PlatformMonth | None, month: PlatformMonth) -> None:
    """The opening balance of a month must equal the previous month's closing balance."""
    if previous is None:
        return
    if previous.period.next() != month.period:
        raise ReconciliationError(f"{month.period}: gap after {previous.period}")
    if previous.ending_balance != month.starting_balance:
        raise ReconciliationError(
            f"{month.period}: opening {month.starting_balance} ≠ closing of "
            f"{previous.period} {previous.ending_balance}"
        )
