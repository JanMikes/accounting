"""Parsing of the Stripe report CSVs used for monthly settlements (docs/decisions/0009).

Column names follow Stripe's documented report schemas; anything unexpected raises.
"""

from __future__ import annotations

import csv
import io
from decimal import Decimal, InvalidOperation

from accounting.domain.errors import ValidationError
from accounting.domain.income.platform import ActivityRow, PayoutRow

BALANCE_SUMMARY = "balance.summary.1"
ACTIVITY_ITEMIZED = "balance_change_from_activity.itemized.7"
PAYOUT_RECONCILIATION = "payout_reconciliation.itemized.7"
FEE_TAX_INVOICE = "all_fees.vat_invoice_v2.summarized.2"


def _rows(content: bytes, name: str, required: set[str]) -> list[dict[str, str]]:
    text = content.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    missing = required - set(reader.fieldnames or ())
    if missing:
        raise ValidationError(f"{name}: missing columns {', '.join(sorted(missing))}")
    return list(reader)


def _dec(value: str, name: str) -> Decimal:
    try:
        return Decimal(value.strip() or "0")
    except InvalidOperation as exc:
        raise ValidationError(f"{name}: not a number: {value!r}") from exc


def parse_summary(content: bytes) -> tuple[dict[str, Decimal], str]:
    rows = _rows(content, BALANCE_SUMMARY, {"category", "net_amount", "currency"})
    summary: dict[str, Decimal] = {}
    for r in rows:
        if not r["currency"].strip() and _dec(r["net_amount"], BALANCE_SUMMARY) != 0:
            raise ValidationError(f"{BALANCE_SUMMARY}: non-zero {r['category']} without currency")
    currencies = {r["currency"].lower() for r in rows if r["currency"].strip()}
    if len(currencies) > 1:
        raise ValidationError(f"{BALANCE_SUMMARY}: expected one currency, got {currencies}")
    if not currencies:
        currencies = {"czk"}  # an empty month (account just opened): all lines zero
    for r in rows:
        if r["category"] in summary:
            raise ValidationError(f"{BALANCE_SUMMARY}: duplicate category {r['category']}")
        summary[r["category"]] = _dec(r["net_amount"], BALANCE_SUMMARY)
    return summary, currencies.pop()


def parse_activity(content: bytes) -> list[ActivityRow]:
    rows = _rows(
        content, ACTIVITY_ITEMIZED, {"reporting_category", "currency", "gross", "fee", "net"}
    )
    return [
        ActivityRow(
            category=r["reporting_category"],
            currency=r["currency"].lower(),
            gross=_dec(r["gross"], ACTIVITY_ITEMIZED),
            fee=_dec(r["fee"], ACTIVITY_ITEMIZED),
            net=_dec(r["net"], ACTIVITY_ITEMIZED),
        )
        for r in rows
    ]


def parse_payouts(content: bytes) -> list[PayoutRow]:
    rows = _rows(content, PAYOUT_RECONCILIATION, {"automatic_payout_id", "currency", "net"})
    return [
        PayoutRow(
            payout_id=r["automatic_payout_id"],
            currency=r["currency"].lower(),
            net=_dec(r["net"], PAYOUT_RECONCILIATION),
        )
        for r in rows
    ]


def parse_fee_invoice(content: bytes) -> tuple[Decimal, Decimal]:
    """Totals of the platform's monthly fee tax invoice: (amount, tax)."""
    rows = _rows(content, FEE_TAX_INVOICE, {"amount", "tax"})
    amount = sum((_dec(r["amount"], FEE_TAX_INVOICE) for r in rows), Decimal(0))
    tax = sum((_dec(r["tax"], FEE_TAX_INVOICE) for r in rows), Decimal(0))
    return amount, tax
