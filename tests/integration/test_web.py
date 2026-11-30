from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from dataclasses import replace
from typing import Any

import pytest

from accounting.bootstrap import Books, Container
from accounting.infrastructure.config import Settings
from accounting.interfaces.web import api
from accounting.interfaces.web.server import create_server
from tests.conftest import PROFILE, FakeRenderer, make_builder, other_supplier, seed_profile

P = f"/p/{PROFILE}"


def body(**extra: Any) -> dict[str, Any]:
    return {
        "client_id": "acme",
        "items": [{"description": "Vývoj", "unit_price": "1000", "quantity": "1"}],
        "profile": PROFILE,
        **extra,
    }


# ── API handlers (no HTTP) ────────────────────────────────────────────


def test_meta_and_clients(container: Container) -> None:
    meta = api.handle(container, "GET", "/api/meta", {}, None).payload
    assert meta["next_number"] == "20260001"
    clients = api.handle(container, "GET", "/api/clients", {}, None).payload
    assert [c["id"] for c in clients] == [
        "acme",
        "prefers",
        "retainer",
    ]  # stable alphabetical order
    retainer = next(c for c in clients if c["id"] == "retainer")
    assert retainer["recurring"]["next_description"] == "Měsíční podpora (Listopad 2026)"


def test_preview_then_issue(container: Container) -> None:
    preview = api.handle(container, "POST", "/api/invoices/preview", {}, body())
    assert preview.status == 200 and preview.payload["invoice"]["number"] == "20260001"
    assert container.invoices.all() == []
    issued = api.handle(
        container, "POST", "/api/invoices", {}, body(confirm=True, expected_number="20260001")
    )
    assert issued.status == 201
    listed = api.handle(container, "GET", "/api/invoices", {"year": "2026"}, None).payload
    assert [i["number"] for i in listed["invoices"]] == ["20260001"]
    assert listed["invoices"][0]["has_pdf"] is True


def test_issue_requires_confirm_and_matching_number(container: Container) -> None:
    assert api.handle(container, "POST", "/api/invoices", {}, body()).status == 422
    stale = api.handle(
        container, "POST", "/api/invoices", {}, body(confirm=True, expected_number="20260009")
    )
    assert stale.status == 409
    assert container.invoices.all() == []


def test_account_confirmation_maps_to_409(container: Container) -> None:
    response = api.handle(container, "POST", "/api/invoices/preview", {}, body(client_id="prefers"))
    assert response.status == 409 and response.payload["code"] == "account_confirmation_required"
    ok = api.handle(
        container,
        "POST",
        "/api/invoices/preview",
        {},
        body(client_id="prefers", account="preferred"),
    )
    assert ok.status == 200


def test_empty_item_rows_are_ignored_for_recurring(container: Container) -> None:
    payload = {
        "client_id": "retainer",
        "recurring": True,
        "items": [{"description": "", "unit_price": ""}],
    }
    response = api.handle(container, "POST", "/api/invoices/preview", {}, payload)
    assert response.status == 200
    assert len(response.payload["invoice"]["items"]) == 1


def test_validation_errors_are_422(container: Container) -> None:
    response = api.handle(
        container,
        "POST",
        "/api/invoices/preview",
        {},
        body(items=[{"description": "X", "unit_price": "-5"}]),
    )
    assert response.status == 422 and "positive" in response.payload["error"]
    assert api.handle(container, "GET", "/api/invoices", {"year": "abc"}, None).status == 422
    assert api.handle(container, "GET", "/api/nope", {}, None).status == 404


def test_overview_endpoint(container: Container) -> None:
    api.handle(container, "POST", "/api/invoices", {}, body(confirm=True))
    o = api.handle(container, "GET", "/api/overview", {"year": "2026"}, None).payload
    assert o["total"] == "1000.00" and len(o["by_month"]) == 12


# ── real HTTP server: transport security ───────────────────────────────


