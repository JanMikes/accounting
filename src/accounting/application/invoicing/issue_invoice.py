"""Use case: issue a new invoice.

Two phases so every interface can show a recap and wait for confirmation (business rule):
``prepare()`` builds a fully validated draft without side effects; ``issue()`` persists it and
renders the PDF.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from enum import StrEnum
from pathlib import Path

from accounting.application.ports import (
    ClientRepository,
    Clock,
    DocumentStore,
    InvoiceRenderer,
    InvoiceRepository,
    SupplierRepository,
)
from accounting.domain.errors import NotFoundError, ValidationError
from accounting.domain.invoicing.client import Client
from accounting.domain.invoicing.invoice import Invoice, LineItem
from accounting.domain.invoicing.numbering import next_invoice_number
from accounting.domain.invoicing.recurring import next_service_period
from accounting.domain.invoicing.supplier import VAT_PAYER_UNSUPPORTED
from accounting.domain.shared.bank import BankAccount
from accounting.domain.shared.periods import YearMonth


class AccountChoice(StrEnum):
    AUTO = "auto"  # client's preferred account if set, else supplier default
    PREFERRED = "preferred"  # explicitly confirmed: keep the client's preferred account
    DEFAULT = "default"  # explicitly: the supplier's default account


@dataclass(frozen=True, slots=True)
class ItemInput:
    description: str
    unit_price: Decimal
    quantity: Decimal = Decimal(1)
    unit: str = "ks"


@dataclass(frozen=True, slots=True)
class IssueInvoiceCommand:
    client_id: str
    items: tuple[ItemInput, ...] = ()
    recurring: bool = False  # use the client's recurring item for the next unbilled month
    service_period: YearMonth | None = None  # override which month the recurring item bills
    issue_date: date | None = None  # default: today
    due_days: int | None = None  # default: supplier default (10)
    due_date: date | None = None  # explicit due date wins over due_days
    currency: str | None = None
    account: AccountChoice = AccountChoice.AUTO
    note: str | None = None


@dataclass(frozen=True, slots=True)
class InvoiceDraft:
    invoice: Invoice
    client: Client
    warnings: tuple[str, ...] = field(default=())
    uses_preferred_account: bool = False


@dataclass(frozen=True, slots=True)
class IssuedInvoice:
    invoice: Invoice
    pdf_path: Path


class AccountConfirmationRequired(ValidationError):
    """The client asks for explicit confirmation of the bank account on every invoice."""


class IssueInvoice:
    def __init__(
        self,
        supplier: SupplierRepository,
        clients: ClientRepository,
        invoices: InvoiceRepository,
        renderer: InvoiceRenderer,
        documents: DocumentStore,
        clock: Clock,
    ) -> None:
        self._supplier = supplier
        self._clients = clients
        self._invoices = invoices
        self._renderer = renderer
        self._documents = documents
        self._clock = clock

    def prepare(self, command: IssueInvoiceCommand) -> InvoiceDraft:
        supplier = self._supplier.get()
        if supplier.vat_payer:
            raise ValidationError(VAT_PAYER_UNSUPPORTED)
        client = self._clients.get(command.client_id)
        if client is None:
            raise NotFoundError(f"Unknown client: {command.client_id}")

        issue_date = command.issue_date or self._clock.today()
        existing = self._invoices.all()
        self._guard_chronology(existing, issue_date)

        items = list(self._items(command))
        period: YearMonth | None = None
        if command.recurring:
            if client.recurring is None:
                raise ValidationError(f"Client {client.id} has no recurring item configured")
            client_invoices = [inv for inv in existing if inv.client_id == client.id]
            period = command.service_period or next_service_period(client_invoices, issue_date)
            items.insert(
                0,
                LineItem(
                    description=client.recurring.describe(period),
                    unit_price=client.recurring.amount,
                ),
            )
        if not items:
            raise ValidationError("Specify at least one item (or use the client's recurring item)")

        bank_account, uses_preferred = self._bank_account(
            client, supplier.bank_account, command.account
        )
        due_date = command.due_date or issue_date + timedelta(
            days=command.due_days if command.due_days is not None else supplier.defaults.due_days
        )
        used = [inv.number for inv in existing] + [
            ext.number for ext in self._invoices.external_numbers()
        ]
        number = next_invoice_number(used, issue_date)

        invoice = Invoice(
            number=number,
            supplier_id=supplier.id,
            client_id=client.id,
            supplier=supplier.snapshot(),
            client=client.snapshot(),
            issue_date=issue_date,
            due_date=due_date,
            items=tuple(items),
            bank_account=bank_account,
            currency=command.currency or supplier.defaults.currency,
            constant_symbol=supplier.defaults.constant_symbol,
            payment_method=supplier.defaults.payment_method,
            vat_payer=supplier.vat_payer,
            service_period=period,
            note=command.note,
        )

        warnings: list[str] = []
        if due_date != issue_date + timedelta(days=supplier.defaults.due_days):
            warnings.append(
                f"Non-standard due date: {(due_date - issue_date).days} days "
                f"(default {supplier.defaults.due_days})."
            )
        if uses_preferred:
            warnings.append(f"Paying to the client's preferred account {bank_account.number}.")
        return InvoiceDraft(
            invoice=invoice,
            client=client,
            warnings=tuple(warnings),
            uses_preferred_account=uses_preferred,
        )

    def issue(self, draft: InvoiceDraft) -> IssuedInvoice:
        """Render first, then persist: a rendering failure leaves no half-issued invoice behind."""
        pdf = self._renderer.render_pdf(draft.invoice)
        self._invoices.add(draft.invoice)  # fails if the number got taken meanwhile
        path = self._documents.save_invoice_pdf(draft.invoice.number, pdf)
        return IssuedInvoice(invoice=draft.invoice, pdf_path=path)

    @staticmethod
    def _items(command: IssueInvoiceCommand) -> list[LineItem]:
        return [
            LineItem(
                description=i.description, unit_price=i.unit_price, quantity=i.quantity, unit=i.unit
            )
            for i in command.items
        ]

    @staticmethod
    def _bank_account(
        client: Client, default: BankAccount, choice: AccountChoice
    ) -> tuple[BankAccount, bool]:
        preferred = client.preferred_bank_account
        if preferred is None or choice is AccountChoice.DEFAULT:
            return default, False
        if client.confirm_bank_account and choice is AccountChoice.AUTO:
            raise AccountConfirmationRequired(
                f"Client {client.id} requires confirming the bank account on every invoice: "
                f"keep the preferred account {preferred.number} (--account preferred) "
                f"or use the default {default.number} (--account default)?"
            )
        return preferred, True

    @staticmethod
    def _guard_chronology(existing: list[Invoice], issue_date: date) -> None:
        same_year = [inv.issue_date for inv in existing if inv.issue_date.year == issue_date.year]
        if same_year and issue_date < max(same_year):
            raise ValidationError(
                f"Issue date {issue_date.isoformat()} is before the latest invoice of the year "
                f"({max(same_year).isoformat()}); numbers must follow issue dates."
            )
