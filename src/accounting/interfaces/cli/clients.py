"""`accounting clients …` — browse and add clients (odběratelé)."""

from __future__ import annotations

import sys
from typing import Annotated

import typer
from rich.table import Table

from accounting.application.invoicing.add_client import AddClient, AddClientCommand
from accounting.infrastructure.ares import AresRegistry
from accounting.infrastructure.storage.serialization import client_to_json
from accounting.interfaces import views
from accounting.interfaces.cli.context import (
    console,
    container,
    domain_errors,
    fail,
    issuer_banner,
    print_json,
    resolve_client,
)

app = typer.Typer(help="Clients (odběratelé).", no_args_is_help=True)


@app.command("list")
def list_(ctx: typer.Context, as_json: Annotated[bool, typer.Option("--json")] = False) -> None:
    """List all clients."""
    c = container(ctx)
    with domain_errors():
        clients = c.clients.all()
    if as_json:
        print_json([views.client_summary(cl) for cl in clients])
        return
    table = Table(show_edge=False, header_style="bold")
    for column in ("Id", "Název", "Zkratky", "IČ", "Město", "Pravidla"):
        table.add_column(column)
    for cl in clients:
        rules = []
        if cl.preferred_bank_account:
            rules.append(f"účet {cl.preferred_bank_account.number}")
        if cl.confirm_bank_account:
            rules.append("potvrdit účet")
        if cl.recurring:
            rules.append("měsíční položka")
        table.add_row(
            cl.id,
            cl.name,
            ", ".join(cl.aliases),
            cl.company_id or "",
            cl.address.city,
            ", ".join(rules),
        )
    console.print(issuer_banner(ctx))
    console.print(table)


@app.command("show")
def show(ctx: typer.Context, client: str) -> None:
    """Show one client (id, alias, name or IČ) as JSON."""
    c = container(ctx)
    with domain_errors():
        print_json(client_to_json(resolve_client(c, client)))


@app.command("add")
def add(
    ctx: typer.Context,
    ic: Annotated[
        str | None, typer.Option("--ic", help="IČ; missing fields are looked up in ARES.")
    ] = None,
    name: Annotated[str | None, typer.Option()] = None,
    street: Annotated[str | None, typer.Option()] = None,
    postal_code: Annotated[str | None, typer.Option("--postal-code")] = None,
    city: Annotated[str | None, typer.Option()] = None,
    country: Annotated[str, typer.Option()] = "Česká republika",
    dic: Annotated[str | None, typer.Option("--dic")] = None,
    email: Annotated[str | None, typer.Option()] = None,
    client_id: Annotated[
        str | None, typer.Option("--id", help="Slug; default from the name.")
    ] = None,
    alias: Annotated[list[str] | None, typer.Option("--alias")] = None,
    no_lookup: Annotated[bool, typer.Option("--no-lookup", help="Do not query ARES.")] = False,
    yes: Annotated[bool, typer.Option("--yes", "-y")] = False,
) -> None:
    """Add a client. With only --ic, name/address/DIČ come from ARES. Confirm before saving."""
    c = container(ctx, write=True)
    use_case = AddClient(c.clients, None if no_lookup else AresRegistry())
    with domain_errors():
        client = use_case.prepare(
            AddClientCommand(
                id=client_id,
                company_id=ic,
                name=name,
                street=street,
                postal_code=postal_code,
                city=city,
                country=country,
                vat_id=dic,
                email=email,
                aliases=tuple(alias or ()),
                lookup=not no_lookup,
            )
        )
        console.print(issuer_banner(ctx))
        print_json(client_to_json(client))
        if not yes:
            if not sys.stdin.isatty():
                fail("Not a terminal: re-run with --yes after confirming.", code=2)
            if not typer.confirm(f"Save this client to profile {c.profile.slug}?", default=False):
                raise typer.Exit(1)
        use_case.add(client)
    console.print(f"[green]Added client {client.id}[/]")
