"""Use case: sync monthly settlements from a payment platform into a profile (ADR 0009).

Writes happen in two steps, like every writing use case:
1. ``plan()`` and ``fetch()`` check the account, fetch and reconcile the reports; nothing is
   written to the book (the platform only creates report files on its side).
2. ``save()`` archives the raw reports and stores the months — only if everything reconciled.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from accounting.application.income import stripe_reports as sr
from accounting.application.ports import (
    Clock,
    PlatformIncomeRepository,
    PlatformReports,
    ReportRequest,
    ReportResult,
)
from accounting.domain.errors import NotFoundError, ValidationError
from accounting.domain.income.platform import (
    PlatformMonth,
    ReconciliationError,
    SourceFile,
    check_continuity,
    reconcile_month,
)
from accounting.domain.shared.periods import YearMonth

TIMEZONE = "Europe/Prague"  # month boundaries follow the Czech calendar
CORE_REPORTS = (sr.BALANCE_SUMMARY, sr.ACTIVITY_ITEMIZED, sr.PAYOUT_RECONCILIATION)


def month_bounds(period: YearMonth) -> tuple[datetime, datetime]:
    tz = ZoneInfo(TIMEZONE)
    start = datetime(period.year, period.month, 1, tzinfo=tz)
    end_period = period.next()
    end = datetime(end_period.year, end_period.month, 1, tzinfo=tz)
    return start, end


@dataclass(frozen=True, slots=True)
class SyncPlan:
    account_id: str
    months: tuple[YearMonth, ...]  # missing, closed, fully covered by the platform's data
    stored: int
    available_from: datetime
    available_until: datetime


@dataclass(frozen=True, slots=True)
class FetchedMonth:
    month: PlatformMonth
    files: dict[str, bytes]  # path relative to the book → content


@dataclass
class SyncResult:
    fetched: list[FetchedMonth] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


class SyncPlatformIncome:
    def __init__(
        self, repo: PlatformIncomeRepository, reports: PlatformReports, clock: Clock
    ) -> None:
        self._repo = repo
        self._reports = reports
        self._clock = clock

    @property
    def platform(self) -> str:
        return self._reports.platform

    # ── linking a profile to exactly one platform account ─────────────
    def current_account(self) -> str:
        return self._reports.account_id()

    def link(self, account_id: str) -> None:
        linked = self._repo.linked_account(self.platform)
        if linked == account_id:
            return
        if linked is not None:
            raise ValidationError(
                f"This profile is already linked to another {self.platform} account; "
                "it is never switched silently."
            )
        self._repo.link(self.platform, account_id)

    def _checked_account(self) -> str:
        linked = self._repo.linked_account(self.platform)
        if linked is None:
            raise NotFoundError(
                f"This profile is not linked to a {self.platform} account yet: "
                f"run `accounting --profile <name> {self.platform} link` first."
            )
        current = self._reports.account_id()
        if current != linked:
            raise ValidationError(
                f"The {self.platform} CLI is logged into a different account than the one "
                f"linked to this profile — refusing (wrong issuer). Log into the right "
                f"account (`{self.platform} login`) and retry."
            )
        return linked

    # ── step 1: plan + fetch (no writes to the book) ──────────────────
    def plan(self, until: YearMonth | None = None) -> SyncPlan:
        account = self._checked_account()
        available_from, available_until = self._reports.data_available(sr.BALANCE_SUMMARY)
        now = self._clock.now().astimezone(UTC)
        stored = {m.period for m in self._repo.months(self.platform)}
        tz = ZoneInfo(TIMEZONE)
        period = YearMonth.of(available_from.astimezone(tz).date())
        months: list[YearMonth] = []
        while True:
            _, end = month_bounds(period)
            if end > available_until or end > now or (until is not None and period > until):
                break
            if period not in stored:
                months.append(period)
            period = period.next()
        return SyncPlan(
            account_id=account,
            months=tuple(months),
            stored=len(stored),
            available_from=available_from,
            available_until=available_until,
        )

    def _requests(self, period: YearMonth, available_from: datetime) -> list[ReportRequest]:
        start, end = month_bounds(period)
        start = max(start, available_from)
        interval = (
            ("interval_start", str(int(start.timestamp()))),
            ("interval_end", str(int(end.timestamp()))),
            ("timezone", TIMEZONE),
        )
        return [ReportRequest(rt, interval) for rt in CORE_REPORTS] + [
            ReportRequest(sr.FEE_TAX_INVOICE, (("tax_invoice_month", str(period)),))
        ]

    def fetch(self, plan: SyncPlan) -> SyncResult:
        result = SyncResult()
        if not plan.months:
            return result
        requests = {p: self._requests(p, plan.available_from) for p in plan.months}
        flat = [r for reqs in requests.values() for r in reqs]
        by_request = {res.request: res for res in self._reports.run(flat)}
        stored = self._repo.months(self.platform)
        previous: PlatformMonth | None = max(stored, key=lambda m: m.period) if stored else None
        fetched_at = self._clock.now()
        for period in plan.months:
            try:
                month, files = self._build(
                    plan.account_id, period, requests[period], by_request, fetched_at, result
                )
                if previous is not None and previous.period < period:
                    check_continuity(previous, month)
            except (ReconciliationError, ValidationError) as exc:
                result.problems.append(str(exc))
                previous = None  # continuity after a failed month cannot be checked
                continue
            result.fetched.append(FetchedMonth(month, files))
            previous = month
        return result

    def _build(
        self,
        account: str,
        period: YearMonth,
        requests: list[ReportRequest],
        by_request: dict[ReportRequest, ReportResult],
        fetched_at: datetime,
        result: SyncResult,
    ) -> tuple[PlatformMonth, dict[str, bytes]]:
        files: dict[str, bytes] = {}
        sources: list[SourceFile] = []
        contents: dict[str, bytes] = {}
        for request in requests:
            res = by_request.get(request)
            if res is None or res.error is not None:
                reason = res.error if res else "no result"
                if request.report_type == sr.FEE_TAX_INVOICE:
                    result.notes.append(f"{period}: no fee tax invoice data ({reason})")
                    continue
                raise ValidationError(f"{period}: report {request.report_type} failed: {reason}")
            path = f"archive/{self.platform}/{period}/{request.report_type}.csv"
            files[path] = res.content
            contents[request.report_type] = res.content
            sources.append(
                SourceFile(
                    report_type=request.report_type,
                    run_id=res.run_id,
                    path=path,
                    sha256=hashlib.sha256(res.content).hexdigest(),
                    size=len(res.content),
                )
            )
        try:
            summary, currency = sr.parse_summary(contents[sr.BALANCE_SUMMARY])
        except ValidationError as exc:
            raise ValidationError(f"{period}: {exc}") from exc
        fee_invoice = (
            sr.parse_fee_invoice(contents[sr.FEE_TAX_INVOICE])
            if sr.FEE_TAX_INVOICE in contents
            else None
        )
        month = reconcile_month(
            platform=self.platform,
            account_id=account,
            period=period,
            summary=summary,
            summary_currency=currency,
            activity=sr.parse_activity(contents[sr.ACTIVITY_ITEMIZED]),
            payouts=sr.parse_payouts(contents[sr.PAYOUT_RECONCILIATION]),
            fee_invoice=fee_invoice,
            files=tuple(sources),
            fetched_at=fetched_at,
        )
        return month, files

    # ── step 2: write ─────────────────────────────────────────────────
    def save(self, result: SyncResult) -> int:
        if result.problems:
            raise ValidationError("Refusing to store anything: some months did not reconcile.")
        files = {path: content for f in result.fetched for path, content in f.files.items()}
        self._repo.add_months([f.month for f in result.fetched], files)
        return len(result.fetched)
