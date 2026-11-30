"""`accounting invoices …` — issue, list, show, amend, regenerate invoices."""

from __future__ import annotations

import re
import subprocess
import sys
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Annotated

import typer

from accounting.application.invoicing.amend_invoice import AmendInvoiceCommand
from accounting.application.invoicing.external_numbers import RegisterExternalNumber
from accounting.application.invoicing.issue_invoice import (
    AccountChoice,
    AccountConfirmationRequired,
    IssueInvoiceCommand,
    ItemInput,
)
from accounting.application.invoicing.queries import InvoiceFilter, filter_invoices
from accounting.domain.errors import NotFoundError, ValidationError
from accounting.domain.invoicing.invoice import LineItem
from accounting.domain.invoicing.numbering import InvoiceNumber
from accounting.domain.shared.money import to_decimal
from accounting.domain.shared.periods import YearMonth
from accounting.interfaces import views
from accounting.interfaces.cli.context import (
    console,
    container,
    domain_errors,
    fail,
    issuer_banner,
    issuer_name,
    print_json,
    resolve_client,
)
from accounting.interfaces.cli.presenters import invoices_table, recap_lines
from accounting.localization.cs import format_money

app = typer.Typer(help="Issue and browse invoices.", no_args_is_help=True)
external_app = typer.Typer(
    help="Numbers of the series used outside the app (they block reuse, no statistics).",
    no_args_is_help=True,
)
app.add_typer(external_app, name="external")

ITEM_HELP = "Line item 'DESCRIPTION=PRICE' or 'DESCRIPTION=QTYxPRICE'. Repeatable."
_ITEM_RE = re.compile(r"^(?P<desc>.+?)=(?:(?P<qty>[\d.,]+)\s*[x×*]\s*)?(?P<price>[\d\s.,]+)$")


def parse_item(text: str) -> ItemInput:
    match = _ITEM_RE.match(text.strip())
    if not match:
        raise ValidationError(
            f"Cannot parse item {text!r}; use 'Description=1000' or 'Description=2x500'"
        )
    quantity = to_decimal(match.group("qty")) if match.group("qty") else Decimal(1)
    return ItemInput(
        description=match.group("desc").strip(),
        unit_price=to_decimal(match.group("price")),
        quantity=quantity,
    )


def _number(value: str) -> InvoiceNumber:
    with domain_errors():
        return InvoiceNumber.parse(value)


def _interactive() -> bool:
    return sys.stdin.isatty()


@app.command("new")
def new(
    ctx: typer.Context,
    client: Annotated[str, typer.Option("--client", "-c", help="Client id, alias, name or IČ.")],
    amount: Annotated[
        str | None, typer.Option("--amount", "-a", help="Amount of a single item (with --desc).")
    ] = None,
    desc: Annotated[
        str | None, typer.Option("--desc", "-d", help="Description of the single item.")
    ] = None,
    item: Annotated[list[str] | None, typer.Option("--item", "-i", help=ITEM_HELP)] = None,
    recurring: Annotated[
        bool,
        typer.Option(
            "--recurring", "-r", help="Add the client's recurring item for the next month."
        ),
    ] = False,
    period: Annotated[
        str | None,
        typer.Option(help="Billing month for --recurring (YYYY-MM); default: next unbilled."),
    ] = None,
    issue_date: Annotated[
        str | None, typer.Option("--issue-date", help="YYYY-MM-DD; default today.")
    ] = None,
    due_days: Annotated[
        int | None, typer.Option("--due-days", help="Default from supplier (10).")
    ] = None,
    due_date: Annotated[str | None, typer.Option("--due-date", help="Explicit YYYY-MM-DD.")] = None,
    currency: Annotated[str | None, typer.Option(help="Default CZK.")] = None,
    account: Annotated[
        AccountChoice,
        typer.Option(help="Bank account: auto | preferred (client's) | default (supplier's)."),
    ] = AccountChoice.AUTO,
    note: Annotated[str | None, typer.Option(help="Internal note stored on the record.")] = None,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Only show the recap; write nothing.")
    ] = False,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Skip the confirmation prompt.")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Machine-readable output.")] = False,
) -> None:
    """Issue a new invoice: shows a recap and asks for confirmation before writing anything."""
    c = container(ctx, write=True)
    with domain_errors():
        target = resolve_client(c, client)
        items = [parse_item(i) for i in item or []]
        if amount is not None:
            description = desc or c.supplier.get().defaults.default_item_description
            items.append(ItemInput(description=description, unit_price=to_decimal(amount)))
        elif desc is not None:
            raise ValidationError("--desc needs --amount")
        command = IssueInvoiceCommand(
            client_id=target.id,
            items=tuple(items),
            recurring=recurring,
            service_period=YearMonth.parse(period) if period else None,
            issue_date=date.fromisoformat(issue_date) if issue_date else None,
            due_days=due_days,
            due_date=date.fromisoformat(due_date) if due_date else None,
            currency=currency,
            account=account,
            note=note,
        )
        try:
            draft = c.issue_invoice.prepare(command)
        except AccountConfirmationRequired as exc:
            if not _interactive() or yes or as_json:
                fail(f"{exc}", code=2)
            preferred = target.preferred_bank_account
            assert preferred is not None
            keep = typer.confirm(
                f"{target.name} — keep the preferred account {preferred.number}?", default=True
            )
            command = replace(
                command, account=AccountChoice.PREFERRED if keep else AccountChoice.DEFAULT
            )
            draft = c.issue_invoice.prepare(command)

        if as_json and dry_run:
            print_json(
                {
                    "profile": views.profile_json(c.profile, draft.invoice.supplier.name),
                    "draft": views.invoice_detail(draft.invoice),
                    "warnings": list(draft.warnings),
                }
            )
            return
        if not as_json:
            console.rule("Recap")
            console.print(issuer_banner(ctx))
            for line in recap_lines(draft.invoice, draft.warnings):
                console.print(line)
            console.rule()
        if dry_run:
            console.print("[dim]Dry run — nothing written.[/]")
            return
        if not yes:
            if not _interactive():
                fail("Not a terminal: re-run with --yes after confirming the recap.", code=2)
            prompt = f"Issue this invoice as {draft.invoice.supplier.name} [{c.profile.slug}]?"
            if not typer.confirm(prompt, default=False):
                console.print("Cancelled.")
                raise typer.Exit(1)
        issued = c.issue_invoice.issue(draft)
    if as_json:
        print_json(
            {
                "profile": views.profile_json(c.profile, issued.invoice.supplier.name),
                "invoice": views.invoice_detail(issued.invoice),
                "pdf": str(issued.pdf_path),
            }
        )
    else:
        console.print(f"[green]Issued {issued.invoice.number}[/] → {issued.pdf_path}")


