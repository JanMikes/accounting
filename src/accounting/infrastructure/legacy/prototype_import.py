"""One-off import from the original Claude-Desktop prototype (Czech-keyed JSON) into schema v1.

Legacy layout (``<source>/``)::

    data/dodavatel.json   {id, jmeno, adresa{ulice,psc,mesto,zeme}, ic, dic, platce_dph, kontakt{...},
                           bankovni_ucet{cislo,iban,swift,banka}, default_konstantni_symbol, ...}
    data/kontakty.json    {kontakty: [{id, zkratky, nazev, adresa, ic, dic, kontaktni_osoby,
                           poznamka, preferovany_ucet?}]}
    data/faktury.json     {last_invoice_number, faktury: [{cislo, odberatel_id, datum_vystaveni,
                           datum_splatnosti, celkem, mena, polozky[...], bankovni_ucet?, iban?,
                           puvod?, puvodni_url?, poznamka?}]}
    vystavene-faktury/*.pdf

Mapping decisions are documented in docs/decisions/0007-legacy-migration.md. Notably:
- the bank account on each invoice is resolved exactly like the prototype's renderer did
  (invoice override → client preferred account → supplier default), then frozen on the record;
- parties are snapshotted from the current contact data (the prototype did not store snapshots);
- ``puvod: "externi"`` records become external numbers (they have no details);
- a client with a preferred account gets ``confirm_bank_account = true``;
- a client whose latest invoice has an item ending in ``(<Czech month> <year>)`` gets a
  recurring item inferred from it.
"""

from __future__ import annotations

import hashlib
import re
import shutil
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path
from typing import Any

from accounting.domain.errors import ValidationError
from accounting.domain.invoicing.client import Client, ContactPerson, RecurringItem
from accounting.domain.invoicing.invoice import ExternalNumber, Invoice, InvoiceOrigin, LineItem
from accounting.domain.invoicing.numbering import InvoiceNumber
from accounting.domain.invoicing.supplier import InvoiceDefaults, Supplier
from accounting.domain.shared.bank import BankAccount
from accounting.domain.shared.money import to_decimal
from accounting.domain.shared.party import Address
from accounting.domain.shared.periods import YearMonth
from accounting.infrastructure.config import DataLayout
from accounting.infrastructure.storage import serialization as ser
from accounting.infrastructure.storage.files import read_json, write_json
from accounting.localization.cs import MONTH_NAMES, month_from_name

_PERIOD_RE = re.compile(
    r"^(?P<prefix>.*)\((?P<month>" + "|".join(MONTH_NAMES) + r") (?P<year>\d{4})\)\s*$"
)
LEGACY_PDF_DIR = "vystavene-faktury"


@dataclass
class LegacyBook:
    supplier: Supplier
    clients: list[Client]
    invoices: list[Invoice]
    external: list[ExternalNumber]
    legacy_last_number: str | None
    warnings: list[str] = field(default_factory=list)


@dataclass
class MigrationReport:
    supplier_name: str
    clients: int
    invoices: int
    external: int
    pdfs_copied: int
    pdfs_skipped_identical: int
    archive_dir: Path
    warnings: list[str]


def _address(d: dict[str, Any]) -> Address:
    return Address(
        street=d["ulice"],
        postal_code=d["psc"],
        city=d["mesto"],
        country=d.get("zeme") or "Česká republika",
    )


def _bank(d: dict[str, Any]) -> BankAccount:
    return BankAccount(
        number=d["cislo"],
        iban=d.get("iban") or None,
        swift=d.get("swift") or None,
        bank_name=d.get("banka") or None,
    )


def _supplier(d: dict[str, Any]) -> Supplier:
    contact = d.get("kontakt") or {}
    base = InvoiceDefaults()
    return Supplier(
        id=d.get("id") or "supplier",
        name=d["jmeno"],
        address=_address(d["adresa"]),
        company_id=d["ic"],
        vat_id=d.get("dic"),
        vat_payer=bool(d.get("platce_dph", False)),
        email=contact.get("email"),
        phone=contact.get("telefon"),
        web=contact.get("web") or None,
        bank_account=_bank(d["bankovni_ucet"]),
        defaults=InvoiceDefaults(
            constant_symbol=d.get("default_konstantni_symbol") or base.constant_symbol,
            due_days=int(d.get("default_splatnost_dni") or base.due_days),
            currency=d.get("default_mena") or base.currency,
        ),
    )


