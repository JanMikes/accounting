"""Stripe monthly settlements: sync use case, guards, storage, CLI, adapter, web (ADR 0009)."""

from __future__ import annotations

import hashlib
import json
import subprocess
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path

import pytest
from typer.testing import CliRunner

from accounting.application.ports import ReportRequest
from accounting.bootstrap import Container, build_container
from accounting.domain.errors import NotFoundError, ValidationError
from accounting.infrastructure.clock import FixedClock
from accounting.infrastructure.config import Settings
from accounting.infrastructure.profiles import Profile
from accounting.infrastructure.stripe_cli import StripeCliReports
from accounting.interfaces.cli import context as cli_context
from accounting.interfaces.cli.app import app
from accounting.interfaces.web import api
from tests.conftest import FIXED_NOW, FakeRenderer, make_builder
from tests.stripe_fakes import ACCOUNT, OTHER_ACCOUNT, FakeMonth, FakeStripe

MONTHS = {
    "2025-12": FakeMonth(charges=[("100.00", "3.00")]),
    "2026-01": FakeMonth(charges=[("200.00", "6.00"), ("50.00", "2.00")], payouts=["150.00"]),
    "2026-02": FakeMonth(charges=[("300.00", "9.00")], platform_fee="5.00", payouts=["180.00"]),
}


def stripe_container(settings: Settings, profile: Profile, fake: FakeStripe) -> Container:
    return build_container(
        settings, profile, clock=FixedClock(FIXED_NOW), renderer=FakeRenderer(), stripe_reports=fake
    )


@pytest.fixture
def fake() -> FakeStripe:
    return FakeStripe(MONTHS)


@pytest.fixture
def c(settings: Settings, profile: Profile, fake: FakeStripe) -> Container:
    return stripe_container(settings, profile, fake)


def test_sync_requires_a_linked_account(c: Container) -> None:
    with pytest.raises(NotFoundError, match="stripe link"):
        c.sync_stripe.plan()


def test_full_sync_reconciles_archives_and_stores(c: Container, profile: Profile) -> None:
    c.sync_stripe.link(ACCOUNT)
    plan = c.sync_stripe.plan()
    assert [str(m) for m in plan.months] == ["2025-12", "2026-01", "2026-02"]  # March not closed
    result = c.sync_stripe.fetch(plan)
    assert result.problems == [] and len(result.fetched) == 3
    assert c.platform_income.months() == []  # fetch writes nothing
    assert c.sync_stripe.save(result) == 3

    months = c.platform_income.months("stripe")
    assert [str(m.period) for m in months] == ["2025-12", "2026-01", "2026-02"]
    feb = months[-1]
    assert (feb.gross, feb.fees, feb.payouts, feb.ending_balance) == tuple(
        Decimal(v) for v in (300, 14, 180, 295)
    )
    assert feb.starting_balance == months[1].ending_balance
    for source in feb.files:  # raw evidence archived with matching checksums
        path = profile.root / source.path
        assert hashlib.sha256(path.read_bytes()).hexdigest() == source.sha256
    assert {f.report_type for f in feb.files} >= {"balance.summary.1"}
    assert c.sync_stripe.plan().months == ()  # nothing left: closed months are not refetched


def test_first_month_starts_at_data_availability(c: Container, fake: FakeStripe) -> None:
    c.sync_stripe.link(ACCOUNT)
    c.sync_stripe.fetch(c.sync_stripe.plan())
    first = dict(fake.requests[0].parameters)
    assert int(first["interval_start"]) == int(fake.available[0].timestamp())
    assert first["timezone"] == "Europe/Prague"


def test_wrong_account_is_refused(settings: Settings, profile: Profile) -> None:
    stripe_container(settings, profile, FakeStripe(MONTHS)).sync_stripe.link(ACCOUNT)
    other = stripe_container(settings, profile, FakeStripe(MONTHS, account=OTHER_ACCOUNT))
    with pytest.raises(ValidationError, match="different account"):
        other.sync_stripe.plan()
    with pytest.raises(ValidationError, match="already linked"):
        other.sync_stripe.link(OTHER_ACCOUNT)


def test_a_month_that_does_not_reconcile_blocks_everything(c: Container, fake: FakeStripe) -> None:
    c.sync_stripe.link(ACCOUNT)
    fake.tamper[("2026-01", "payout_reconciliation.itemized.7")] = (
        b'"automatic_payout_id","currency","net"\n"po_x","czk","1.00"\n'
    )
    result = c.sync_stripe.fetch(c.sync_stripe.plan())
    assert any("2026-01" in p and "payout" in p for p in result.problems)
    with pytest.raises(ValidationError, match="Refusing"):
        c.sync_stripe.save(result)
    assert c.platform_income.months() == []


def test_missing_fee_invoice_is_only_a_note(c: Container, fake: FakeStripe) -> None:
    c.sync_stripe.link(ACCOUNT)
    fake._by_period["2025-12"].pop("all_fees.vat_invoice_v2.summarized.2")
    result = c.sync_stripe.fetch(c.sync_stripe.plan())
    assert result.problems == [] and any("fee tax invoice" in n for n in result.notes)
    assert result.fetched[0].month.fee_invoice_amount is None


def test_stored_months_are_never_overwritten(c: Container) -> None:
    c.sync_stripe.link(ACCOUNT)
    result = c.sync_stripe.fetch(c.sync_stripe.plan())
    c.sync_stripe.save(result)
    with pytest.raises(ValidationError, match="already stored"):
        c.platform_income.add_months([result.fetched[0].month], {})


def test_archive_paths_cannot_escape(c: Container) -> None:
    c.sync_stripe.link(ACCOUNT)
    with pytest.raises(ValidationError, match="outside the archive"):
        c.platform_income.add_months([], {"../evil.csv": b"x"})


