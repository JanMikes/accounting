from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from accounting.application.invoicing.issue_invoice import (
    AccountChoice,
    AccountConfirmationRequired,
    IssueInvoiceCommand,
    ItemInput,
)
from accounting.bootstrap import Container
from accounting.domain.errors import NotFoundError, ValidationError
from accounting.domain.shared.periods import YearMonth
from tests.conftest import PREFERRED_ACCOUNT, SUPPLIER_ACCOUNT, FakeRenderer

ONE_ITEM = (ItemInput("Programování", Decimal(1000)),)


def issue(container: Container, **kwargs: object) -> str:
    command = IssueInvoiceCommand(**{"client_id": "acme", "items": ONE_ITEM, **kwargs})  # type: ignore[arg-type]
    return str(
        container.issue_invoice.issue(container.issue_invoice.prepare(command)).invoice.number
    )


def test_defaults_today_plus_ten_days_constant_symbol(container: Container) -> None:
    draft = container.issue_invoice.prepare(IssueInvoiceCommand(client_id="acme", items=ONE_ITEM))
    inv = draft.invoice
    assert str(inv.number) == "20260001"
    assert inv.issue_date == date(2026, 11, 20)
    assert inv.due_date == date(2026, 11, 30)
    assert inv.constant_symbol == "0308"
    assert inv.variable_symbol == "20260001"
    assert inv.currency == "CZK"
    assert inv.bank_account.number == SUPPLIER_ACCOUNT
    assert draft.warnings == ()


def test_prepare_has_no_side_effects(container: Container, renderer: FakeRenderer) -> None:
    container.issue_invoice.prepare(IssueInvoiceCommand(client_id="acme", items=ONE_ITEM))
    assert container.invoices.all() == []
    assert renderer.rendered == []


def test_issue_persists_record_and_pdf(container: Container) -> None:
    number = issue(container)
    stored = container.invoices.all()
    assert [str(i.number) for i in stored] == [number]
    pdf = container.documents.invoice_pdf_path(stored[0].number)
    assert pdf is not None and pdf.name == f"Vydaná faktura - {number}.pdf"


def test_sequence_continues(container: Container) -> None:
    assert [issue(container), issue(container), issue(container)] == [
        "20260001",
        "20260002",
        "20260003",
    ]


def test_non_default_due_days_warns(container: Container) -> None:
    draft = container.issue_invoice.prepare(
        IssueInvoiceCommand(client_id="acme", items=ONE_ITEM, due_days=7)
    )
    assert draft.invoice.due_date == date(2026, 11, 27)
    assert any("Non-standard due date" in w for w in draft.warnings)


def test_explicit_due_date_wins(container: Container) -> None:
    draft = container.issue_invoice.prepare(
        IssueInvoiceCommand(
            client_id="acme", items=ONE_ITEM, due_days=7, due_date=date(2026, 12, 24)
        )
    )
    assert draft.invoice.due_date == date(2026, 12, 24)


def test_client_with_confirmation_rule_requires_explicit_account(container: Container) -> None:
    with pytest.raises(AccountConfirmationRequired):
        container.issue_invoice.prepare(IssueInvoiceCommand(client_id="prefers", items=ONE_ITEM))


def test_preferred_account_used_when_confirmed(container: Container) -> None:
    draft = container.issue_invoice.prepare(
        IssueInvoiceCommand(client_id="prefers", items=ONE_ITEM, account=AccountChoice.PREFERRED)
    )
    assert draft.invoice.bank_account.number == PREFERRED_ACCOUNT
    assert draft.uses_preferred_account
    request = draft.invoice.payment_request()
    assert request is not None and request.iban == draft.invoice.bank_account.iban


def test_default_account_can_be_chosen_instead(container: Container) -> None:
    draft = container.issue_invoice.prepare(
        IssueInvoiceCommand(client_id="prefers", items=ONE_ITEM, account=AccountChoice.DEFAULT)
    )
    assert draft.invoice.bank_account.number == SUPPLIER_ACCOUNT