@pytest.fixture
def books(settings: Settings, renderer: FakeRenderer) -> Books:
    return Books(settings, make_builder(renderer))


@pytest.fixture
def server_url(books: Books) -> Iterator[str]:
    server = create_server(books, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def request(
    url: str, method: str = "GET", data: Any = None, headers: dict[str, str] | None = None
) -> tuple[int, bytes, dict[str, str]]:
    raw = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=raw, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req) as res:
            return res.status, res.read(), dict(res.headers)
    except urllib.error.HTTPError as err:
        return err.code, err.read(), dict(err.headers)


def test_static_and_api_over_http(server_url: str) -> None:
    status, html, headers = request(server_url + P + "/")
    assert status == 200 and b"<title>Fakturace</title>" in html
    assert "default-src 'self'" in headers["Content-Security-Policy"]
    status, raw, _ = request(server_url + P + "/api/meta")
    assert status == 200 and json.loads(raw)["next_number"] == "20260001"


def test_cross_origin_post_is_refused(server_url: str, container: Container) -> None:
    headers = {"Content-Type": "application/json", "Origin": "https://evil.example"}
    status, _, _ = request(server_url + P + "/api/invoices", "POST", body(confirm=True), headers)
    assert status == 403
    status, _, _ = request(
        server_url + P + "/api/invoices",
        "POST",
        body(confirm=True),
        {"Content-Type": "application/json"},
    )
    assert status == 403  # missing Origin
    assert container.invoices.all() == []


def test_same_origin_post_needs_json(server_url: str, container: Container) -> None:
    status, _, _ = request(
        server_url + P + "/api/invoices",
        "POST",
        body(confirm=True),
        {"Content-Type": "text/plain", "Origin": server_url},
    )
    assert status == 415
    status, raw, _ = request(
        server_url + P + "/api/invoices",
        "POST",
        body(confirm=True),
        {"Content-Type": "application/json", "Origin": server_url},
    )
    assert status == 201, raw
    assert len(container.invoices.all()) == 1


def test_foreign_host_header_is_refused(server_url: str) -> None:
    status, _, _ = request(server_url + P + "/api/meta", headers={"Host": "attacker.example"})
    assert status == 403


def test_pdf_served_by_number_only(server_url: str, container: Container) -> None:
    api.handle(container, "POST", "/api/invoices", {}, body(confirm=True))
    status, pdf, headers = request(server_url + P + "/pdf/20260001")
    assert (
        status == 200 and pdf.startswith(b"%PDF") and headers["Content-Type"] == "application/pdf"
    )
    for bad in ("/pdf/../../etc/passwd", "/pdf/20260002", "/pdf/%2e%2e%2fdata"):
        status, _, _ = request(server_url + P + bad)
        assert status == 404


@pytest.fixture
def named_server_url(books: Books) -> Iterator[str]:
    server = create_server(books, port=0, extra_hostnames=frozenset({"Accounting.Local"}))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def test_configured_hostname_is_accepted(named_server_url: str, container: Container) -> None:
    port = named_server_url.rsplit(":", 1)[1]
    status, _, _ = request(
        named_server_url + P + "/api/meta", headers={"Host": f"accounting.local:{port}"}
    )
    assert status == 200
    status, _, _ = request(
        named_server_url + P + "/api/meta", headers={"Host": f"other.local:{port}"}
    )
    assert status == 403
    headers = {
        "Host": f"accounting.local:{port}",
        "Origin": f"http://accounting.local:{port}",
        "Content-Type": "application/json",
    }
    status, raw, _ = request(
        named_server_url + P + "/api/invoices", "POST", body(confirm=True), headers
    )
    assert status == 201, raw


def test_unconfigured_hostname_is_refused(server_url: str) -> None:
    port = server_url.rsplit(":", 1)[1]
    status, _, _ = request(
        server_url + P + "/api/meta", headers={"Host": f"accounting.local:{port}"}
    )
    assert status == 403


