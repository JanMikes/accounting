"""Parties that appear on documents (supplier, client) and their addresses."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Address:
    street: str
    postal_code: str
    city: str
    country: str = "Česká republika"


@dataclass(frozen=True, slots=True)
class PartySnapshot:
    """Party details frozen onto a document at the moment it was issued.

    Invoices are immutable records: if a client later moves, old invoices must still show
    the old address. See docs/decisions/0003-invoice-snapshots.md.
    """

    name: str
    address: Address
    company_id: str | None = None  # IČ / IČO
    vat_id: str | None = None  # DIČ
    email: str | None = None
    phone: str | None = None
    web: str | None = None
