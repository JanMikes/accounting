from __future__ import annotations

import pytest

from accounting.application.invoicing.add_client import AddClient, AddClientCommand, slugify
from accounting.application.ports import CompanyRecord
from accounting.bootstrap import Container
from accounting.domain.errors import NotFoundError, ValidationError
from accounting.domain.shared.party import Address
from accounting.infrastructure.ares import parse_ares

# Shape of an ARES v3 response (fictional company).
ARES_PAYLOAD = {
    "ico": "44444444",
    "obchodniJmeno": "Fiktivní Firma s.r.o.",
    "dic": "CZ44444444",
    "sidlo": {
        "nazevStatu": "Česká republika",
        "nazevObce": "Praha",
        "nazevMestskeCastiObvodu": "Praha 10",
        "nazevCastiObce": "Vršovice",
        "nazevUlice": "Smyšlená",
        "cisloDomovni": 299,
        "cisloOrientacni": 98,
        "psc": 10100,
    },
}


class FakeRegistry:
    def __init__(self, record: CompanyRecord | None) -> None:
        self.record = record
        self.calls: list[str] = []

    def lookup(self, company_id: str) -> CompanyRecord | None:
        self.calls.append(company_id)
        return self.record


def test_parse_ares() -> None:
    record = parse_ares(ARES_PAYLOAD)
    assert record.name == "Fiktivní Firma s.r.o."
    assert record.vat_id == "CZ44444444"
    assert record.address == Address("Smyšlená 299/98", "101 00", "Praha 10", "Česká republika")


def test_parse_ares_village_without_street() -> None:
    payload = {
        "ico": "55555555",
        "obchodniJmeno": "Ves s.r.o.",
        "sidlo": {
            "nazevObce": "Lhota",
            "nazevCastiObce": "Dolní Lhota",
            "cisloDomovni": 12,
            "psc": 73911,
        },
    }
    record = parse_ares(payload)
    assert record.address.street == "Dolní Lhota 12"
    assert record.address.city == "Lhota - Dolní Lhota"
    assert record.address.postal_code == "739 11"


def test_add_client_from_registry(container: Container) -> None:
    registry = FakeRegistry(parse_ares(ARES_PAYLOAD))
    use_case = AddClient(container.clients, registry)
    client = use_case.prepare(AddClientCommand(company_id="44444444"))
    assert client.id == "fiktivni-firma"
    use_case.add(client)
    assert container.clients.get("fiktivni-firma") is not None
    assert registry.calls == ["44444444"]


def test_add_client_errors(container: Container) -> None:
    with pytest.raises(NotFoundError):
        AddClient(container.clients, FakeRegistry(None)).prepare(AddClientCommand(company_id="1"))
    with pytest.raises(ValidationError, match="name and a full address"):
        AddClient(container.clients, None).prepare(AddClientCommand(name="X"))
    with pytest.raises(ValidationError, match="already exists"):
        AddClient(container.clients, None).prepare(
            AddClientCommand(id="acme", name="X", street="a", postal_code="b", city="c")
        )


def test_slugify() -> None:
    assert slugify("Žluťoučký Kůň, a.s.") == "zlutoucky-kun"
    assert (
        slugify("Domov pro seniory, příspěvková organizace")
        == "domov-pro-seniory-prispevkova-organizace"
    )