@app.command("list")
def list_(
    ctx: typer.Context,
    client: Annotated[str | None, typer.Option("--client", "-c")] = None,
    year: Annotated[int | None, typer.Option("--year", "-y")] = None,
    month: Annotated[int | None, typer.Option("--month", "-m")] = None,
    search: Annotated[
        str | None, typer.Option("--search", "-s", help="Text in number/client/items.")
    ] = None,
    limit: Annotated[int | None, typer.Option("--limit", "-n")] = None,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """List invoices, newest first."""
    c = container(ctx)
    with domain_errors():
        client_id = resolve_client(c, client).id if client else None
        found = filter_invoices(
            c.invoices.all(),
            InvoiceFilter(client_id=client_id, year=year, month=month, text=search),
        )[:limit]
        external = c.invoices.external_numbers()
    if as_json:
        print_json(
            {
                "profile": views.profile_json(c.profile, issuer_name(c)),
                "invoices": [
                    views.invoice_summary(i, c.documents.invoice_pdf_path(i.number) is not None)
                    for i in found
                ],
                "external_numbers": [str(e.number) for e in external],
            }
        )
        return
    console.print(issuer_banner(ctx))
    console.print(invoices_table(found))
    if found:
        currencies = {i.currency for i in found}
        if len(currencies) == 1:
            total = sum((i.total for i in found), Decimal(0))
            console.print(f"\n{len(found)} invoices, total {format_money(total, currencies.pop())}")
    if external:
        numbers = ", ".join(str(e.number) for e in external)
        console.print(f"[dim]Numbers used outside the app (no details): {numbers}[/]")


@app.command("show")
def show(
    ctx: typer.Context,
    number: str,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Show one invoice in detail."""
    c = container(ctx)
    inv_number = _number(number)
    with domain_errors():
        invoice = c.invoices.get(inv_number)
        if invoice is None:
            external = next(
                (e for e in c.invoices.external_numbers() if e.number == inv_number), None
            )
            if external:
                fail(
                    f"{number} was used outside the app; no details on file. {external.note or ''}"
                )
            raise NotFoundError(f"Invoice {number} not found")
    pdf = c.documents.invoice_pdf_path(invoice.number)
    if as_json:
        print_json({**views.invoice_detail(invoice), "pdf": str(pdf) if pdf else None})
        return
    for line in recap_lines(invoice):
        console.print(line)
    console.print(f"Origin       {invoice.origin.value}")
    for amendment in invoice.amendments:
        console.print(f"Amended      {amendment.at:%Y-%m-%d %H:%M} — {amendment.reason}")
        for change in amendment.changes:
            console.print(f"               {change.field}: {change.old} → {change.new}")
    console.print(f"PDF          {pdf or '(missing — run regenerate)'}")


@app.command("regenerate")
def regenerate(ctx: typer.Context, number: str) -> None:
    """Re-render the PDF from the stored record (record unchanged)."""
    c = container(ctx, write=True)
    with domain_errors():
        path = c.regenerate_pdf(_number(number))
    console.print(f"[green]Regenerated[/] {path}")


@app.command("render")
def render(
    ctx: typer.Context,
    number: str,
    output: Annotated[Path, typer.Option("--output", "-o", help="Target .pdf or .html file.")],
) -> None:
    """Render an invoice to an arbitrary path (data dir untouched) — for previews and checks."""
    c = container(ctx)
    with domain_errors():
        invoice = c.invoices.get(_number(number))
        if invoice is None:
            raise NotFoundError(f"Invoice {number} not found")
        if output.suffix.lower() == ".html":
            output.write_text(c.renderer.render_html(invoice), encoding="utf-8")
        else:
            output.write_bytes(c.renderer.render_pdf(invoice))
    console.print(f"Rendered {output}")


@app.command("amend")
def amend(
    ctx: typer.Context,
    number: str,
    reason: Annotated[str, typer.Option(help="Why — stored in the amendment log. Required.")],
    due_date: Annotated[str | None, typer.Option("--due-date")] = None,
    item: Annotated[
        list[str] | None, typer.Option("--item", "-i", help=f"Replaces ALL items. {ITEM_HELP}")
    ] = None,
    note: Annotated[str | None, typer.Option()] = None,
    yes: Annotated[bool, typer.Option("--yes", "-y")] = False,
) -> None:
    """Correct an issued invoice (only on explicit instruction). Original values stay in the log."""
    c = container(ctx, write=True)
    with domain_errors():
        items = (
            tuple(
                LineItem(description=i.description, unit_price=i.unit_price, quantity=i.quantity)
                for i in (parse_item(x) for x in item)
            )
            if item
            else None
        )
        original, amended = c.amend_invoice.preview(
            AmendInvoiceCommand(
                number=_number(number),
                reason=reason,
                due_date=date.fromisoformat(due_date) if due_date else None,
                items=items,
                note=note,
            )
        )
        console.rule("Amendment")
        console.print(issuer_banner(ctx))
        console.print(f"Invoice      {original.number}  ({original.client.name})")
        for change in amended.amendments[-1].changes:
            console.print(f"{change.field}: {change.old} → {change.new}")
        console.rule()
        if not yes:
            if not _interactive():
                fail("Not a terminal: re-run with --yes after confirming.", code=2)
            prompt = f"Amend {original.number} of {original.supplier.name} [{c.profile.slug}]?"
            if not typer.confirm(prompt, default=False):
                raise typer.Exit(1)
        path = c.amend_invoice.apply(amended)
    console.print(f"[green]Amended {amended.number}[/] → {path}")


@app.command("open")
def open_(ctx: typer.Context, number: str) -> None:
    """Open the invoice PDF in the default viewer (macOS `open`)."""
    c = container(ctx)
    path = c.documents.invoice_pdf_path(_number(number))
    if path is None:
        fail(f"No PDF for {number}")
    subprocess.run(["open", str(path)], check=False)
    console.print(str(path))


@external_app.command("add")
def external_add(
    ctx: typer.Context,
    number: str,
    note: Annotated[str | None, typer.Option(help="E.g. where it was issued.")] = None,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Show the recap only.")] = False,
    yes: Annotated[bool, typer.Option("--yes", "-y")] = False,
) -> None:
    """Register a number used outside the app, e.g. the last one before switching to this app."""
    c = container(ctx, write=True)
    use_case = RegisterExternalNumber(c.invoices)
    with domain_errors():
        draft = use_case.prepare(_number(number), note)
        console.print(issuer_banner(ctx))
        console.print(f"External     {draft.external.number}  {draft.external.note or ''}")
        console.print(
            f"Next number  {draft.next_number_after} (for an invoice issued in that year)"
        )
        if dry_run:
            console.print("[dim]Dry run — nothing written.[/]")
            return
        if not yes:
            if not _interactive():
                fail("Not a terminal: re-run with --yes after confirming.", code=2)
            if not typer.confirm(f"Register {draft.external.number}?", default=False):
                raise typer.Exit(1)
        use_case.register(draft)
    console.print(f"[green]Registered {draft.external.number}[/] as used outside the app")


@external_app.command("list")
def external_list(ctx: typer.Context) -> None:
    """List numbers registered as used outside the app."""
    c = container(ctx)
    with domain_errors():
        external = c.invoices.external_numbers()
    console.print(issuer_banner(ctx))
    for e in external:
        console.print(f"{e.number}  {e.note or ''}")
    if not external:
        console.print("[dim]none[/]")
