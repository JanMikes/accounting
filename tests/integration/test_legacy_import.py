"""Migration from the prototype's Czech-keyed JSON. The legacy fixture is built here — fictional."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from accounting.bootstrap import build_container
from accounting.domain.errors import ValidationError
from accounting.domain.invoicing.invoice import InvoiceOrigin
from accounting.domain.shared.periods import YearMonth
from accounting.infrastructure.clock import FixedClock
from accounting.infrastructure.config import DataLayout, load_settings
from accounting.infrastructure.legacy.prototype_import import migrate, read_legacy
from accounting.infrastructure.profiles import Profile
from tests.conftest import (
    FIXED_NOW,
    PREFERRED_ACCOUNT,
    PREFERRED_IBAN,
    SUPPLIER_ACCOUNT,
    SUPPLIER_IBAN,
    FakeRenderer,
)

ADDRESS = {"ulice": "Ukázková 1", "psc": "100 00", "mesto": "Praha", "zeme": "Česká republika"}


def legacy_invoice(
    number: str, client: str, issue: str, due: str, items: list[tuple[str, float]], **extra: Any
) -> dict[str, Any]:
    return {
        "cislo": number,
        "odberatel_id": client,
        "datum_vystaveni": issue,
        "datum_splatnosti": due,
        "mena": "CZK",
        "polozky": [
            {"nazev": n, "pocet": 1, "jednotka": "ks", "cena_za_jednotku": p, "celkem": p}
            for n, p in items
        ],
        "celkem": sum(p for _, p in items),
        "zpusob_uhrady": "Převodem",
        "variabilni_symbol": number,
        "konstantni_symbol": "0308",
        **extra,
    }


def build_legacy(root: Path) -> Path:
    data = root / "data"
    data.mkdir(parents=True)
    pdfs = root / "vystavene-faktury"
    pdfs.mkdir()
    (data / "dodavatel.json").write_text(
        json.dumps(
            {
                "id": "testovaci-dodavatel",
                "jmeno": "Testovací Dodavatel",
                "adresa": ADDRESS,
                "ic": "00000000",
                "dic": None,
                "platce_dph": False,
                "kontakt": {
                    "email": "dodavatel@example.com",
                    "telefon": "+420 000 000 000",
                    "web": "",
                },
                "bankovni_ucet": {
                    "cislo": SUPPLIER_ACCOUNT,
                    "iban": SUPPLIER_IBAN,
                    "swift": "GIBACZPX",
                    "banka": "Testbanka",
                },
                "default_konstantni_symbol": "0308",
                "default_splatnost_dni": 10,
                "default_mena": "CZK",
            }
        ),
        encoding="utf-8",
    )
    (data / "kontakty.json").write_text(
        json.dumps(
            {
                "kontakty": [
                    {
                        "id": "acme",
                        "zkratky": ["ACME"],
                        "nazev": "Acme s.r.o.",
                        "adresa": ADDRESS,
                        "ic": "11111111",
                        "dic": "CZ11111111",
                    },
                    {
                        "id": "retainer",
                        "zkratky": ["PAU"],
                        "nazev": "Paušál, p.o.",
                        "adresa": ADDRESS,
                        "ic": "22222222",
                        "dic": None,
                        "kontaktni_osoby": [{"jmeno": "paní Testová", "email": "test@example.com"}],
                    },
                    {
                        "id": "prefers",
                        "zkratky": ["JUA"],
                        "nazev": "Jiný Účet a.s.",
                        "adresa": ADDRESS,
                        "ic": "33333333",
                        "preferovany_ucet": {
                            "cislo": PREFERRED_ACCOUNT,
                            "iban": PREFERRED_IBAN,
                            "swift": "GIBACZPX",
                            "banka": "Jiná banka",
                        },
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    invoices = [
        legacy_invoice(
            "20260001",
            "prefers",
            "2026-03-10",
            "2026-03-24",
            [("Vývoj", 1000.0)],
            bankovni_ucet=SUPPLIER_ACCOUNT,
            iban=SUPPLIER_IBAN,
            puvod="idoklad",
            puvodni_url="https://example.com/1",
        ),
        {"cislo": "20260002", "puvod": "externi", "poznamka": "Vystaveno mimo systém."},
        legacy_invoice(
            "20260003",
            "retainer",
            "2026-05-18",
            "2026-05-28",
            [("Implementace", 3000.0), ("Měsíční podpora (Duben 2026)", 1500.0)],
        ),
        legacy_invoice("20260004", "prefers", "2026-05-20", "2026-05-30", [("Vývoj", 2500.0)]),
        legacy_invoice(
            "20260005",
            "retainer",
            "2026-09-30",
            "2026-10-10",
            [("Měsíční podpora (Říjen 2026)", 1500.0)],
        ),
        legacy_invoice(
            "20260006",
            "acme",
            "2026-10-01",
            "2026-10-08",
            [("Vývoj", 500.0)],
            poznamka="Splatnost 7 dní.",
        ),
    ]
    (data / "faktury.json").write_text(
        json.dumps({"last_invoice_number": "20260006", "faktury": list(reversed(invoices))}),
        encoding="utf-8",
    )
    for number in ("20260001", "20260003", "20260004", "20260005"):
        (pdfs / f"Vydaná faktura - {number}.pdf").write_bytes(f"%PDF-legacy {number}".encode())
    return root


def test_read_legacy_maps_everything(tmp_path: Path) -> None:
    book = read_legacy(build_legacy(tmp_path / "proto"))
    assert book.supplier.company_id == "00000000"
    assert [str(i.number) for i in book.invoices] == [
        "20260001",
        "20260003",
        "20260004",
        "20260005",
        "20260006",
    ]
    assert [str(e.number) for e in book.external] == ["20260002"]
    assert book.warnings == []

    by_number = {str(i.number): i for i in book.invoices}
    # per-invoice override wins (historical iDoklad invoice), no SWIFT on it
    first = by_number["20260001"]
    assert first.bank_account.number == SUPPLIER_ACCOUNT and first.bank_account.swift is None
    assert first.origin is InvoiceOrigin.IDOKLAD and first.source_url == "https://example.com/1"
    # client preferred account applies otherwise
    assert by_number["20260004"].bank_account.number == PREFERRED_ACCOUNT
    assert by_number["20260004"].origin is InvoiceOrigin.PROTOTYPE
    # service periods parsed from Czech month names
    assert by_number["20260003"].service_period == YearMonth(2026, 4)
    assert by_number["20260005"].service_period == YearMonth(2026, 10)
    assert by_number["20260006"].service_period is None
    assert by_number["20260003"].total == Decimal(4500)


def test_client_rules_are_inferred(tmp_path: Path) -> None:
    clients = {c.id: c for c in read_legacy(build_legacy(tmp_path / "proto")).clients}
    assert clients["prefers"].confirm_bank_account is True
    assert clients["acme"].confirm_bank_account is False
    recurring = clients["retainer"].recurring
    assert recurring is not None
    assert recurring.description == "Měsíční podpora ({month} {year})"
    assert recurring.amount == Decimal(1500)
    assert clients["retainer"].contact_persons[0].name == "paní Testová"


def test_migrate_writes_new_book_copies_pdfs_and_archives(tmp_path: Path) -> None:
    source = build_legacy(tmp_path / "proto")
    before = {p: p.read_bytes() for p in source.rglob("*") if p.is_file()}
    settings = load_settings(data_dir_override=tmp_path / "books", env={}, config_candidates=[])
    profile = Profile("jana", tmp_path / "books" / "profiles" / "jana")

    report = migrate(source, profile.layout, "20261130")

    assert (report.invoices, report.external, report.clients, report.pdfs_copied) == (5, 1, 3, 4)
    assert any("20260006 has no PDF" in w for w in report.warnings)
    assert (report.archive_dir / "data" / "faktury.json").exists()
    assert {
        p: p.read_bytes() for p in source.rglob("*") if p.is_file()
    } == before  # source untouched

    container = build_container(
        settings, profile, clock=FixedClock(FIXED_NOW), renderer=FakeRenderer()
    )
    assert len(container.invoices.all()) == 5
    # the series continues after the highest used number, external one included
    from accounting.application.invoicing.issue_invoice import IssueInvoiceCommand

    draft = container.issue_invoice.prepare(
        IssueInvoiceCommand(client_id="retainer", recurring=True)
    )
    assert str(draft.invoice.number) == "20260007"
    assert draft.invoice.items[0].description == "Měsíční podpora (Listopad 2026)"


def test_migrate_refuses_to_overwrite(tmp_path: Path) -> None:
    source = build_legacy(tmp_path / "proto")
    layout = DataLayout(tmp_path / "books")
    migrate(source, layout, "x")
    with pytest.raises(ValidationError, match="already initialised"):
        migrate(source, layout, "y")


def test_inconsistent_legacy_total_is_rejected(tmp_path: Path) -> None:
    source = build_legacy(tmp_path / "proto")
    path = source / "data" / "faktury.json"
    raw = json.loads(path.read_text())
    raw["faktury"][0]["celkem"] = 1.0
    path.write_text(json.dumps(raw))
    with pytest.raises(ValidationError, match="legacy total"):
        read_legacy(source)