# ── profiles: routing, switcher, isolation ─────────────────────────────


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def raw_get(url: str) -> tuple[int, dict[str, str]]:
    opener = urllib.request.build_opener(NoRedirect)
    try:
        with opener.open(url) as res:
            return res.status, dict(res.headers)
    except urllib.error.HTTPError as err:
        return err.code, dict(err.headers)


def test_root_redirects_to_the_only_profile(server_url: str) -> None:
    status, headers = raw_get(server_url + "/")
    assert status == 302 and headers["Location"] == f"/p/{PROFILE}/"
    status, headers = raw_get(server_url + P)
    assert status == 302 and headers["Location"] == f"/p/{PROFILE}/"


def test_old_unprefixed_routes_are_gone(server_url: str, container: Container) -> None:
    api.handle(container, "POST", "/api/invoices", {}, body(confirm=True))
    for path in ("/api/meta", "/api/invoices", "/pdf/20260001", "/p/nobody/api/meta",
                 "/p/../api/meta", "/p/root/api/meta", "/p/Jana/api/meta"):  # fmt: skip
        status, _, _ = request(server_url + path)
        assert status == 404, path
    headers = {"Content-Type": "application/json", "Origin": server_url}
    status, _, _ = request(server_url + "/api/invoices", "POST", body(confirm=True), headers)
    assert status == 404


def test_issue_refuses_a_form_of_another_profile(container: Container) -> None:
    response = api.handle(
        container, "POST", "/api/invoices", {}, body(confirm=True, profile="petr")
    )
    assert response.status == 409 and "reload" in response.payload["error"]
    response = api.handle(
        container, "POST", "/api/invoices", {}, {**body(confirm=True), "profile": None}
    )
    assert response.status == 409
    assert container.invoices.all() == []


@pytest.fixture
def two_profile_url(settings: Settings, renderer: FakeRenderer) -> Iterator[str]:
    seed_profile(settings.data_root, "petr", other_supplier())
    server = create_server(Books(settings, make_builder(renderer)), port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def test_switcher_api_and_isolation(two_profile_url: str) -> None:
    url = two_profile_url
    status, raw, _ = request(url + "/api/profiles")
    payload = json.loads(raw)
    assert status == 200 and payload["default"] is None  # ambiguous: no silent default
    assert [(p["slug"], p["issuer"]) for p in payload["profiles"]] == [
        ("jana", "Testovací Dodavatel"),
        ("petr", "Petr Druhý"),
    ]
    status, html, _ = request(url + "/")
    assert status == 200 and b"profile-switch" in html  # picker page, no redirect

    headers = {"Content-Type": "application/json", "Origin": url}
    status, raw, _ = request(
        url + "/p/petr/api/invoices", "POST", body(confirm=True, profile="petr"), headers
    )
    assert status == 201, raw
    assert json.loads(raw)["invoice"]["supplier"]["name"] == "Petr Druhý"
    assert json.loads(request(url + "/p/petr/api/meta")[1])["next_number"] == "20260002"
    assert json.loads(request(url + "/p/jana/api/meta")[1])["next_number"] == "20260001"
    assert request(url + "/p/petr/pdf/20260001")[0] == 200
    assert request(url + "/p/jana/pdf/20260001")[0] == 404  # PDFs stay in their profile
    jana = json.loads(request(url + "/p/jana/api/invoices")[1])
    assert jana["invoices"] == []
    # posting with the URL of one profile and the form of another is refused
    status, _, _ = request(
        url + "/p/jana/api/invoices", "POST", body(confirm=True, profile="petr"), headers
    )
    assert status == 409


def test_config_default_profile_is_the_start_page(
    settings: Settings, renderer: FakeRenderer
) -> None:
    seed_profile(settings.data_root, "petr", other_supplier())
    books = Books(replace(settings, default_profile="petr"), make_builder(renderer))
    assert api.profiles(books).payload["default"] == "petr"
    assert api.start_profile(books) == "petr"
