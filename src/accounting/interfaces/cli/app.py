"""CLI entry point: `accounting …` (see `accounting --help`)."""

from __future__ import annotations

import os
import sys
import webbrowser
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated

import typer
from rich.markup import escape
from rich.table import Table

from accounting.application.invoicing.set_up_supplier import (
    SetUpSupplier,
    SetUpSupplierCommand,
)
from accounting.application.reporting.platform import PlatformOverview, build_platform_overview
from accounting.application.reporting.stats import build_overview
from accounting.application.reporting.turnover import Turnover, build_turnover
from accounting.domain.errors import DomainError
from accounting.infrastructure.ares import AresRegistry
from accounting.infrastructure.legacy.prototype_import import migrate
from accounting.infrastructure.storage import serialization as ser
from accounting.infrastructure.storage.files import write_json
from accounting.interfaces import views
from accounting.interfaces.cli import clients, invoices, profiles, stripe
from accounting.interfaces.cli.context import (
    books,
    console,
    container,
    domain_errors,
    fail,
    issuer_banner,
    issuer_name,
    print_json,
    resolve_client,
    state,
)
from accounting.localization.cs import format_money

app = typer.Typer(
    help="Local-first accounting: issue Czech invoices (PDF + QR Platba) and see overviews.",
    no_args_is_help=True,
    pretty_exceptions_enable=False,
)
app.add_typer(invoices.app, name="invoices")
app.add_typer(clients.app, name="clients")
app.add_typer(profiles.app, name="profiles")
app.add_typer(stripe.app, name="stripe")


@app.callback()
def root(
    data_dir: Annotated[
        str | None,
        typer.Option(
            "--data-dir",
            envvar=None,
            help="Override the data root (else ACCOUNTING_DATA_DIR, config.toml, ~/Documents/Fakturace).",
        ),
    ] = None,
    profile: Annotated[
        str | None,
        typer.Option(
            "--profile",
            "-p",
            envvar=None,
            help="Issuer profile to work on (else ACCOUNTING_PROFILE, default_profile in config, "
            "or the only profile). See `accounting profiles list`.",
        ),
    ] = None,
) -> None:
    """Wiring happens lazily in `context.container()`."""


@app.command("config")
def config(ctx: typer.Context) -> None:
    """Show where data is read from, which profile is active (and why)."""
    st = state(ctx)
    s = st.settings
    console.print(f"data root    {s.data_root}  [dim]({s.data_root_source})[/]")
    console.print(f"config file  {s.config_file or '-'}")
    console.print(f"profiles     {', '.join(p.slug for p in st.workspace.profiles()) or '-'}")
    try:
        resolved = st.workspace.resolve(
            ctx.find_root().params.get("profile"), os.environ, s.default_profile
        )
    except DomainError as exc:
        console.print(f"profile      [yellow]{escape(str(exc))}[/]")
    else:
        console.print(issuer_banner(ctx))
        console.print(f"profile dir  {resolved.profile.root}")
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
    platform_months = c.platform_income.months()
    platform = build_platform_overview(platform_months, "stripe", year)
    turnover = build_turnover(
        c.invoices.all(), platform_months, c.clock.today(), c.settings.currency
    )
    if as_json:
        print_json(
            {
                "profile": views.profile_json(c.profile, issuer_name(c)),
                **views.overview_json(overview),
                "platform": views.platform_overview_json(platform),
                "turnover": views.turnover_json(turnover),
            }
        )
        return
    console.print(issuer_banner(ctx))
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
    if platform is not None and not client:
        _print_platform(platform)
    if not client:
        _print_turnover(turnover)


def _print_platform(platform: PlatformOverview) -> None:
    cur = platform.currency
    table = Table(
        title=f"Stripe (not included above; data through {platform.last_period})",
        show_edge=False,
        header_style="bold",
        title_justify="left",
    )
    for column in ("Year", "Months", "Gross", "Fees", "Net", "Payouts"):
        table.add_column(column, justify="left" if column == "Year" else "right")
    for b in platform.by_year:
        table.add_row(
            b.label,
            str(b.months),
            format_money(b.gross, cur),
            format_money(b.fees, cur),
            format_money(b.net, cur),
            format_money(b.payouts, cur),
        )
    console.print(table)


def _print_turnover(t: Turnover) -> None:
    cur = t.currency
    pct = (t.rolling_12 / t.registration_threshold * 100).quantize(Decimal(1))
    ytd_pct = (t.year_to_date / t.registration_threshold * 100).quantize(Decimal(1))
    console.print("[bold]Turnover for the VAT check[/] (invoices + Stripe gross)")
    console.print(
        f"  calendar year {t.year}     {format_money(t.year_to_date, cur)}  "
        f"({ytd_pct} % of {format_money(t.registration_threshold, cur)})"
    )
    console.print(
        f"  rolling 12 months      {format_money(t.rolling_12, cur)}  ({pct} %, "
        f"{t.rolling_12_from} … now)"
    )
    if t.rolling_12_peak is not None:
        console.print(
            f"  peak 12 months         {format_money(t.rolling_12_peak.rolling_12, cur)}  "
            f"(ending {t.rolling_12_peak.period})"
        )
    if t.platform_until is not None:
        console.print(
            f"  [dim]Stripe data through {t.platform_until}; later months not synced yet[/]"
        )
    console.print(
        f"  [dim]Thresholds since 2025: {format_money(t.registration_threshold, cur)} per calendar "
        f"year, {format_money(t.immediate_threshold, cur)} immediately. Turnover is not always "
        "equal to gross — ask the tax adviser.[/]"
    )