def test_recurring_item_bills_next_month(container: Container) -> None:
    first = container.issue_invoice.prepare(
        IssueInvoiceCommand(client_id="retainer", recurring=True)
    )
    assert first.invoice.items[0].description == "Měsíční podpora (Listopad 2026)"
    assert first.invoice.items[0].unit_price == Decimal(1500)
    container.issue_invoice.issue(first)
    second = container.issue_invoice.prepare(
        IssueInvoiceCommand(client_id="retainer", recurring=True)
    )
    assert second.invoice.service_period == YearMonth(2026, 12)
    assert second.invoice.items[0].description == "Měsíční podpora (Prosinec 2026)"


def test_recurring_with_extra_items_and_explicit_period(container: Container) -> None:
    draft = container.issue_invoice.prepare(
        IssueInvoiceCommand(
            client_id="retainer",
            recurring=True,
            service_period=YearMonth(2027, 1),
            items=(ItemInput("Implementace", Decimal(3000)),),
        )
    )
    assert [i.description for i in draft.invoice.items] == [
        "Měsíční podpora (Leden 2027)",
        "Implementace",
    ]
    assert draft.invoice.total == Decimal(4500)


def test_recurring_needs_configuration(container: Container) -> None:
    with pytest.raises(ValidationError, match="no recurring"):
        container.issue_invoice.prepare(IssueInvoiceCommand(client_id="acme", recurring=True))


def test_needs_items_and_known_client(container: Container) -> None:
    with pytest.raises(ValidationError, match="at least one item"):
        container.issue_invoice.prepare(IssueInvoiceCommand(client_id="acme"))
    with pytest.raises(NotFoundError):
        container.issue_invoice.prepare(IssueInvoiceCommand(client_id="nobody", items=ONE_ITEM))


def test_issue_date_cannot_precede_latest_invoice_of_the_year(container: Container) -> None:
    issue(container)  # 2026-11-20
    with pytest.raises(ValidationError, match="before the latest invoice"):
        container.issue_invoice.prepare(
            IssueInvoiceCommand(client_id="acme", items=ONE_ITEM, issue_date=date(2026, 11, 1))
        )


def test_new_year_starts_new_series(container: Container) -> None:
    issue(container)
    assert issue(container, issue_date=date(2027, 1, 3)) == "20270001"


def test_snapshot_freezes_client_details(container: Container) -> None:
    issue(container)
    stored = container.invoices.all()[0]
    assert stored.client.name == "Acme s.r.o."
    assert stored.supplier.name == "Testovací Dodavatel"


def test_render_failure_leaves_nothing_behind(container: Container, renderer: FakeRenderer) -> None:
    draft = container.issue_invoice.prepare(IssueInvoiceCommand(client_id="acme", items=ONE_ITEM))

    def boom(_invoice: object) -> bytes:
        raise RuntimeError("renderer down")

    renderer.render_pdf = boom  # type: ignore[method-assign,assignment]
    with pytest.raises(RuntimeError):
        container.issue_invoice.issue(draft)
    assert container.invoices.all() == []


def test_amend_keeps_history_and_rerenders(container: Container, renderer: FakeRenderer) -> None:
    from accounting.application.invoicing.amend_invoice import AmendInvoiceCommand

    number = issue(container)
    original, amended = container.amend_invoice.preview(
        AmendInvoiceCommand(
            number=container.invoices.all()[0].number, reason="překlep", due_date=date(2026, 12, 5)
        )
    )
    container.amend_invoice.apply(amended)
    stored = container.invoices.all()[0]
    assert stored.due_date == date(2026, 12, 5)
    assert stored.amendments[0].changes[0].old == original.due_date.isoformat()
    assert renderer.rendered == [number, number]


def test_vat_payer_supplier_cannot_issue_yet(container: Container) -> None:
    """VAT invoices (rates, tax base, recap) are not implemented — refuse rather than issue a
    wrong tax document."""
    from dataclasses import replace

    container.supplier.save(replace(container.supplier.get(), vat_payer=True))
    with pytest.raises(ValidationError, match="not supported"):
        issue(container, client_id="acme", items=(ItemInput("Vývoj", Decimal(1000)),))
    assert container.invoices.all() == []
