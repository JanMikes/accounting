from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal

import pytest

from accounting.bootstrap import Container
from accounting.domain.errors import ValidationError
from accounting.domain.invoicing.invoice import LineItem
from accounting.domain.shared.periods import YearMonth
from accounting.infrastructure.config import DataLayout
from accounting.infrastructure.storage import serialization as ser
from accounting.infrastructure.storage.files import MAX_BACKUPS_PER_FILE, write_json
from accounting.infrastructure.storage.json_repositories import (
    DataDirNotInitialised,
    JsonInvoiceRepository,
)
from tests.conftest import make_clients, make_supplier
from tests.unit.test_invoice import invoice


def test_supplier_and_clients_roundtrip(container: Container) -> None:
    assert container.supplier.get() == make_supplier()
    assert container.clients.all() == make_clients()


def test_invoice_roundtrip_is_lossless(container: Container) -> None:
    original = invoice(
        "20260001",
        items=(
            LineItem("A", Decimal("1500.50")),
            LineItem("B", Decimal("250"), Decimal("2.5"), "hod"),
        ),
        client_id="retainer",
        period=YearMonth(2026, 3),
    ).amend(at=datetime(2026, 3, 11, 8, 0), reason="oprava", note="poznámka")
    container.invoices.add(original)
    assert container.invoices.get(original.number) == original


def test_amounts_are_stored_as_strings(container: Container) -> None:
    container.invoices.add(
        invoice("20260001", items=(LineItem("A", Decimal("0.1")), LineItem("B", Decimal("0.2"))))
    )
    raw = json.loads(container.layout.invoices_file.read_text())
    stored = raw["invoices"][0]
    assert stored["total"] == "0.30"
    assert stored["items"][0]["unit_price"] == "0.10"
    assert stored["variable_symbol"] == "20260001"


def test_duplicate_numbers_are_refused(container: Container) -> None:
    container.invoices.add(invoice("20260001"))
    with pytest.raises(ValidationError, match="already used"):
        container.invoices.add(invoice("20260001"))


def test_tampered_total_is_detected(container: Container) -> None:
    container.invoices.add(invoice("20260001"))
    path = container.layout.invoices_file
    raw = json.loads(path.read_text())
    raw["invoices"][0]["total"] = "999.00"
    path.write_text(json.dumps(raw))
    with pytest.raises(ValidationError, match="does not match"):
        container.invoices.all()


def test_unknown_schema_version_is_refused(container: Container) -> None:
    path = container.layout.invoices_file
    path.write_text(json.dumps({"schema_version": 99, "invoices": []}))
    with pytest.raises(ValidationError, match="schema_version"):
        container.invoices.all()


def test_missing_data_dir_has_helpful_error(tmp_path: object) -> None:
    from pathlib import Path

    assert isinstance(tmp_path, Path)
    repo = JsonInvoiceRepository(DataLayout(tmp_path / "nothing"))
    with pytest.raises(DataDirNotInitialised, match="accounting init"):
        repo.all()


def test_writes_keep_rolling_backups(container: Container) -> None:
    layout = container.layout
    for n in range(1, MAX_BACKUPS_PER_FILE + 5):
        container.invoices.add(invoice(f"2026{n:04d}", issue=date(2026, 3, 10)))
    backups = list(layout.backups_dir.glob("invoices.*.json"))
    assert len(backups) == MAX_BACKUPS_PER_FILE
    assert not list(layout.data_dir.glob(".*.tmp"))  # no stray temp files


def test_replace_updates_in_place(container: Container) -> None:
    original = invoice("20260001")
    container.invoices.add(original)
    amended = original.amend(at=datetime(2026, 3, 11), reason="r", note="n")
    container.invoices.replace(amended)
    assert container.invoices.get(original.number) == amended
    assert len(container.invoices.all()) == 1


def test_external_numbers_are_read(container: Container) -> None:
    layout = container.layout
    write_json(
        layout.invoices_file,
        {
            "schema_version": ser.SCHEMA_VERSION,
            "invoices": [],
            "external_numbers": [{"number": "20260009", "note": "mimo aplikaci"}],
        },
    )
    (ext,) = container.invoices.external_numbers()
    assert str(ext.number) == "20260009"
    with pytest.raises(ValidationError, match="already used"):
        container.invoices.add(invoice("20260009"))


def test_external_number_can_become_a_full_invoice(container: Container) -> None:
    from accounting.domain.invoicing.invoice import ExternalNumber
    from accounting.domain.invoicing.numbering import InvoiceNumber

    container.invoices.add_external(ExternalNumber(InvoiceNumber.parse("20260004"), "elsewhere"))
    with pytest.raises(ValidationError, match="not an external number"):
        container.invoices.replace_external(invoice("20260005", issue=date(2026, 3, 10)))
    container.invoices.replace_external(invoice("20260004", issue=date(2026, 3, 10)))
    assert [str(i.number) for i in container.invoices.all()] == ["20260004"]
    assert container.invoices.external_numbers() == []
    with pytest.raises(ValidationError, match="not an external number"):
        container.invoices.replace_external(invoice("20260004", issue=date(2026, 3, 10)))
