"""CLI entry point: `accounting …` (see `accounting --help`)."""

from __future__ import annotations

import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Annotated

import typer
from rich.table import Table

from accounting.application.reporting.stats import build_overview
from accounting.domain.errors import ValidationError
from accounting.domain.invoicing.supplier import Supplier
from accounting.domain.shared.bank import BankAccount
from accounting.domain.shared.party import Address
from accounting.infrastructure.legacy.prototype_import import migrate
from accounting.infrastructure.storage import serialization as ser
from accounting.infrastructure.storage.files import write_json
from accounting.interfaces import views
from accounting.interfaces.cli import clients, invoices
from accounting.interfaces.cli.context import (
    console,
    container,
    domain_errors,
    print_json,
    resolve_client,
)
from accounting.localization.cs import format_money

app = typer.Typer(
    help="Local-first accounting: issue Czech invoices (PDF + QR Platba) and see overviews.",
    no_args_is_help=True,
    pretty_exceptions_enable=False,
)
app.add_typer(invoices.app, name="invoices")
app.add_typer(clients.app, name="clients")


@app.callback()
def root(
    data_dir: Annotated[
        str | None,
        typer.Option(
            "--data-dir",
            envvar=None,
            help="Override the data directory (else ACCOUNTING_DATA_DIR, config.toml, ~/Documents/Fakturace).",
        ),
    ] = None,
) -> None:
    """Wiring happens lazily in `context.container()`."""


@app.command("config")
def config(ctx: typer.Context) -> None:
    """Show where data is read from (and why)."""
    s = container(ctx).settings
    console.print(f"data dir     {s.data_dir}  [dim]({s.data_dir_source})[/]")
    console.print(f"config file  {s.config_file or '-'}")
    console.print(f"web          {s.web_url}  [dim](bound to {s.web_host})[/]")


