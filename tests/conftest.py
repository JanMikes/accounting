"""Shared fixtures. ALL data here is fictional — this repository is public (see CLAUDE.md).

Bank accounts are well-known published examples that pass the Czech mod-11 checksum:
- 19-2000145399/0800  (ČNB IBAN example)  → CZ6508000000192000145399
- 1234567899/0800     (common IBAN example) → CZ5508000000001234567899
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from accounting.application.ports import PlatformReports
from accounting.bootstrap import Container, build_container
from accounting.domain.invoicing.client import Client, RecurringItem
from accounting.domain.invoicing.invoice import Invoice
from accounting.domain.invoicing.supplier import Supplier
from accounting.domain.shared.bank import BankAccount
from accounting.domain.shared.party import Address
from accounting.infrastructure.clock import FixedClock
from accounting.infrastructure.config import DataLayout, Settings, load_settings
from accounting.infrastructure.profiles import Profile, Workspace
from accounting.infrastructure.storage import serialization as ser
from accounting.infrastructure.storage.files import write_json
from accounting.interfaces.cli import context as cli_context

FIXED_NOW = datetime(2026, 11, 20, 10, 30)
SUPPLIER_ACCOUNT = "19-2000145399/0800"
SUPPLIER_IBAN = "CZ6508000000192000145399"
PREFERRED_ACCOUNT = "1234567899/0800"
PREFERRED_IBAN = "CZ5508000000001234567899"
PROFILE = "jana"  # fictional profile slug used by the default fixtures


@pytest.fixture(autouse=True)
def _isolate_environment(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No test may ever touch the real data directory or a real config file."""
    sandbox = tmp_path_factory.mktemp("sandbox")
    monkeypatch.setenv("ACCOUNTING_DATA_DIR", str(sandbox / "data-dir-from-env"))
    monkeypatch.setenv("ACCOUNTING_CONFIG", str(sandbox / "no-config.toml"))
    monkeypatch.delenv("ACCOUNTING_PROFILE", raising=False)
    monkeypatch.setenv("COLUMNS", "200")  # stable rich output in CLI assertions
    monkeypatch.setattr(
        "accounting.infrastructure.config.USER_CONFIG", sandbox / "no-user-config.toml"
    )
    monkeypatch.setattr("accounting.infrastructure.config.PROJECT_ROOT", sandbox / "no-project")


class FakeRenderer:
    """Fast stand-in for WeasyPrint; records what it rendered."""

    def __init__(self) -> None:
        self.rendered: list[str] = []

    def render_html(self, invoice: Invoice) -> str:
        return f"<html>{invoice.number}</html>"

    def render_pdf(self, invoice: Invoice) -> bytes:
        self.rendered.append(str(invoice.number))
        return f"%PDF-fake {invoice.number}".encode()


def make_supplier() -> Supplier:
    return Supplier(
        id="supplier",
        name="Testovací Dodavatel",
        address=Address("Ukázková 1", "100 00", "Praha"),
        company_id="00000000",
        email="dodavatel@example.com",
        phone="+420 000 000 000",
        bank_account=BankAccount.from_czech(
            SUPPLIER_ACCOUNT, swift="GIBACZPX", bank_name="Testbanka"
        ),
    )


def make_clients() -> list[Client]:
    return [
        Client(
            id="acme",
            name="Acme s.r.o.",
            aliases=("ACME",),
            address=Address("Fiktivní 2", "200 00", "Brno"),
            company_id="11111111",
            vat_id="CZ11111111",
        ),
        Client(
            id="retainer",
            name="Paušál, příspěvková organizace",
            aliases=("PAU",),
            address=Address("Smyšlená 3", "300 00", "Plzeň"),
            company_id="22222222",
            recurring=RecurringItem("Měsíční podpora ({month} {year})", Decimal("1500")),
        ),
        Client(
            id="prefers",
            name="Jiný Účet a.s.",
            aliases=("JUA",),
            address=Address("Vymyšlená 4", "400 00", "Ústí nad Labem"),
            company_id="33333333",
            preferred_bank_account=BankAccount.from_czech(PREFERRED_ACCOUNT, swift="GIBACZPX"),
            confirm_bank_account=True,
        ),
    ]


