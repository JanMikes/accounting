"""Repository adapters backed by JSON files in the data directory.

Every read goes to disk (the data is tiny), so the CLI and the web server never see stale data.
Every write is read-modify-write under an exclusive lock, atomic, with a rolling backup.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from accounting.domain.errors import NotFoundError, ValidationError
from accounting.domain.invoicing.client import Client
from accounting.domain.invoicing.invoice import ExternalNumber, Invoice
from accounting.domain.invoicing.numbering import InvoiceNumber
from accounting.domain.invoicing.supplier import Supplier
from accounting.infrastructure.config import DataLayout
from accounting.infrastructure.storage import serialization as ser
from accounting.infrastructure.storage.files import (
    atomic_write_bytes,
    exclusive_lock,
    read_json,
    write_json,
)


class DataDirNotInitialised(NotFoundError):
    pass


def _load(path: Path, key: str) -> dict[str, Any]:
    if not path.exists():
        raise DataDirNotInitialised(
            f"Missing {path}. Run `accounting init` (for this profile) or "
            "`accounting migrate-legacy` first."
        )
    document = read_json(path)
    ser.check_schema(document, str(path))
    if key not in document:
        raise ValidationError(f"{path}: missing top-level key {key!r}")
    return document


class JsonSupplierRepository:
    def __init__(self, layout: DataLayout) -> None:
        self._layout = layout

    def get(self) -> Supplier:
        return ser.supplier_from_json(_load(self._layout.supplier_file, "supplier")["supplier"])

    def exists(self) -> bool:
        return self._layout.supplier_file.exists()

    def save(self, supplier: Supplier) -> None:
        with exclusive_lock(self._layout.lock_file):
            write_json(
                self._layout.supplier_file,
                {"schema_version": ser.SCHEMA_VERSION, "supplier": ser.supplier_to_json(supplier)},
                self._layout.backups_dir,
            )


class JsonClientRepository:
    def __init__(self, layout: DataLayout) -> None:
        self._layout = layout

    def all(self) -> list[Client]:
        document = _load(self._layout.clients_file, "clients")
        return [ser.client_from_json(c) for c in document["clients"]]

    def get(self, client_id: str) -> Client | None:
        return next((c for c in self.all() if c.id == client_id), None)

    def add(self, client: Client) -> None:
        with exclusive_lock(self._layout.lock_file):
            path = self._layout.clients_file
            document: dict[str, Any] = (
                _load(path, "clients")
                if path.exists()
                else {"schema_version": ser.SCHEMA_VERSION, "clients": []}
            )
            stored: list[dict[str, Any]] = document["clients"]
            if any(c["id"] == client.id for c in stored):
                raise ValidationError(f"Client id already exists: {client.id}")
            stored.append(ser.client_to_json(client))
            write_json(path, document, self._layout.backups_dir)


class JsonInvoiceRepository:
    def __init__(self, layout: DataLayout) -> None:
        self._layout = layout

    def _document(self) -> dict[str, Any]:
        return _load(self._layout.invoices_file, "invoices")

    def all(self) -> list[Invoice]:
        return [ser.invoice_from_json(i) for i in self._document()["invoices"]]

    def get(self, number: InvoiceNumber) -> Invoice | None:
        return next((i for i in self.all() if i.number == number), None)

    def external_numbers(self) -> list[ExternalNumber]:
        return [ser.external_from_json(e) for e in self._document().get("external_numbers", [])]

    def add(self, invoice: Invoice) -> None:
        with exclusive_lock(self._layout.lock_file):
            document = self._document()
            used = {i["number"] for i in document["invoices"]} | {
                e["number"] for e in document.get("external_numbers", [])
            }
            if str(invoice.number) in used:
                raise ValidationError(f"Invoice number {invoice.number} is already used")
            document["invoices"].append(ser.invoice_to_json(invoice))
            document["invoices"].sort(key=lambda i: i["number"])
            write_json(self._layout.invoices_file, document, self._layout.backups_dir)

    def replace(self, invoice: Invoice) -> None:
        with exclusive_lock(self._layout.lock_file):
            document = self._document()
            for index, stored in enumerate(document["invoices"]):
                if stored["number"] == str(invoice.number):
                    document["invoices"][index] = ser.invoice_to_json(invoice)
                    write_json(self._layout.invoices_file, document, self._layout.backups_dir)
                    return
            raise NotFoundError(f"Invoice {invoice.number} not found")

    def replace_external(self, invoice: Invoice) -> None:
        """Turn an external number (used elsewhere, no details) into a full invoice record once
        its details turn up (ADR 0004). Atomic: the stub disappears only together with the
        invoice being written. Refuses if the number is not an external number."""
        with exclusive_lock(self._layout.lock_file):
            document = self._document()
            stubs: list[dict[str, Any]] = document.get("external_numbers", [])
            remaining = [e for e in stubs if e["number"] != str(invoice.number)]
            if len(remaining) == len(stubs):
                raise ValidationError(f"{invoice.number} is not an external number")
            if any(i["number"] == str(invoice.number) for i in document["invoices"]):
                raise ValidationError(f"Invoice number {invoice.number} is already used")
            document["external_numbers"] = remaining
            document["invoices"].append(ser.invoice_to_json(invoice))
            document["invoices"].sort(key=lambda i: i["number"])
            write_json(self._layout.invoices_file, document, self._layout.backups_dir)

    def add_external(self, external: ExternalNumber) -> None:
        with exclusive_lock(self._layout.lock_file):
            document = self._document()
            stored: list[dict[str, Any]] = document.setdefault("external_numbers", [])
            used = {i["number"] for i in document["invoices"]} | {e["number"] for e in stored}
            if str(external.number) in used:
                raise ValidationError(f"Number {external.number} is already used")
            stored.append(ser.external_to_json(external))
            stored.sort(key=lambda e: e["number"])
            write_json(self._layout.invoices_file, document, self._layout.backups_dir)


class FileDocumentStore:
    def __init__(self, layout: DataLayout) -> None:
        self._layout = layout

    def save_invoice_pdf(self, number: InvoiceNumber, pdf: bytes) -> Path:
        path = self._layout.invoice_pdf(str(number))
        atomic_write_bytes(path, pdf)
        return path

    def invoice_pdf_path(self, number: InvoiceNumber) -> Path | None:
        path = self._layout.invoice_pdf(str(number))
        return path if path.exists() else None