def _client(d: dict[str, Any]) -> Client:
    contact = d.get("kontakt") or {}
    preferred = d.get("preferovany_ucet")
    return Client(
        id=d["id"],
        name=d["nazev"],
        aliases=tuple(d.get("zkratky") or ()),
        address=_address(d["adresa"]),
        company_id=d.get("ic"),
        vat_id=d.get("dic"),
        email=contact.get("email"),
        phone=contact.get("telefon"),
        contact_persons=tuple(
            ContactPerson(name=p["jmeno"], email=p.get("email"), phone=p.get("telefon"))
            for p in d.get("kontaktni_osoby") or ()
        ),
        note=d.get("poznamka"),
        preferred_bank_account=_bank(preferred) if preferred else None,
        confirm_bank_account=preferred is not None,
    )


def _service_period(items: tuple[LineItem, ...]) -> YearMonth | None:
    for item in items:
        match = _PERIOD_RE.match(item.description)
        if match:
            month = month_from_name(match.group("month"))
            assert month is not None
            return YearMonth(int(match.group("year")), month)
    return None


def _invoice(d: dict[str, Any], supplier: Supplier, clients: dict[str, Client]) -> Invoice:
    number = InvoiceNumber.parse(d["cislo"])
    client = clients.get(d["odberatel_id"])
    if client is None:
        raise ValidationError(f"Invoice {number}: unknown client {d['odberatel_id']!r}")

    if d.get("bankovni_ucet"):  # per-invoice override (historical invoices)
        account = BankAccount(
            number=d["bankovni_ucet"], iban=d.get("iban") or None, swift=d.get("swift") or None
        )
    elif client.preferred_bank_account is not None:
        account = client.preferred_bank_account
    else:
        account = supplier.bank_account

    items = tuple(
        LineItem(
            description=p["nazev"],
            quantity=to_decimal(p.get("pocet", 1)),
            unit=p.get("jednotka") or "ks",
            unit_price=to_decimal(p["cena_za_jednotku"]),
        )
        for p in d["polozky"]
    )
    origin = InvoiceOrigin.IDOKLAD if d.get("puvod") == "idoklad" else InvoiceOrigin.PROTOTYPE
    invoice = Invoice(
        number=number,
        supplier_id=supplier.id,
        client_id=client.id,
        supplier=supplier.snapshot(),
        client=client.snapshot(),
        issue_date=date.fromisoformat(d["datum_vystaveni"]),
        due_date=date.fromisoformat(d["datum_splatnosti"]),
        items=items,
        bank_account=account,
        currency=d.get("mena") or "CZK",
        constant_symbol=d.get("konstantni_symbol") or None,
        payment_method=d.get("zpusob_uhrady") or "Převodem",
        vat_payer=supplier.vat_payer,
        service_period=_service_period(items),
        note=d.get("poznamka"),
        origin=origin,
        source_url=d.get("puvodni_url"),
    )
    if to_decimal(d["celkem"]) != invoice.total:
        raise ValidationError(
            f"Invoice {number}: legacy total {d['celkem']} != items {invoice.total}"
        )
    if str(d.get("variabilni_symbol", number)) != invoice.variable_symbol:
        raise ValidationError(f"Invoice {number}: legacy VS differs from the invoice number")
    return invoice


def _infer_recurring(client: Client, invoices: list[Invoice]) -> Client:
    own = sorted((i for i in invoices if i.client_id == client.id), key=lambda i: i.number)
    if not own:
        return client
    for item in own[-1].items:
        match = _PERIOD_RE.match(item.description)
        if match:
            template = match.group("prefix") + "({month} {year})"
            return replace(client, recurring=RecurringItem(template, item.unit_price))
    return client


