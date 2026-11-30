"""Use case: add a client, optionally prefilled from the public business registry (ARES)."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from accounting.application.ports import ClientRepository, CompanyRegistry
from accounting.domain.errors import NotFoundError, ValidationError
from accounting.domain.invoicing.client import Client
from accounting.domain.shared.party import Address


@dataclass(frozen=True, slots=True)
class AddClientCommand:
    id: str | None = None  # slug; derived from the name when omitted
    company_id: str | None = None
    name: str | None = None
    street: str | None = None
    postal_code: str | None = None
    city: str | None = None
    country: str = "Česká republika"
    vat_id: str | None = None
    email: str | None = None
    aliases: tuple[str, ...] = ()
    lookup: bool = True  # fill missing fields from the registry when company_id is given


def slugify(text: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")
    return re.sub(r"-(s-r-o|a-s|spol|v-o-s|z-s)$", "", slug) or "client"


class AddClient:
    def __init__(self, clients: ClientRepository, registry: CompanyRegistry | None) -> None:
        self._clients = clients
        self._registry = registry

    def prepare(self, command: AddClientCommand) -> Client:
        name, address, vat_id = command.name, None, command.vat_id
        if command.street and command.postal_code and command.city:
            address = Address(command.street, command.postal_code, command.city, command.country)
        if command.company_id and command.lookup and self._registry and (not name or not address):
            record = self._registry.lookup(command.company_id)
            if record is None:
                raise NotFoundError(f"IČ {command.company_id} not found in the registry")
            name = name or record.name
            address = address or record.address
            vat_id = vat_id or record.vat_id
        if not name or address is None:
            raise ValidationError("A client needs a name and a full address (or an IČ to look up)")
        client_id = command.id or slugify(name)
        if self._clients.get(client_id) is not None:
            raise ValidationError(f"Client id already exists: {client_id}")
        return Client(
            id=client_id,
            name=name,
            address=address,
            company_id=command.company_id,
            vat_id=vat_id,
            email=command.email,
            aliases=command.aliases,
        )

    def add(self, client: Client) -> None:
        self._clients.add(client)
