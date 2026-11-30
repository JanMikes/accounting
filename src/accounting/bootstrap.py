"""Composition root — the only place that wires adapters into use cases.

Interfaces (CLI, web) call `build_container()` and talk to use cases; they never construct
repositories themselves. Tests build containers with a temp data dir and a FixedClock.
"""

from __future__ import annotations

from dataclasses import dataclass

from accounting.application.invoicing.amend_invoice import AmendInvoice, RegenerateInvoicePdf
from accounting.application.invoicing.issue_invoice import IssueInvoice
from accounting.application.ports import Clock, InvoiceRenderer
from accounting.infrastructure.clock import SystemClock
from accounting.infrastructure.config import Settings
from accounting.infrastructure.pdf.renderer import WeasyPrintInvoiceRenderer
from accounting.infrastructure.storage.json_repositories import (
    FileDocumentStore,
    JsonClientRepository,
    JsonInvoiceRepository,
    JsonSupplierRepository,
)


@dataclass(frozen=True)
class Container:
    settings: Settings
    clock: Clock
    supplier: JsonSupplierRepository
    clients: JsonClientRepository
    invoices: JsonInvoiceRepository
    documents: FileDocumentStore
    renderer: InvoiceRenderer
    issue_invoice: IssueInvoice
    amend_invoice: AmendInvoice
    regenerate_pdf: RegenerateInvoicePdf


def build_container(
    settings: Settings, clock: Clock | None = None, renderer: InvoiceRenderer | None = None
) -> Container:
    clock = clock or SystemClock()
    layout = settings.layout
    supplier = JsonSupplierRepository(layout)
    clients = JsonClientRepository(layout)
    invoices = JsonInvoiceRepository(layout)
    documents = FileDocumentStore(layout)
    renderer = renderer or WeasyPrintInvoiceRenderer(override_dir=layout.templates_dir)
    return Container(
        settings=settings,
        clock=clock,
        supplier=supplier,
        clients=clients,
        invoices=invoices,
        documents=documents,
        renderer=renderer,
        issue_invoice=IssueInvoice(supplier, clients, invoices, renderer, documents, clock),
        amend_invoice=AmendInvoice(invoices, renderer, documents, clock),
        regenerate_pdf=RegenerateInvoicePdf(invoices, renderer, documents),
    )
