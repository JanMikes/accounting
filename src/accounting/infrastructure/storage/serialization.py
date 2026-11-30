"""JSON ⇄ domain mapping for the data directory (schema v1, documented in docs/data-format.md).

Explicit, boring code on purpose: the stored format is a public contract with the user's data,
so every field is mapped by hand and amounts are stored as strings ('1234.50').
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from accounting.domain.errors import ValidationError
from accounting.domain.income.platform import PlatformMonth, SourceFile
from accounting.domain.invoicing.client import Client, ContactPerson, RecurringItem
from accounting.domain.invoicing.invoice import (
    Amendment,
    ExternalNumber,
    FieldChange,
    Invoice,
    InvoiceOrigin,
    LineItem,
)
from accounting.domain.invoicing.numbering import InvoiceNumber
from accounting.domain.invoicing.supplier import InvoiceDefaults, Supplier
from accounting.domain.shared.bank import BankAccount
from accounting.domain.shared.money import money_str, to_decimal
from accounting.domain.shared.party import Address, PartySnapshot
from accounting.domain.shared.periods import YearMonth

SCHEMA_VERSION = 1

Json = dict[str, Any]


def check_schema(document: Json, source: str) -> None:
    version = document.get("schema_version")
    if version != SCHEMA_VERSION:
        raise ValidationError(
            f"{source}: unsupported schema_version {version!r} (expected {SCHEMA_VERSION})"
        )


# ── shared ────────────────────────────────────────────────────────────


def address_to_json(a: Address) -> Json:
    return {"street": a.street, "postal_code": a.postal_code, "city": a.city, "country": a.country}


def address_from_json(d: Json) -> Address:
    return Address(
        street=d["street"],
        postal_code=d["postal_code"],
        city=d["city"],
        country=d.get("country", "Česká republika"),
    )


def bank_to_json(b: BankAccount) -> Json:
    return {"number": b.number, "iban": b.iban, "swift": b.swift, "bank_name": b.bank_name}


def bank_from_json(d: Json) -> BankAccount:
    return BankAccount(
        number=d["number"],
        iban=d.get("iban") or None,
        swift=d.get("swift") or None,
        bank_name=d.get("bank_name") or None,
    )


def party_to_json(p: PartySnapshot) -> Json:
    return {
        "name": p.name,
        "address": address_to_json(p.address),
        "company_id": p.company_id,
        "vat_id": p.vat_id,
        "email": p.email,
        "phone": p.phone,
        "web": p.web,
    }


def party_from_json(d: Json) -> PartySnapshot:
    return PartySnapshot(
        name=d["name"],
        address=address_from_json(d["address"]),
        company_id=d.get("company_id"),
        vat_id=d.get("vat_id"),
        email=d.get("email"),
        phone=d.get("phone"),
        web=d.get("web"),
    )


# ── supplier ──────────────────────────────────────────────────────────


def supplier_to_json(s: Supplier) -> Json:
    return {
        "id": s.id,
        "name": s.name,
        "address": address_to_json(s.address),
        "company_id": s.company_id,
        "vat_id": s.vat_id,
        "vat_payer": s.vat_payer,
        "email": s.email,
        "phone": s.phone,
        "web": s.web,
        "bank_account": bank_to_json(s.bank_account),
        "invoice_defaults": {
            "constant_symbol": s.defaults.constant_symbol,
            "due_days": s.defaults.due_days,
            "currency": s.defaults.currency,
            "payment_method": s.defaults.payment_method,
            "default_item_description": s.defaults.default_item_description,
        },
    }


def supplier_from_json(d: Json) -> Supplier:
    defaults = d.get("invoice_defaults") or {}
    base = InvoiceDefaults()
    return Supplier(
        id=d["id"],
        name=d["name"],
        address=address_from_json(d["address"]),
        company_id=d["company_id"],
        vat_id=d.get("vat_id"),
        vat_payer=bool(d.get("vat_payer", False)),
        email=d.get("email"),
        phone=d.get("phone"),
        web=d.get("web"),
        bank_account=bank_from_json(d["bank_account"]),
        defaults=InvoiceDefaults(
            constant_symbol=defaults.get("constant_symbol", base.constant_symbol),
            due_days=int(defaults.get("due_days", base.due_days)),
            currency=defaults.get("currency", base.currency),
            payment_method=defaults.get("payment_method", base.payment_method),
            default_item_description=defaults.get(
                "default_item_description", base.default_item_description
            ),
        ),
    )


# ── clients ───────────────────────────────────────────────────────────


def client_to_json(c: Client) -> Json:
    return {
        "id": c.id,
        "name": c.name,
        "aliases": list(c.aliases),
        "address": address_to_json(c.address),
        "company_id": c.company_id,
        "vat_id": c.vat_id,
        "email": c.email,
        "phone": c.phone,
        "contact_persons": [
            {"name": p.name, "email": p.email, "phone": p.phone} for p in c.contact_persons
        ],
        "note": c.note,
        "preferred_bank_account": bank_to_json(c.preferred_bank_account)
        if c.preferred_bank_account
        else None,
        "confirm_bank_account": c.confirm_bank_account,
        "recurring": {
            "description": c.recurring.description,
            "amount": money_str(c.recurring.amount),
        }
        if c.recurring
        else None,
    }


def client_from_json(d: Json) -> Client:
    recurring = d.get("recurring")
    preferred = d.get("preferred_bank_account")
    return Client(
        id=d["id"],
        name=d["name"],
        aliases=tuple(d.get("aliases") or ()),
        address=address_from_json(d["address"]),
        company_id=d.get("company_id"),
        vat_id=d.get("vat_id"),
        email=d.get("email"),
        phone=d.get("phone"),
        contact_persons=tuple(
            ContactPerson(name=p["name"], email=p.get("email"), phone=p.get("phone"))
            for p in d.get("contact_persons") or ()
        ),
        note=d.get("note"),
        preferred_bank_account=bank_from_json(preferred) if preferred else None,
        confirm_bank_account=bool(d.get("confirm_bank_account", False)),
        recurring=RecurringItem(recurring["description"], to_decimal(recurring["amount"]))
        if recurring
        else None,
    )


# ── invoices ──────────────────────────────────────────────────────────


def invoice_to_json(i: Invoice) -> Json:
    return {
        "number": str(i.number),
        "origin": i.origin.value,
        "supplier_id": i.supplier_id,
        "client_id": i.client_id,
        "issue_date": i.issue_date.isoformat(),
        "due_date": i.due_date.isoformat(),
        "service_period": str(i.service_period) if i.service_period else None,
        "currency": i.currency,
        "items": [
            {
                "description": item.description,
                "quantity": str(item.quantity),
                "unit": item.unit,
                "unit_price": money_str(item.unit_price),
                "total": money_str(item.total),
            }
            for item in i.items
        ],
        "total": money_str(i.total),
        "variable_symbol": i.variable_symbol,
        "constant_symbol": i.constant_symbol,
        "payment_method": i.payment_method,
        "vat_payer": i.vat_payer,
        "bank_account": bank_to_json(i.bank_account),
        "supplier": party_to_json(i.supplier),
        "client": party_to_json(i.client),
        "note": i.note,
        "source_url": i.source_url,
        "amendments": [
            {
                "at": a.at.isoformat(),
                "reason": a.reason,
                "changes": [{"field": c.field, "old": c.old, "new": c.new} for c in a.changes],
            }
            for a in i.amendments
        ],
    }


def invoice_from_json(d: Json) -> Invoice:
    invoice = Invoice(
        number=InvoiceNumber.parse(d["number"]),
        origin=InvoiceOrigin(d.get("origin", InvoiceOrigin.APP.value)),
        supplier_id=d["supplier_id"],
        client_id=d["client_id"],
        issue_date=date.fromisoformat(d["issue_date"]),
        due_date=date.fromisoformat(d["due_date"]),
        service_period=YearMonth.parse(d["service_period"]) if d.get("service_period") else None,
        currency=d.get("currency", "CZK"),
        items=tuple(
            LineItem(
                description=item["description"],
                quantity=to_decimal(item.get("quantity", "1")),
                unit=item.get("unit", "ks"),
                unit_price=to_decimal(item["unit_price"]),
            )
            for item in d["items"]
        ),
        constant_symbol=d.get("constant_symbol"),
        payment_method=d.get("payment_method", "Převodem"),
        vat_payer=bool(d.get("vat_payer", False)),
        bank_account=bank_from_json(d["bank_account"]),
        supplier=party_from_json(d["supplier"]),
        client=party_from_json(d["client"]),
        note=d.get("note"),
        source_url=d.get("source_url"),
        amendments=tuple(
            Amendment(
                at=datetime.fromisoformat(a["at"]),
                reason=a["reason"],
                changes=tuple(FieldChange(c["field"], c["old"], c["new"]) for c in a["changes"]),
            )
            for a in d.get("amendments") or ()
        ),
    )
    stored_total = d.get("total")
    if stored_total is not None and to_decimal(stored_total) != invoice.total:
        raise ValidationError(
            f"Invoice {invoice.number}: stored total {stored_total} does not match items "
            f"({invoice.total}). The data file was edited inconsistently."
        )
    if d.get("variable_symbol") not in (None, invoice.variable_symbol):
        raise ValidationError(f"Invoice {invoice.number}: variable symbol must equal the number")
    return invoice


def external_to_json(e: ExternalNumber) -> Json:
    return {"number": str(e.number), "note": e.note}


def external_from_json(d: Json) -> ExternalNumber:
    return ExternalNumber(number=InvoiceNumber.parse(d["number"]), note=d.get("note"))


# ── platform income (ADR 0009) ────────────────────────────────────────


def _opt_money(value: Decimal | None) -> str | None:
    return None if value is None else money_str(value)


def platform_month_to_json(m: PlatformMonth) -> Json:
    return {
        "platform": m.platform,
        "account_id": m.account_id,
        "period": str(m.period),
        "currency": m.currency,
        "starting_balance": money_str(m.starting_balance),
        "gross": money_str(m.gross),
        "fees": money_str(m.fees),
        "net": money_str(m.net),
        "payouts": money_str(m.payouts),
        "ending_balance": money_str(m.ending_balance),
        "charge_count": m.charge_count,
        "refunds": money_str(m.refunds),
        "payout_count": m.payout_count,
        "fee_invoice_amount": _opt_money(m.fee_invoice_amount),
        "fee_invoice_tax": _opt_money(m.fee_invoice_tax),
        "files": [
            {
                "report_type": f.report_type,
                "run_id": f.run_id,
                "path": f.path,
                "sha256": f.sha256,
                "size": f.size,
            }
            for f in m.files
        ],
        "fetched_at": m.fetched_at.isoformat() if m.fetched_at else None,
    }


def platform_month_from_json(d: Json) -> PlatformMonth:
    def opt(key: str) -> Decimal | None:
        return to_decimal(d[key]) if d.get(key) is not None else None

    return PlatformMonth(
        platform=d["platform"],
        account_id=d["account_id"],
        period=YearMonth.parse(d["period"]),
        currency=d["currency"],
        starting_balance=to_decimal(d["starting_balance"]),
        gross=to_decimal(d["gross"]),
        fees=to_decimal(d["fees"]),
        net=to_decimal(d["net"]),
        payouts=to_decimal(d["payouts"]),
        ending_balance=to_decimal(d["ending_balance"]),
        charge_count=int(d["charge_count"]),
        refunds=to_decimal(d["refunds"]),
        payout_count=int(d["payout_count"]),
        fee_invoice_amount=opt("fee_invoice_amount"),
        fee_invoice_tax=opt("fee_invoice_tax"),
        files=tuple(
            SourceFile(
                report_type=f["report_type"],
                run_id=f["run_id"],
                path=f["path"],
                sha256=f["sha256"],
                size=int(f["size"]),
            )
            for f in d.get("files", [])
        ),
        fetched_at=datetime.fromisoformat(d["fetched_at"]) if d.get("fetched_at") else None,
    )
