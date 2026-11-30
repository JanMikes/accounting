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

import pytest

from accounting.bootstrap import Container, build_container
from accounting.domain.invoicing.client import Client, RecurringItem
from accounting.domain.invoicing.invoice import Invoice
from accounting.domain.invoicing.supplier import Supplier
from accounting.domain.shared.bank import BankAccount
from accounting.domain.shared.party import Address
from accounting.infrastructure.clock import FixedClock
from accounting.infrastructure.config import Settings, load_settings
from accounting.infrastructure.storage import serialization as ser
from accounting.infrastructure.storage.files import write_json
from accounting.interfaces.cli import context as cli_context

FIXED_NOW = datetime(2026, 11, 20, 10, 30)
SUPPLIER_ACCOUNT = "19-2000145399/0800"
SUPPLIER_IBAN = "CZ6508000000192000145399"
PREFERRED_ACCOUNT = "1234567899/0800"
PREFERRED_IBAN = "CZ5508000000001234567899"


@pytest.fixture(autouse=True)
def _isolate_environment(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No test may ever touch the real data directory or a real config file."""
    sandbox = tmp_path_factory.mktemp("sandbox")
    monkeypatch.setenv("ACCOUNTING_DATA_DIR", str(sandbox / "data-dir-from-env"))
    monkeypatch.setenv("ACCOUNTING_CONFIG", str(sandbox / "no-config.toml"))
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


def seed_data_dir(root: Path) -> Settings:
    settings = load_settings(data_dir_override=root, env={}, config_candidates=[])
    layout = settings.layout
    write_json(
        layout.supplier_file,
        {"schema_version": ser.SCHEMA_VERSION, "supplier": ser.supplier_to_json(make_supplier())},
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
    return settings


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return seed_data_dir(tmp_path / "books")


@pytest.fixture
def renderer() -> FakeRenderer:
    return FakeRenderer()


@pytest.fixture
def container(settings: Settings, renderer: FakeRenderer) -> Container:
    return build_container(settings, clock=FixedClock(FIXED_NOW), renderer=renderer)


@pytest.fixture
def cli_container(container: Container) -> Iterator[Container]:
    """Make the CLI use the test container instead of resolving real settings."""
    cli_context.set_container_factory(lambda _data_dir: container)
    yield container
    cli_context.set_container_factory(None)