@app.command("stats")
def stats(
    ctx: typer.Context,
    year: Annotated[int | None, typer.Option("--year", "-y")] = None,
    client: Annotated[str | None, typer.Option("--client", "-c")] = None,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Totals per year / month / client and the rolling 12 months."""
    c = container(ctx)
    with domain_errors():
        client_id = resolve_client(c, client).id if client else None
        overview = build_overview(
            c.invoices.all(),
            today=c.clock.today(),
            currency=c.settings.currency,
            client_id=client_id,
            year=year,
        )
    if as_json:
        print_json(views.overview_json(overview))
        return
    cur = overview.currency
    scope = f"year {year}" if year else "all time"
    console.print(
        f"[bold]Total ({scope})[/]  {format_money(overview.total, cur)}  ({overview.count} invoices)"
    )
    console.print(
        f"[bold]Rolling 12 months[/]  {format_money(overview.rolling_12m_total, cur)}  "
        f"({overview.rolling_12m_count} invoices, after {overview.rolling_12m_from.isoformat()})"
    )
    for title, buckets in (("Per year", overview.by_year), ("Per client", overview.by_client)):
        table = Table(title=title, show_edge=False, header_style="bold", title_justify="left")
        table.add_column(title.split()[-1].capitalize())
        table.add_column("Invoices", justify="right")
        table.add_column("Total", justify="right")
        for b in buckets:
            table.add_row(b.label, str(b.count), format_money(b.total, cur))
        console.print(table)
    months = [b for b in overview.by_month if b.count] if not year else list(overview.by_month)
    table = Table(title="Per month", show_edge=False, header_style="bold", title_justify="left")
    table.add_column("Month")
    table.add_column("Invoices", justify="right")
    table.add_column("Total", justify="right")
    for b in months:
        table.add_row(b.label, str(b.count), format_money(b.total, cur) if b.count else "–")
    console.print(table)
    if overview.excluded_other_currency:
        console.print(
            f"[dim]{overview.excluded_other_currency} invoices in other currencies not counted[/]"
        )


@app.command("serve")
def serve(
    ctx: typer.Context,
    port: Annotated[int | None, typer.Option(help="Default from config (8765).")] = None,
    open_browser: Annotated[bool, typer.Option("--open/--no-open")] = True,
) -> None:
    """Start the local web UI (bound to 127.0.0.1 only)."""
    from accounting.interfaces.web.server import create_server

    c = container(ctx)
    s = c.settings
    extra = frozenset({s.web_hostname}) if s.web_hostname else frozenset()
    server = create_server(c, host=s.web_host, port=port or s.web_port, extra_hostnames=extra)
    url = f"http://{s.web_hostname or s.web_host}:{server.server_address[1]}/"
    console.print(f"Serving {url}  (data: {c.settings.data_dir}) — Ctrl+C to stop")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        console.print("\nStopped.")
    finally:
        server.server_close()


@app.command("migrate-legacy")
def migrate_legacy(
    ctx: typer.Context,
    source: Annotated[
        Path, typer.Argument(help="Prototype folder containing data/ and vystavene-faktury/.")
    ],
) -> None:
    """Import the original prototype's data (copy only; the source is never modified)."""
    c = container(ctx)
    with domain_errors():
        report = migrate(source.expanduser(), c.settings.layout, datetime.now().strftime("%Y%m%d"))
    console.print(f"[green]Migrated[/] into {c.settings.data_dir}")
    console.print(f"  supplier          {report.supplier_name}")
    console.print(f"  clients           {report.clients}")
    console.print(f"  invoices          {report.invoices}")
    console.print(f"  external numbers  {report.external}")
    console.print(
        f"  PDFs copied       {report.pdfs_copied} (identical, skipped: {report.pdfs_skipped_identical})"
    )
    console.print(f"  legacy JSON kept  {report.archive_dir}")
    for warning in report.warnings:
        console.print(f"  [yellow]! {warning}[/]")


@app.command("init")
def init(
    ctx: typer.Context,
    name: Annotated[str, typer.Option(help="Your name / business name as printed on invoices.")],
    ic: Annotated[str, typer.Option("--ic", help="Your IČ.")],
    street: Annotated[str, typer.Option()],
    postal_code: Annotated[str, typer.Option("--postal-code")],
    city: Annotated[str, typer.Option()],
    account: Annotated[str, typer.Option(help="Czech bank account, e.g. 123-4567890123/0800.")],
    swift: Annotated[str | None, typer.Option()] = None,
    email: Annotated[str | None, typer.Option()] = None,
    phone: Annotated[str | None, typer.Option()] = None,
    dic: Annotated[str | None, typer.Option("--dic", help="Only if you are a VAT payer.")] = None,
) -> None:
    """Create a fresh, empty data directory for a new supplier."""
    c = container(ctx)
    layout = c.settings.layout
    with domain_errors():
        if layout.supplier_file.exists():
            raise ValidationError(f"{layout.supplier_file} already exists")
        supplier = Supplier(
            id="supplier",
            name=name,
            address=Address(street, postal_code, city),
            company_id=ic,
            vat_id=dic,
            vat_payer=dic is not None,
            email=email,
            phone=phone,
            bank_account=BankAccount.from_czech(account, swift=swift),
        )
        write_json(
            layout.supplier_file,
            {"schema_version": ser.SCHEMA_VERSION, "supplier": ser.supplier_to_json(supplier)},
        )
        if not layout.clients_file.exists():
            write_json(layout.clients_file, {"schema_version": ser.SCHEMA_VERSION, "clients": []})
        if not layout.invoices_file.exists():
            write_json(
                layout.invoices_file,
                {"schema_version": ser.SCHEMA_VERSION, "invoices": [], "external_numbers": []},
            )
        layout.issued_invoices_dir.mkdir(parents=True, exist_ok=True)
    console.print(f"[green]Initialised[/] {c.settings.data_dir}")


def main() -> None:
    app()


__all__ = ["app", "main"]
