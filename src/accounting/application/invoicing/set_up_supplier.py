"""Use case: set up the issuer (supplier) of a profile's book, optionally prefilled from ARES.

Two steps like every writing use case: ``prepare()`` builds the record without side effects so
the interface can show it, ``save()`` stores it. A book has exactly one supplier; setting it up
twice is refused (changing it later is a deliberate, separate act).
"""

from __future__ import annotations

from dataclasses import dataclass

from accounting.application.ports import CompanyRegistry, SupplierRepository
from accounting.domain.errors import NotFoundError, ValidationError
from accounting.domain.invoicing.supplier import VAT_PAYER_UNSUPPORTED, Supplier
from accounting.domain.shared.bank import BankAccount
from accounting.domain.shared.party import Address


@dataclass(frozen=True, slots=True)
class SetUpSupplierCommand:
    account: str  # Czech format, e.g. 19-2000145399/0800
    company_id: str | None = None
    name: str | None = None
    street: str | None = None
    postal_code: str | None = None
    city: str | None = None
    country: str = "Česká republika"
    vat_id: str | None = None  # DIČ — explicit only; see prepare()
    vat_payer: bool = False
    swift: str | None = None
    bank_name: str | None = None
    email: str | None = None
    phone: str | None = None
    web: str | None = None
    lookup: bool = True  # fill missing name/address from the registry by IČ


@dataclass(frozen=True, slots=True)
class SupplierDraft:
    supplier: Supplier
    notes: tuple[str, ...] = ()


class SetUpSupplier:
    def __init__(self, suppliers: SupplierRepository, registry: CompanyRegistry | None) -> None:
        self._suppliers = suppliers
        self._registry = registry

    def prepare(self, command: SetUpSupplierCommand) -> SupplierDraft:
        if self._suppliers.exists():
            raise ValidationError("This profile already has a supplier; it is not overwritten.")
        if command.vat_payer:
            raise ValidationError(VAT_PAYER_UNSUPPORTED)
        notes: list[str] = []
        name, address = command.name, None
        if command.street and command.postal_code and command.city:
            address = Address(command.street, command.postal_code, command.city, command.country)
        if command.company_id and command.lookup and self._registry and (not name or not address):
            record = self._registry.lookup(command.company_id)
            if record is None:
                raise NotFoundError(f"IČ {command.company_id} not found in the registry")
            name = name or record.name
            address = address or record.address
            notes.append("Name/address prefilled from ARES — check them.")
            if record.vat_id and not command.vat_id:
                notes.append(
                    f"ARES lists DIČ {record.vat_id}; it is not printed unless you pass --dic "
                    "(non-payers print 'Nejsem plátce DPH')."
                )
        if not command.company_id:
            raise ValidationError("The supplier needs an IČ")
        if not name or address is None:
            raise ValidationError(
                "The supplier needs a name and a full address (or an IČ to look up)"
            )
        supplier = Supplier(
            id="supplier",
            name=name,
            address=address,
            company_id=command.company_id,
            vat_id=command.vat_id,
            vat_payer=False,
            email=command.email,
            phone=command.phone,
            web=command.web,
            bank_account=BankAccount.from_czech(
                command.account, swift=command.swift, bank_name=command.bank_name
            ),
        )
        return SupplierDraft(supplier=supplier, notes=tuple(notes))

    def save(self, draft: SupplierDraft) -> None:
        if self._suppliers.exists():
            raise ValidationError("This profile already has a supplier; it is not overwritten.")
        self._suppliers.save(draft.supplier)