def make_settings(data_root: Path) -> Settings:
    return load_settings(data_dir_override=data_root, env={}, config_candidates=[])


def seed_book(layout: DataLayout, supplier: Supplier | None = None) -> None:
    """A complete book (supplier, three clients, no invoices) in the given folder."""
    write_json(
        layout.supplier_file,
        {
            "schema_version": ser.SCHEMA_VERSION,
            "supplier": ser.supplier_to_json(supplier or make_supplier()),
        },
    )
    write_json(
        layout.clients_file,
        {
            "schema_version": ser.SCHEMA_VERSION,
            "clients": [ser.client_to_json(c) for c in make_clients()],
        },
    )
    write_json(
        layout.invoices_file,
        {"schema_version": ser.SCHEMA_VERSION, "invoices": [], "external_numbers": []},
    )


def seed_profile(data_root: Path, slug: str = PROFILE, supplier: Supplier | None = None) -> Profile:
    profile = Workspace(data_root).create(slug)
    seed_book(profile.layout, supplier)
    return profile


def seed_legacy_root(data_root: Path) -> Settings:
    """The pre-profiles layout: one book directly in the data root (profile ``root``)."""
    seed_book(DataLayout(data_root))
    return make_settings(data_root)


def other_supplier() -> Supplier:
    """A second, fictional issuer for isolation tests."""
    return Supplier(
        id="supplier",
        name="Petr Druhý",
        address=Address("Jiná 9", "600 00", "Brno"),
        company_id="44444444",
        email="petr@example.com",
        bank_account=BankAccount.from_czech(PREFERRED_ACCOUNT, swift="GIBACZPX"),
    )


@pytest.fixture
def data_root(tmp_path: Path) -> Path:
    return tmp_path / "books"


@pytest.fixture
def settings(data_root: Path) -> Settings:
    seed_profile(data_root)
    return make_settings(data_root)


@pytest.fixture
def profile(settings: Settings) -> Profile:
    return Workspace(settings.data_root).get(PROFILE)


@pytest.fixture
def renderer() -> FakeRenderer:
    return FakeRenderer()


def make_builder(
    renderer: FakeRenderer, stripe: PlatformReports | None = None
) -> cli_context.ContainerBuilder:
    return lambda s, p: build_container(
        s,
        p,
        clock=FixedClock(FIXED_NOW),
        renderer=renderer,
        stripe_reports=stripe or UnusedStripe(),
    )


@pytest.fixture
def container(settings: Settings, profile: Profile, renderer: FakeRenderer) -> Container:
    return build_container(
        settings, profile, clock=FixedClock(FIXED_NOW), renderer=renderer,
        stripe_reports=UnusedStripe(),
    )  # fmt: skip


class UnusedStripe:
    """Default in tests: any call to Stripe fails loudly (no network in tests)."""

    platform = "stripe"

    def account_id(self) -> str:
        raise AssertionError("tests must not call Stripe")

    def data_available(self, report_type: str) -> Any:
        raise AssertionError("tests must not call Stripe")

    def run(self, requests: Any) -> Any:
        raise AssertionError("tests must not call Stripe")


@pytest.fixture
def cli_settings(settings: Settings, renderer: FakeRenderer) -> Iterator[Settings]:
    """The CLI reads the temp data root (profile resolution runs for real) with a fake renderer
    and a fixed clock."""
    cli_context.set_test_hooks(lambda _data_dir: settings, make_builder(renderer))
    yield settings
    cli_context.set_test_hooks()


@pytest.fixture
def cli_container(container: Container, cli_settings: Settings) -> Container:
    """The CLI works on the default test profile; the returned container sees the same files."""
    return container
