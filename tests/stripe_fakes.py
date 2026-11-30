"""A fictional Stripe for tests: report CSVs written from the documented column names, with
made-up numbers. Never derived from a real export (this repository is public)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal

from accounting.application.ports import ReportRequest, ReportResult

ACCOUNT = "acct_TESTFAKE0000001"
OTHER_ACCOUNT = "acct_TESTFAKE0000002"


@dataclass
class FakeMonth:
    """One month of activity: charges (gross, fee), a platform fee, payouts."""

    charges: list[tuple[str, str]]  # (gross, fee)
    platform_fee: str = "0.00"
    payouts: list[str] = field(default_factory=list)
    refunds: list[str] = field(default_factory=list)  # positive amounts refunded


def _csv(header: list[str], rows: list[list[str]]) -> bytes:
    lines = [",".join(f'"{h}"' for h in header)]
    lines += [",".join(f'"{v}"' for v in row) for row in rows]
    return ("\n".join(lines) + "\n").encode()


def month_reports(start: Decimal, m: FakeMonth) -> tuple[dict[str, bytes], Decimal]:
    """CSV contents per report type + the closing balance."""
    activity: list[list[str]] = []
    for i, (charge_gross, charge_fee) in enumerate(m.charges):
        net = Decimal(charge_gross) - Decimal(charge_fee)
        activity.append(
            [
                f"txn_c{i}",
                "2026-01-05",
                "2026-01-07",
                "czk",
                charge_gross,
                charge_fee,
                str(net),
                "charge",
                "Platba",
            ]
        )
    for i, amount in enumerate(m.refunds):
        activity.append(
            [
                f"txn_r{i}",
                "2026-01-06",
                "2026-01-06",
                "czk",
                f"-{amount}",
                "0.00",
                f"-{amount}",
                "refund",
                "Refundace",
            ]
        )
    if Decimal(m.platform_fee):
        activity.append(
            [
                "txn_f",
                "2026-01-31",
                "2026-01-31",
                "czk",
                f"-{m.platform_fee}",
                "0.00",
                f"-{m.platform_fee}",
                "fee",
                "Billing",
            ]
        )
    gross = sum((Decimal(r[4]) for r in activity if r[7] != "fee"), Decimal(0))
    net = sum((Decimal(r[6]) for r in activity), Decimal(0))
    fees = gross - net
    payouts = sum((Decimal(p) for p in m.payouts), Decimal(0))
    end = start + net - payouts
    summary = _csv(
        ["category", "description", "net_amount", "currency"],
        [
            ["starting_balance", "Starting balance", f"{start:.2f}", "czk"],
            ["activity_gross", "Account activity before fees", f"{gross:.2f}", "czk"],
            ["activity_fee", "Less fees", f"{-fees:.2f}", "czk"],
            ["activity", "Activity", f"{net:.2f}", "czk"],
            ["payouts_gross", "Payouts to bank", f"{-payouts:.2f}", "czk"],
            ["payouts_fee", "Payout fees", "0.00", "czk"],
            ["payouts", "Total payouts", f"{-payouts:.2f}", "czk"],
            ["ending_balance", "Ending balance", f"{end:.2f}", "czk"],
        ],
    )
    activity_csv = _csv(
        ["balance_transaction_id", "created", "available_on", "currency", "gross", "fee", "net",
         "reporting_category", "description"],
        activity,
    )  # fmt: skip
    payout_csv = _csv(
        ["automatic_payout_id", "automatic_payout_effective_at", "balance_transaction_id",
         "created", "available_on", "currency", "gross", "fee", "net", "reporting_category",
         "description"],
        [[f"po_{i}", "2026-01-10", f"txn_p{i}", "2026-01-05", "2026-01-07", "czk", p, "0.00", p,
          "charge", "x"] for i, p in enumerate(m.payouts)],
    )  # fmt: skip
    fees_csv = _csv(
        ["suite", "product", "feature_name", "feature_description", "amount", "tax", "currency"],
        [
            [
                "Payments",
                "Payment Processing",
                "Card payments - Stripe fee",
                "x",
                f"{fees}",
                "0",
                "czk",
            ]
        ],
    )
    return (
        {
            "balance.summary.1": summary,
            "balance_change_from_activity.itemized.7": activity_csv,
            "payout_reconciliation.itemized.7": payout_csv,
            "all_fees.vat_invoice_v2.summarized.2": fees_csv,
        },
        end,
    )


class FakeStripe:
    """PlatformReports fake: serves the configured months; records the requests."""

    platform = "stripe"

    def __init__(
        self,
        months: dict[str, FakeMonth],
        account: str = ACCOUNT,
        available: tuple[datetime, datetime] | None = None,
    ) -> None:
        self.account = account
        self.available = available or (
            datetime(2025, 12, 10, tzinfo=UTC),
            datetime(2026, 3, 1, 5, tzinfo=UTC),
        )
        self.requests: list[ReportRequest] = []
        self.tamper: dict[tuple[str, str], bytes] = {}  # (period, report_type) → content
        self._by_period: dict[str, dict[str, bytes]] = {}
        balance = Decimal(0)
        for period in sorted(months):
            files, balance = month_reports(balance, months[period])
            self._by_period[period] = files

    def account_id(self) -> str:
        return self.account

    def data_available(self, report_type: str) -> tuple[datetime, datetime]:
        return self.available

    def _period(self, request: ReportRequest) -> str:
        params = dict(request.parameters)
        if "tax_invoice_month" in params:
            return params["tax_invoice_month"]
        start = datetime.fromtimestamp(int(params["interval_end"]) - 1, UTC)
        return f"{start.year:04d}-{start.month:02d}"

    def run(self, requests: Sequence[ReportRequest]) -> list[ReportResult]:
        self.requests.extend(requests)
        results = []
        for i, request in enumerate(requests):
            period = self._period(request)
            content = self.tamper.get((period, request.report_type)) or self._by_period.get(
                period, {}
            ).get(request.report_type)
            if content is None:
                results.append(ReportResult(request, f"frr_{i}", b"", error="no data"))
            else:
                results.append(ReportResult(request, f"frr_{i}", content))
        return results
