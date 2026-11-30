"""Clients (odběratelé / kontakty) — the subjects we invoice."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from decimal import Decimal

from accounting.domain.shared.bank import BankAccount
from accounting.domain.shared.party import Address, PartySnapshot
from accounting.domain.shared.periods import YearMonth
from accounting.localization.cs import month_name


@dataclass(frozen=True, slots=True)
class ContactPerson:
    name: str
    email: str | None = None
    phone: str | None = None


@dataclass(frozen=True, slots=True)
class RecurringItem:
    """A monthly recurring line item, e.g. a retainer.

    `description` may use ``{month}`` (Czech month name, e.g. 'Říjen') and ``{year}``.
    """

    description: str
    amount: Decimal

    def describe(self, period: YearMonth) -> str:
        return self.description.format(month=month_name(period.month), year=period.year)


@dataclass(frozen=True, slots=True)
class Client:
    id: str  # stable slug, e.g. 'acme'
    name: str
    address: Address
    company_id: str | None = None
    vat_id: str | None = None
    aliases: tuple[str, ...] = ()
    email: str | None = None
    phone: str | None = None
    contact_persons: tuple[ContactPerson, ...] = ()
    note: str | None = None
    # Pay to this account instead of the supplier's default (invoice + QR code).
    preferred_bank_account: BankAccount | None = None
    # Ask the user before every invoice whether to keep the preferred account.
    confirm_bank_account: bool = False
    recurring: RecurringItem | None = None

    def snapshot(self) -> PartySnapshot:
        return PartySnapshot(
            name=self.name,
            address=self.address,
            company_id=self.company_id,
            vat_id=self.vat_id,
            email=self.email,
            phone=self.phone,
        )

    def matches(self, query: str) -> bool:
        """Loose match on id, name, aliases or IČ (case- and diacritics-insensitive)."""
        needle = _fold(query)
        haystack = [self.id, self.name, *(self.aliases), self.company_id or ""]
        return any(needle in _fold(value) for value in haystack)


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).casefold()