# ── CLI ───────────────────────────────────────────────────────────────

runner = CliRunner()


@pytest.fixture
def cli(settings: Settings, fake: FakeStripe) -> Iterator[FakeStripe]:
    cli_context.set_test_hooks(lambda _d: settings, make_builder(FakeRenderer(), fake))
    yield fake
    cli_context.set_test_hooks()


def test_cli_link_sync_months(cli: FakeStripe, settings: Settings) -> None:
    code = runner.invoke(app, ["stripe", "sync", "--dry-run"])
    assert code.exit_code == 1 and "stripe link" in code.output
    result = runner.invoke(app, ["stripe", "link"])
    assert result.exit_code == 2  # needs confirmation
    result = runner.invoke(app, ["stripe", "link", "--yes"])
    assert result.exit_code == 0 and ACCOUNT in result.output, result.output
    result = runner.invoke(app, ["stripe", "sync", "--dry-run"])
    assert result.exit_code == 0 and "Dry run" in result.output and "2026-02" in result.output
    result = runner.invoke(app, ["stripe", "sync", "--yes"])
    assert result.exit_code == 0 and "Stored 3 months" in result.output, result.output
    result = runner.invoke(app, ["stripe", "sync", "--yes"])
    assert "Up to date" in result.output
    result = runner.invoke(app, ["stripe", "months", "--json"])
    data = json.loads(result.output)
    assert [m["period"] for m in data["months"]] == ["2025-12", "2026-01", "2026-02"]
    assert "account_id" not in data["months"][0] and "files" not in data["months"][0]
    result = runner.invoke(app, ["stats", "--json"])
    stats = json.loads(result.output)
    assert stats["platform"]["total"]["gross"] == "650.00"
    assert stats["total"] == "0"  # invoices untouched: platform income is never mixed in
    assert stats["turnover"]["registration_threshold"] == "2000000"
    result = runner.invoke(app, ["stats"])
    assert "Turnover for the VAT check" in result.output and "Stripe" in result.output


# ── web ───────────────────────────────────────────────────────────────


def test_overview_carries_platform_and_turnover(c: Container) -> None:
    c.sync_stripe.link(ACCOUNT)
    c.sync_stripe.save(c.sync_stripe.fetch(c.sync_stripe.plan()))
    payload = api.handle(c, "GET", "/api/overview", {}, None).payload
    assert payload["platform"]["by_year"][-1]["gross"] == "550.00"
    assert payload["turnover"]["year_to_date"] == "550.00"
    filtered = api.handle(c, "GET", "/api/overview", {"client": "acme"}, None).payload
    assert filtered["platform"] is None  # platform income has no clients


# ── Stripe CLI adapter (fake subprocess) ──────────────────────────────


class FakeCli:
    def __init__(self, responses: dict[str, tuple[int, bytes]]) -> None:
        self.responses = responses
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str]) -> subprocess.CompletedProcess[bytes]:
        self.calls.append(args)
        assert args[-1] == "--live"
        key = " ".join(args[1:3])
        code, out = next((v for k, v in self.responses.items() if key.startswith(k)), (1, b""))
        return subprocess.CompletedProcess(args, code, out, b"banner on stderr\nboom")


def test_adapter_account_and_errors() -> None:
    ok = StripeCliReports(runner=FakeCli({"get /v1/account": (0, b'{"id": "acct_X"}')}))
    assert ok.account_id() == "acct_X"
    expired = StripeCliReports(
        runner=FakeCli({"get /v1/account": (0, b'{"error": {"message": "Expired API Key"}}')})
    )
    with pytest.raises(ValidationError, match="stripe login"):
        expired.account_id()
    failing = StripeCliReports(runner=FakeCli({}))
    with pytest.raises(ValidationError, match="boom"):
        failing.account_id()


def test_adapter_runs_downloads_and_verifies_size() -> None:
    csv = b'"category","net_amount","currency"\n"activity","1","czk"'
    cli = FakeCli(
        {
            "post /v1/reporting/report_runs": (0, b'{"id": "frr_1", "object": "reporting.report_run", "error": null}'),
            "get /v1/reporting/report_runs/frr_1": (
                0,
                json.dumps({"id": "frr_1", "object": "reporting.report_run", "error": None,
                            "status": "succeeded", "result": {"id": "file_1", "size": len(csv)}}).encode(),
            ),
            "get /v1/files/file_1/contents": (0, csv + b"\n"),  # the CLI appends a newline
        }
    )  # fmt: skip
    adapter = StripeCliReports(runner=cli, poll_interval=0)
    request = ReportRequest("balance.summary.1", (("interval_start", "1"),))
    (result,) = adapter.run([request])
    assert result.error is None and result.content == csv
    assert cli.calls[0][5:7] == ["-d", "parameters[interval_start]=1"]
    cli.responses["get /v1/files/file_1/contents"] = (0, csv[:-3])
    (truncated,) = adapter.run([request])
    assert truncated.error is not None and "incomplete" in truncated.error


def test_profiles_never_share_stripe_data(
    settings: Settings, profile: Profile, tmp_path: Path
) -> None:
    from tests.conftest import other_supplier, seed_profile

    other = seed_profile(settings.data_root, "petr", other_supplier())
    jana = stripe_container(settings, profile, FakeStripe(MONTHS))
    jana.sync_stripe.link(ACCOUNT)
    jana.sync_stripe.save(jana.sync_stripe.fetch(jana.sync_stripe.plan()))
    petr = stripe_container(settings, other, FakeStripe(MONTHS))
    assert petr.platform_income.months() == []
    with pytest.raises(NotFoundError):
        petr.sync_stripe.plan()
