"""The supplier (dodavatel) — the issuer of one profile's book (one supplier per profile)."""

from __future__ import annotations

from dataclasses import dataclass

from accounting.domain.shared.bank import BankAccount
from accounting.domain.shared.party import Address, PartySnapshot

VAT_PAYER_UNSUPPORTED = (
    "VAT-payer invoicing (plátce DPH: VAT rates, tax base, VAT recap) is not supported yet; "
    "the app only issues invoices for non-payers."
)


@dataclass(frozen=True, slots=True)
class InvoiceDefaults:
    constant_symbol: str = "0308"  # KS 0308 = payment for services
    due_days: int = 10
    currency: str = "CZK"
    payment_method: str = "Převodem"
    default_item_description: str = "Programování a vývojářské práce"


@dataclass(frozen=True, slots=True)
class Supplier:
    id: str
    name: str
    address: Address
    company_id: str  # IČ
    bank_account: BankAccount
    vat_id: str | None = None  # DIČ
    vat_payer: bool = False
    email: str | None = None
    phone: str | None = None
    web: str | None = None
    defaults: InvoiceDefaults = InvoiceDefaults()

    def snapshot(self) -> PartySnapshot:
        return PartySnapshot(
            name=self.name,
            address=self.address,
            company_id=self.company_id,
            vat_id=self.vat_id,
            email=self.email,
            phone=self.phone,
            web=self.web,
        )
