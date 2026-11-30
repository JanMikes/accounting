"""The issued invoice (vydaná faktura) — an immutable accounting document."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from accounting.domain.errors import ValidationError
from accounting.domain.invoicing.numbering import InvoiceNumber
from accounting.domain.payments.spayd import PaymentRequest
from accounting.domain.shared.bank import BankAccount
from accounting.domain.shared.money import round_money
from accounting.domain.shared.party import PartySnapshot
from accounting.domain.shared.periods import YearMonth


class InvoiceOrigin(StrEnum):
    APP = "app"  # issued by this application
    PROTOTYPE = "prototype"  # issued by the earlier prototype, migrated
    IDOKLAD = "idoklad"  # issued in iDoklad before the prototype, migrated


@dataclass(frozen=True, slots=True)
class LineItem:
    description: str
    unit_price: Decimal
    quantity: Decimal = Decimal(1)
    unit: str = "ks"

    def __post_init__(self) -> None:
        if not self.description.strip():
            raise ValidationError("Line item description must not be empty")
        if self.quantity <= 0:
            raise ValidationError(f"Quantity must be positive: {self.description}")
        if self.unit_price <= 0:
            raise ValidationError(f"Unit price must be positive: {self.description}")

    @property
    def total(self) -> Decimal:
        return round_money(self.quantity * self.unit_price)


@dataclass(frozen=True, slots=True)
class FieldChange:
    field: str
    old: str
    new: str


@dataclass(frozen=True, slots=True)
class Amendment:
    """An explicit, user-approved correction. History is appended, never rewritten."""

    at: datetime
    reason: str
    changes: tuple[FieldChange, ...]


@dataclass(frozen=True, slots=True)
class Invoice:
    number: InvoiceNumber
    supplier_id: str
    client_id: str
    supplier: PartySnapshot
    client: PartySnapshot
    issue_date: date
    due_date: date
    items: tuple[LineItem, ...]
    bank_account: BankAccount
    currency: str = "CZK"
    constant_symbol: str | None = "0308"
    payment_method: str = "Převodem"
    vat_payer: bool = False
    service_period: YearMonth | None = None  # for recurring items, the month being billed
    note: str | None = None
    origin: InvoiceOrigin = InvoiceOrigin.APP
    source_url: str | None = None
    amendments: tuple[Amendment, ...] = ()

    def __post_init__(self) -> None:
        if not self.items:
            raise ValidationError("An invoice needs at least one line item")
        if self.due_date < self.issue_date:
            raise ValidationError("Due date must not be before the issue date")
        if self.number.year != self.issue_date.year:
            raise ValidationError(
                f"Invoice {self.number} does not belong to the year of its issue date "
                f"{self.issue_date.isoformat()}"
            )

    @property
    def variable_symbol(self) -> str:
        """VS is always the invoice number."""
        return str(self.number)

    @property
    def total(self) -> Decimal:
        return round_money(sum((item.total for item in self.items), Decimal(0)))

    def payment_request(self) -> PaymentRequest | None:
        """What the QR Platba code encodes. None when the account has no IBAN."""
        if not self.bank_account.iban:
            return None
        return PaymentRequest(
            iban=self.bank_account.iban,
            swift=self.bank_account.swift,
            amount=self.total,
            currency=self.currency,
            variable_symbol=self.variable_symbol,
            constant_symbol=self.constant_symbol,
            message=f"Faktura {self.number}",
        )

    def amend(
        self,
        *,
        at: datetime,
        reason: str,
        due_date: date | None = None,
        items: tuple[LineItem, ...] | None = None,
        note: str | None = None,
    ) -> Invoice:
        """Return a corrected copy with the change recorded in `amendments`."""
        if not reason.strip():
            raise ValidationError("An amendment needs a reason")
        changes: list[FieldChange] = []
        updated = self
        if due_date is not None and due_date != self.due_date:
            changes.append(FieldChange("due_date", self.due_date.isoformat(), due_date.isoformat()))
            updated = replace(updated, due_date=due_date)
        if items is not None and items != self.items:
            changes.append(FieldChange("items", _items_summary(self.items), _items_summary(items)))
            updated = replace(updated, items=items)
        if note is not None and note != self.note:
            changes.append(FieldChange("note", self.note or "", note))
            updated = replace(updated, note=note)
        if not changes:
            raise ValidationError("Nothing to amend — all values are unchanged")
        return replace(
            updated,
            amendments=(*self.amendments, Amendment(at=at, reason=reason, changes=tuple(changes))),
        )


def _items_summary(items: tuple[LineItem, ...]) -> str:
    return "; ".join(f"{i.description} {i.quantity}×{i.unit_price}" for i in items)


@dataclass(frozen=True, slots=True)
class ExternalNumber:
    """A number from the series that was used outside this app and has no details on file.

    It still blocks the number from reuse but is excluded from all statistics.
    """

    number: InvoiceNumber
    note: str | None = None