@app.command("serve")
def serve(
    ctx: typer.Context,
    port: Annotated[int | None, typer.Option(help="Default from config (8765).")] = None,
    open_browser: Annotated[bool, typer.Option("--open/--no-open")] = True,
) -> None:
    """Start the local web UI for all profiles (bound to 127.0.0.1 only).

    With --profile (or a resolvable default) the browser opens that profile's page."""
    from accounting.interfaces.web.server import create_server

    st = state(ctx)
    s = st.settings
    try:
        start = st.workspace.resolve(
            ctx.find_root().params.get("profile"), os.environ, s.default_profile
        ).profile.slug
    except DomainError:
        start = None  # ambiguous or none: the start page lets you pick
    extra = frozenset({s.web_hostname}) if s.web_hostname else frozenset()
    server = create_server(
        books(ctx), host=s.web_host, port=port or s.web_port, extra_hostnames=extra
    )
    url = f"http://{s.web_hostname or s.web_host}:{server.server_address[1]}/"
    if start:
        url += f"p/{start}/"
    console.print(f"Serving {url}  (data root: {s.data_root}) — Ctrl+C to stop")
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
    c = container(ctx, write=True)
    with domain_errors():
        report = migrate(source.expanduser(), c.layout, datetime.now().strftime("%Y%m%d"))
    console.print(f"[green]Migrated[/] into {c.profile.root}  [dim](profile {c.profile.slug})[/]")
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
    ic: Annotated[str, typer.Option("--ic", help="The issuer's IČ (name/address from ARES).")],
    account: Annotated[str, typer.Option(help="Czech bank account, e.g. 123-4567890123/0800.")],
    name: Annotated[
        str | None, typer.Option(help="Name as printed on invoices (default: from ARES).")
    ] = None,
    street: Annotated[str | None, typer.Option()] = None,
    postal_code: Annotated[str | None, typer.Option("--postal-code")] = None,
    city: Annotated[str | None, typer.Option()] = None,
    country: Annotated[str, typer.Option()] = "Česká republika",
    swift: Annotated[str | None, typer.Option()] = None,
    bank_name: Annotated[str | None, typer.Option("--bank-name")] = None,
    email: Annotated[str | None, typer.Option()] = None,
    phone: Annotated[str | None, typer.Option()] = None,
    web: Annotated[str | None, typer.Option()] = None,
    dic: Annotated[str | None, typer.Option("--dic", help="DIČ to print on invoices.")] = None,
    vat_payer: Annotated[
        bool, typer.Option("--vat-payer", help="Plátce DPH — not supported yet (refused).")
    ] = False,
    no_lookup: Annotated[bool, typer.Option("--no-lookup", help="Do not query ARES.")] = False,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Show the record only.")] = False,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Save without asking.")] = False,
) -> None:
    """Set up the issuer (supplier) of a profile: shows the record, saves only after OK."""
    c = container(ctx, write=True)
    use_case = SetUpSupplier(c.supplier, None if no_lookup else AresRegistry())
    with domain_errors():
        draft = use_case.prepare(
            SetUpSupplierCommand(
                account=account,
                company_id=ic,
                name=name,
                street=street,
                postal_code=postal_code,
                city=city,
                country=country,
                vat_id=dic,
                vat_payer=vat_payer,
                swift=swift,
                bank_name=bank_name,
                email=email,
                phone=phone,
                web=web,
                lookup=not no_lookup,
            )
        )
        console.print(f"[bold]Profile[/]      {c.profile.slug}  [dim]{c.profile.root}[/]")
        print_json(ser.supplier_to_json(draft.supplier))
        for note in draft.notes:
            console.print(f"[yellow]! {escape(note)}[/]")
        if dry_run:
            console.print("[dim]Dry run — nothing written.[/]")
            return
        if not yes:
            if not sys.stdin.isatty():
                fail("Not a terminal: re-run with --yes after confirming the record.", code=2)
            if not typer.confirm(f"Save this supplier to profile {c.profile.slug}?", default=False):
                raise typer.Exit(1)
        use_case.save(draft)
        layout = c.layout
        if not layout.clients_file.exists():
            write_json(layout.clients_file, {"schema_version": ser.SCHEMA_VERSION, "clients": []})
        if not layout.invoices_file.exists():
            write_json(
                layout.invoices_file,
                {"schema_version": ser.SCHEMA_VERSION, "invoices": [], "external_numbers": []},
            )
        layout.issued_invoices_dir.mkdir(parents=True, exist_ok=True)
    console.print(f"[green]Initialised profile {c.profile.slug}[/] ({draft.supplier.name})")


def main() -> None:
    app()


__all__ = ["app", "main"]