def read_legacy(source: Path) -> LegacyBook:
    data = source / "data"
    supplier = _supplier(read_json(data / "dodavatel.json"))
    clients = [_client(c) for c in read_json(data / "kontakty.json")["kontakty"]]
    by_id = {c.id: c for c in clients}
    legacy = read_json(data / "faktury.json")

    invoices: list[Invoice] = []
    external: list[ExternalNumber] = []
    for record in legacy["faktury"]:
        if record.get("puvod") == "externi":
            external.append(
                ExternalNumber(InvoiceNumber.parse(record["cislo"]), record.get("poznamka"))
            )
        else:
            invoices.append(_invoice(record, supplier, by_id))

    clients = [_infer_recurring(c, invoices) for c in clients]
    numbers = [i.number for i in invoices] + [e.number for e in external]
    if len(set(numbers)) != len(numbers):
        raise ValidationError("Legacy data contains duplicate invoice numbers")

    book = LegacyBook(
        supplier=supplier,
        clients=clients,
        invoices=sorted(invoices, key=lambda i: i.number),
        external=sorted(external, key=lambda e: e.number),
        legacy_last_number=str(legacy.get("last_invoice_number") or "") or None,
    )
    if book.legacy_last_number and numbers and book.legacy_last_number != str(max(numbers)):
        book.warnings.append(
            f"legacy last_invoice_number {book.legacy_last_number} != highest number {max(numbers)}"
        )
    return book


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def migrate(source: Path, layout: DataLayout, archive_stamp: str) -> MigrationReport:
    """Copy-only migration: the source directory is never modified."""
    existing = [
        p for p in (layout.supplier_file, layout.clients_file, layout.invoices_file) if p.exists()
    ]
    if existing:
        raise ValidationError(
            f"Target data dir already initialised ({', '.join(str(p) for p in existing)}); refusing to overwrite."
        )
    book = read_legacy(source)

    write_json(
        layout.supplier_file,
        {"schema_version": ser.SCHEMA_VERSION, "supplier": ser.supplier_to_json(book.supplier)},
    )
    write_json(
        layout.clients_file,
        {
            "schema_version": ser.SCHEMA_VERSION,
            "clients": [ser.client_to_json(c) for c in book.clients],
        },
    )
    write_json(
        layout.invoices_file,
        {
            "schema_version": ser.SCHEMA_VERSION,
            "invoices": [ser.invoice_to_json(i) for i in book.invoices],
            "external_numbers": [ser.external_to_json(e) for e in book.external],
        },
    )

    copied = skipped = 0
    warnings = list(book.warnings)
    known = {str(i.number) for i in book.invoices}
    for pdf in sorted((source / LEGACY_PDF_DIR).glob("*.pdf")):
        target = layout.issued_invoices_dir / pdf.name
        if target.exists():
            if _sha256(target) != _sha256(pdf):
                raise ValidationError(
                    f"{target} exists with different content; refusing to overwrite."
                )
            skipped += 1
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(pdf, target)
        if _sha256(target) != _sha256(pdf):
            raise ValidationError(f"Checksum mismatch after copying {pdf.name}")
        copied += 1
        match = re.search(r"(\d{8})\.pdf$", pdf.name)
        if match and match.group(1) not in known:
            warnings.append(f"PDF {pdf.name} has no matching invoice record")
    for invoice in book.invoices:
        if not layout.invoice_pdf(str(invoice.number)).exists():
            warnings.append(
                f"Invoice {invoice.number} has no PDF (run `accounting invoices regenerate`)"
            )

    archive = layout.archive_dir / f"prototype-{archive_stamp}"
    for name in ("dodavatel.json", "kontakty.json", "faktury.json"):
        (archive / "data").mkdir(parents=True, exist_ok=True)
        shutil.copy2(source / "data" / name, archive / "data" / name)

    return MigrationReport(
        supplier_name=book.supplier.name,
        clients=len(book.clients),
        invoices=len(book.invoices),
        external=len(book.external),
        pdfs_copied=copied,
        pdfs_skipped_identical=skipped,
        archive_dir=archive,
        warnings=warnings,
    )
