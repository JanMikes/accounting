"""Web API handlers — plain functions (container, query/body) → (status, payload).

Kept free of HTTP details so they are unit-testable; `server.py` does the transport.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

from accounting.application.invoicing.issue_invoice import (
    AccountChoice,
    AccountConfirmationRequired,
    IssueInvoiceCommand,
    ItemInput,
)
from accounting.application.invoicing.queries import InvoiceFilter, filter_invoices
from accounting.application.reporting.platform import build_platform_overview
from accounting.application.reporting.stats import build_overview
from accounting.application.reporting.turnover import build_turnover
from accounting.bootstrap import Books, Container
from accounting.domain.errors import DomainError, NotFoundError, ValidationError
from accounting.domain.invoicing.numbering import next_invoice_number
from accounting.domain.invoicing.recurring import next_service_period
from accounting.domain.shared.money import to_decimal
from accounting.domain.shared.periods import YearMonth
from accounting.interfaces import views


@dataclass(frozen=True, slots=True)
class Response:
    status: int
    payload: Any


def _int(query: dict[str, str], key: str) -> int | None:
    value = query.get(key, "").strip()
    if not value:
        return None
    if not value.isdigit():
        raise ValidationError(f"{key} must be a number")
    return int(value)


def _issuer(c: Container) -> str | None:
    try:
        return c.supplier.get().name
    except (DomainError, OSError):
        return None


def profiles(books: Books) -> Response:
    """The profile switcher: every profile under the data root (global, not per profile)."""
    result = []
    for profile in books.profiles():
        c = books.container(profile.slug)
        result.append(views.profile_json(profile, _issuer(c) if c else None))
    return Response(200, {"profiles": result, "default": start_profile(books)})


def start_profile(books: Books) -> str | None:
    """Where `/` leads: config default_profile or the only profile; None when ambiguous."""
    try:
        return books.workspace.resolve(None, {}, books.settings.default_profile).profile.slug
    except DomainError:
        return None


def meta(c: Container) -> Response:
    supplier = c.supplier.get()
    today = c.clock.today()
    used = [i.number for i in c.invoices.all()] + [e.number for e in c.invoices.external_numbers()]
    return Response(
        200,
        {
            "profile": views.profile_json(c.profile, supplier.name),
            "supplier": {"name": supplier.name, "default_account": supplier.bank_account.number},
            "defaults": {
                "due_days": supplier.defaults.due_days,
                "currency": supplier.defaults.currency,
                "item_description": supplier.defaults.default_item_description,
            },
            "today": today.isoformat(),
            "next_number": str(next_invoice_number(used, today)),
            "currency": c.settings.currency,
        },
    )


def clients(c: Container) -> Response:
    invoices = c.invoices.all()
    today = c.clock.today()
    result = []
    for client in sorted(c.clients.all(), key=lambda cl: cl.id):  # stable order = stable colors
        data = views.client_summary(client)
        if client.recurring:
            own = [i for i in invoices if i.client_id == client.id]
            period = next_service_period(own, today)
            data["recurring"]["next_period"] = str(period)
            data["recurring"]["next_description"] = client.recurring.describe(period)
        result.append(data)
    return Response(200, result)


def invoices(c: Container, query: dict[str, str]) -> Response:
    criteria = InvoiceFilter(
        client_id=query.get("client") or None,
        year=_int(query, "year"),
        month=_int(query, "month"),
        text=query.get("q") or None,
    )
    found = filter_invoices(c.invoices.all(), criteria)
    return Response(
        200,
        {
            "invoices": [
                views.invoice_summary(i, c.documents.invoice_pdf_path(i.number) is not None)
                for i in found
            ],
            "years": sorted({i.issue_date.year for i in c.invoices.all()}, reverse=True),
            "external_numbers": [str(e.number) for e in c.invoices.external_numbers()],
        },
    )


def overview(c: Container, query: dict[str, str]) -> Response:
    year = _int(query, "year")
    client_id = query.get("client") or None
    invoices = c.invoices.all()
    result = build_overview(
        invoices,
        today=c.clock.today(),
        currency=c.settings.currency,
        client_id=client_id,
        year=year,
    )
    payload = views.overview_json(result)
    platform_months = c.platform_income.months()
    # platform income has no clients: only part of the unfiltered overview
    payload["platform"] = (
        None
        if client_id
        else views.platform_overview_json(build_platform_overview(platform_months, "stripe", year))
    )
    payload["turnover"] = views.turnover_json(
        build_turnover(invoices, platform_months, c.clock.today(), c.settings.currency)
    )
    return Response(200, payload)


def _command(body: dict[str, Any]) -> IssueInvoiceCommand:
    if not isinstance(body.get("client_id"), str):
        raise ValidationError("client_id is required")
    items = []
    for raw in body.get("items") or []:
        description = str(raw.get("description", "")).strip()
        price = str(raw.get("unit_price", "")).strip()
        if not description and not price:
            continue  # ignore fully empty rows from the form
        items.append(
            ItemInput(
                description=description,
                unit_price=to_decimal(price or "0"),
                quantity=to_decimal(str(raw.get("quantity") or "1")),
            )
        )

    def optional_date(key: str) -> date | None:
        value = body.get(key)
        return date.fromisoformat(value) if value else None

    due_days = body.get("due_days")
    try:
        account = AccountChoice(body.get("account") or "auto")
    except ValueError as exc:
        raise ValidationError("account must be auto, preferred or default") from exc
    return IssueInvoiceCommand(
        client_id=body["client_id"],
        items=tuple(items),
        recurring=bool(body.get("recurring")),
        service_period=YearMonth.parse(body["period"]) if body.get("period") else None,
        issue_date=optional_date("issue_date"),
        due_days=int(due_days) if due_days not in (None, "") else None,
        due_date=optional_date("due_date"),
        account=account,
        note=body.get("note") or None,
    )


def preview_invoice(c: Container, body: dict[str, Any]) -> Response:
    try:
        draft = c.issue_invoice.prepare(_command(body))
    except AccountConfirmationRequired as exc:
        return Response(409, {"error": str(exc), "code": "account_confirmation_required"})
    return Response(
        200,
        {
            "invoice": views.invoice_detail(draft.invoice),
            "warnings": list(draft.warnings),
            "uses_preferred_account": draft.uses_preferred_account,
        },
    )


def issue_invoice(c: Container, body: dict[str, Any]) -> Response:
    """Issues only with `confirm: true`, for the profile the form was opened in, and when the
    previewed number still matches."""
    if body.get("confirm") is not True:
        raise ValidationError("Issuing requires explicit confirmation (confirm: true)")
    if body.get("profile") != c.profile.slug:
        return Response(
            409,
            {
                "error": f"This form belongs to profile {body.get('profile')!r}, "
                f"not {c.profile.slug!r} — reload the page."
            },
        )
    try:
        draft = c.issue_invoice.prepare(_command(body))
    except AccountConfirmationRequired as exc:
        return Response(409, {"error": str(exc), "code": "account_confirmation_required"})
    expected = body.get("expected_number")
    if expected and expected != str(draft.invoice.number):
        return Response(
            409,
            {
                "error": f"Number changed to {draft.invoice.number} since the preview — review again."
            },
        )
    issued = c.issue_invoice.issue(draft)
    return Response(201, {"invoice": views.invoice_detail(issued.invoice)})


def handle(c: Container, method: str, path: str, query: dict[str, str], body: Any) -> Response:
    """Route an API request of one profile (the server strips ``/p/<slug>``).
    Domain errors become 4xx with a readable message."""
    routes_get = {
        "/api/meta": lambda: meta(c),
        "/api/clients": lambda: clients(c),
        "/api/invoices": lambda: invoices(c, query),
        "/api/overview": lambda: overview(c, query),
    }
    routes_post = {
        "/api/invoices/preview": lambda: preview_invoice(c, body),
        "/api/invoices": lambda: issue_invoice(c, body),
    }
    table = routes_get if method == "GET" else routes_post if method == "POST" else {}
    handler = table.get(path)
    if handler is None:
        return Response(404, {"error": "Not found"})
    if method == "POST" and not isinstance(body, dict):
        return Response(400, {"error": "Expected a JSON object"})
    try:
        return handler()
    except NotFoundError as exc:
        return Response(404, {"error": str(exc)})
    except (DomainError, ValueError) as exc:
        return Response(422, {"error": str(exc)})
