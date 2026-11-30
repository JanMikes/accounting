"""Platform income (Stripe): reconciliation rules, CSV parsing, turnover (ADR 0009)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from accounting.application.income import stripe_reports as sr
from accounting.application.reporting.turnover import build_turnover
from accounting.domain.errors import ValidationError
from accounting.domain.income.platform import (
    ActivityRow,
    PayoutRow,
    PlatformMonth,
    ReconciliationError,
    check_continuity,
    reconcile_month,
)
from accounting.domain.shared.periods import YearMonth
from tests.stripe_fakes import FakeMonth, month_reports

D = Decimal
JAN = YearMonth(2026, 1)


def build(
    month: FakeMonth, start: str = "0", tamper: dict[str, bytes] | None = None
) -> PlatformMonth:
    files, _ = month_reports(D(start), month)
    files.update(tamper or {})
    summary, currency = sr.parse_summary(files[sr.BALANCE_SUMMARY])
    return reconcile_month(
        platform="stripe",
        account_id="acct_TEST",
        period=JAN,
        summary=summary,
        summary_currency=currency,
        activity=sr.parse_activity(files[sr.ACTIVITY_ITEMIZED]),
        payouts=sr.parse_payouts(files[sr.PAYOUT_RECONCILIATION]),
        fee_invoice=sr.parse_fee_invoice(files[sr.FEE_TAX_INVOICE]),
    )


def test_month_reconciles_with_refunds_and_platform_fees() -> None:
    m = build(
        FakeMonth(
            charges=[("100.00", "3.50"), ("250.00", "6.25")],
            refunds=["20.00"],
            platform_fee="12.00",
            payouts=["200.00"],
        ),
        start="50.00",
    )
    assert m.gross == D("330.00")  # charges − refund, platform fee is a fee
    assert m.fees == D("21.75")
    assert m.net == D("308.25")
    assert m.payouts == D("200.00") and m.payout_count == 1
    assert m.ending_balance == D("158.25")
    assert (m.charge_count, m.refunds) == (2, D("20.00"))
    assert m.fee_invoice_amount == D("21.75") and m.fee_invoice_tax == D("0.00")


def test_itemized_mismatch_is_refused() -> None:
    files, _ = month_reports(D(0), FakeMonth(charges=[("100.00", "3.00")]))
    broken = files[sr.ACTIVITY_ITEMIZED].replace(b'"97.00"', b'"96.00"')
    with pytest.raises(ReconciliationError, match="itemized net"):
        build(FakeMonth(charges=[("100.00", "3.00")]), tamper={sr.ACTIVITY_ITEMIZED: broken})


def test_payout_mismatch_and_unknown_category_are_refused() -> None:
    month = FakeMonth(charges=[("100.00", "3.00")], payouts=["50.00"])
    files, _ = month_reports(D(0), month)
    with pytest.raises(ReconciliationError, match="payout reconciliation"):
        build(month, tamper={sr.PAYOUT_RECONCILIATION: files[sr.PAYOUT_RECONCILIATION].replace(b'"50.00"', b'"40.00"')})  # fmt: skip
    odd = files[sr.BALANCE_SUMMARY] + b'"contributions","x","0.00","czk"\n'
    with pytest.raises(ReconciliationError, match="unexpected summary categories"):
        build(month, tamper={sr.BALANCE_SUMMARY: odd})


def test_parsing_rejects_missing_columns_and_mixed_currency() -> None:
    with pytest.raises(ValidationError, match="missing columns"):
        sr.parse_activity(b'"gross","fee"\n"1","0"\n')
    with pytest.raises(ValidationError, match="one currency"):
        sr.parse_summary(b'"category","net_amount","currency"\n"a","1","czk"\n"b","1","eur"\n')
    summary, currency = sr.parse_summary(  # a zero line without currency (empty month) is fine
        b'"category","net_amount","currency"\n"starting_balance","0.00",""\n"activity","5","czk"\n'
    )
    assert currency == "czk" and summary["activity"] == D(5)
    with pytest.raises(ValidationError, match="without currency"):
        sr.parse_summary(b'"category","net_amount","currency"\n"activity","5",""\n')


def test_continuity_between_months() -> None:
    jan = build(FakeMonth(charges=[("100.00", "3.00")]))
    feb_ok = reconcile_month(
        platform="stripe", account_id="acct_TEST", period=JAN.next(),
        summary={"starting_balance": D("97.00"), "activity_gross": D(0), "activity_fee": D(0),
                 "activity": D(0), "payouts": D(0), "ending_balance": D("97.00")},
        summary_currency="czk", activity=[], payouts=[], fee_invoice=None,
    )  # fmt: skip
    check_continuity(jan, feb_ok)
    feb_bad = reconcile_month(
        platform="stripe", account_id="acct_TEST", period=JAN.next(),
        summary={"starting_balance": D("90.00"), "activity_gross": D(0), "activity_fee": D(0),
                 "activity": D(0), "payouts": D(0), "ending_balance": D("90.00")},
        summary_currency="czk", activity=[], payouts=[], fee_invoice=None,
    )  # fmt: skip
    with pytest.raises(ReconciliationError, match="opening"):
        check_continuity(jan, feb_bad)


def test_activity_rows_and_payout_rows_are_plain_values() -> None:
    assert ActivityRow("charge", "czk", D(1), D(0), D(1)).net == 1
    assert PayoutRow("po_1", "czk", D(1)).payout_id == "po_1"


def test_turnover_rolling_and_calendar_year() -> None:
    from tests.unit.test_invoice import invoice

    stripe_month = build(FakeMonth(charges=[("1000.00", "30.00")]))  # January 2026
    invoices = [
        invoice("20250001", issue=date(2025, 2, 10)),
        invoice("20260001", issue=date(2026, 2, 1)),
    ]
    t = build_turnover(invoices, [stripe_month], today=date(2026, 2, 15))
    per = {str(m.period): m for m in t.months}
    assert per["2026-01"].platform == D(1000) and per["2026-02"].invoiced == invoices[1].total
    assert t.year_to_date == D(1000) + invoices[1].total
    assert t.rolling_12 == D(1000) + invoices[1].total  # February 2025 fell out of the window
    assert str(t.rolling_12_from) == "2025-03"
    assert t.registration_threshold == D(2_000_000)
    assert t.platform_until == YearMonth(2026, 1)
