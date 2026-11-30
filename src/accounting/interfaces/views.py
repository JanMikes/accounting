"""JSON-ready views of domain objects, shared by the CLI (`--json`) and the web API."""

from __future__ import annotations

from typing import Any

from accounting.application.reporting.stats import Overview
from accounting.domain.invoicing.client import Client
from accounting.domain.invoicing.invoice import Invoice
from accounting.infrastructure.profiles import Profile
from accounting.infrastructure.storage.serialization import invoice_to_json


def profile_json(profile: Profile, issuer: str | None) -> dict[str, Any]:
    """Which book a payload belongs to — included wherever the issuer matters."""
    return {
        "slug": profile.slug,
        "issuer": issuer,
        "initialised": profile.initialised,
        "legacy_root": profile.legacy,
    }


def invoice_summary(invoice: Invoice, has_pdf: bool | None = None) -> dict[str, Any]:
    data: dict[str, Any] = {
        "number": str(invoice.number),
        "client_id": invoice.client_id,
        "client_name": invoice.client.name,
        "issue_date": invoice.issue_date.isoformat(),
        "due_date": invoice.due_date.isoformat(),
        "total": str(invoice.total),
        "currency": invoice.currency,
        "description": "; ".join(i.description for i in invoice.items),
        "origin": invoice.origin.value,
        "amended": bool(invoice.amendments),
    }
    if has_pdf is not None:
        data["has_pdf"] = has_pdf
    return data


def invoice_detail(invoice: Invoice) -> dict[str, Any]:
    return invoice_to_json(invoice)


def client_summary(client: Client) -> dict[str, Any]:
    return {
        "id": client.id,
        "name": client.name,
        "aliases": list(client.aliases),
        "company_id": client.company_id,
        "city": client.address.city,
        "preferred_bank_account": client.preferred_bank_account.number
        if client.preferred_bank_account
        else None,
        "confirm_bank_account": client.confirm_bank_account,
        "recurring": {
            "description": client.recurring.description,
            "amount": str(client.recurring.amount),
        }
        if client.recurring
        else None,
    }


def overview_json(o: Overview) -> dict[str, Any]:
    def buckets(items: tuple[Any, ...]) -> list[dict[str, Any]]:
        return [
            {"key": b.key, "label": b.label, "total": str(b.total), "count": b.count} for b in items
        ]

    return {
        "currency": o.currency,
        "total": str(o.total),
        "count": o.count,
        "rolling_12m": {
            "total": str(o.rolling_12m_total),
            "count": o.rolling_12m_count,
            "from_exclusive": o.rolling_12m_from.isoformat(),
        },
        "by_year": buckets(o.by_year),
        "by_month": buckets(o.by_month),
        "by_client": buckets(o.by_client),
        "by_month_client": [
            {"period": c.period, "client_id": c.client_id, "total": str(c.total)}
            for c in o.by_month_client
        ],
        "excluded_other_currency": o.excluded_other_currency,
    }
