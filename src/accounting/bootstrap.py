"""Composition root — the only place that wires adapters into use cases.

Interfaces (CLI, web) call `build_container()` for ONE issuer profile and talk to use cases;
they never construct repositories themselves. A container never sees another profile's files
(docs/decisions/0008). Tests build containers with a temp data root and a FixedClock.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from accounting.application.invoicing.amend_invoice import AmendInvoice, RegenerateInvoicePdf
from accounting.application.invoicing.issue_invoice import IssueInvoice
from accounting.application.ports import Clock, InvoiceRenderer
from accounting.infrastructure.clock import SystemClock
from accounting.infrastructure.config import DataLayout, Settings
from accounting.infrastructure.pdf.renderer import WeasyPrintInvoiceRenderer
from accounting.infrastructure.profiles import Profile, Workspace
from accounting.infrastructure.storage.json_repositories import (
    FileDocumentStore,
    JsonClientRepository,
    JsonInvoiceRepository,
    JsonSupplierRepository,
)


@dataclass(frozen=True)
class Container:
    settings: Settings
    profile: Profile
    clock: Clock
    supplier: JsonSupplierRepository
    clients: JsonClientRepository
    invoices: JsonInvoiceRepository
    documents: FileDocumentStore
    renderer: InvoiceRenderer
    issue_invoice: IssueInvoice
    amend_invoice: AmendInvoice
    regenerate_pdf: RegenerateInvoicePdf

    @property
    def layout(self) -> DataLayout:
        return self.profile.layout


def build_container(
    settings: Settings,
    profile: Profile,
    clock: Clock | None = None,
    renderer: InvoiceRenderer | None = None,
) -> Container:
    clock = clock or SystemClock()
    layout = profile.layout
    supplier = JsonSupplierRepository(layout)
    clients = JsonClientRepository(layout)
    invoices = JsonInvoiceRepository(layout)
    documents = FileDocumentStore(layout)
    renderer = renderer or WeasyPrintInvoiceRenderer(override_dir=layout.templates_dir)
    return Container(
        settings=settings,
        profile=profile,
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


ContainerBuilder = Callable[[Settings, Profile], Container]


class Books:
    """One container per profile under a data root, built on demand — for the web server, which
    serves every profile side by side (`/p/<slug>/…`). Profiles are discovered fresh on each
    lookup, so a profile created while the server runs shows up without a restart."""

    def __init__(self, settings: Settings, builder: ContainerBuilder | None = None) -> None:
        self.settings = settings
        self.workspace = Workspace(settings.data_root)
        self._builder: ContainerBuilder = builder or (lambda s, p: build_container(s, p))
        self._cache: dict[tuple[str, Path], Container] = {}
        self._lock = threading.Lock()

    def profiles(self) -> list[Profile]:
        return self.workspace.profiles()

    def container(self, slug: str) -> Container | None:
        profile = self.workspace.find(slug)
        if profile is None:
            return None
        key = (profile.slug, profile.root)
        with self._lock:
            if key not in self._cache:
                self._cache[key] = self._builder(self.settings, profile)
            return self._cache[key]
