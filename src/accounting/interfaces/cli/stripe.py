"""`accounting stripe …` — monthly income settlements from Stripe (docs/decisions/0009)."""

from __future__ import annotations

import sys
from typing import Annotated

import typer
from rich.table import Table

from accounting.application.reporting.platform import build_platform_overview
from accounting.domain.income.platform import PlatformMonth
from accounting.domain.shared.periods import YearMonth
from accounting.interfaces import views
from accounting.interfaces.cli.context import (
    console,
    container,
    domain_errors,
    fail,
    issuer_banner,
    print_json,
)
from accounting.localization.cs import format_money

app = typer.Typer(help="Income through Stripe: monthly settlements.", no_args_is_help=True)


@app.command("link")
def link(
    ctx: typer.Context,
    yes: Annotated[bool, typer.Option("--yes", "-y")] = False,
) -> None:
    """Link this profile to the Stripe account the Stripe CLI is logged into (once)."""
    c = container(ctx, write=True)
    with domain_errors():
        current = c.sync_stripe.current_account()
        linked = c.platform_income.linked_account("stripe")
        console.print(issuer_banner(ctx))
        console.print(f"Stripe CLI account  {current}")
        if linked == current:
            console.print("[green]Already linked.[/]")
            return
        if not yes:
            if not sys.stdin.isatty():
                fail("Not a terminal: re-run with --yes after confirming the account.", code=2)
            if not typer.confirm(f"Link profile {c.profile.slug} to {current}?", default=False):
                raise typer.Exit(1)
        c.sync_stripe.link(current)
    console.print(f"[green]Linked[/] profile {c.profile.slug} → {current}")


def _months_table(months: list[PlatformMonth], title: str) -> Table:
    table = Table(title=title, show_edge=False, header_style="bold", title_justify="left")
    for column, justify in (
        ("Month", "left"),
        ("Charges", "right"),
        ("Gross", "right"),
        ("Refunds", "right"),
        ("Fees", "right"),
        ("Net", "right"),
        ("Payouts", "right"),
        ("Closing bal.", "right"),
        ("Fee inv. VAT", "right"),
    ):
        table.add_column(column, justify=justify)  # type: ignore[arg-type]
    for m in months:
        cur = m.currency
        tax = m.fee_invoice_tax
        table.add_row(
            str(m.period),
            str(m.charge_count),
            format_money(m.gross, cur),
            format_money(m.refunds, cur),
            format_money(m.fees, cur),
            format_money(m.net, cur),
            f"{format_money(m.payouts, cur)} ({m.payout_count}×)",
            format_money(m.ending_balance, cur),
            "–" if tax is None else format_money(tax, cur),
        )
    return table


@app.command("sync")
def sync(
    ctx: typer.Context,
    until: Annotated[
        str | None, typer.Option(help="Last month to fetch (YYYY-MM); default: last closed.")
    ] = None,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Fetch and check only.")] = False,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Store without asking.")] = False,
) -> None:
    """Fetch every missing closed month from Stripe, reconcile it, and store it after OK."""
    c = container(ctx, write=True)
    with domain_errors():
        plan = c.sync_stripe.plan(YearMonth.parse(until) if until else None)
        console.print(issuer_banner(ctx))
        console.print(
            f"Stripe       {plan.account_id} · data until "
            f"{plan.available_until.astimezone().strftime('%Y-%m-%d %H:%M')} · "
            f"{plan.stored} months stored"
        )
        if not plan.months:
            console.print("[green]Up to date[/] — no closed month is missing.")
            return
        console.print(
            f"Fetching {len(plan.months)} months ({plan.months[0]} … {plan.months[-1]}), "
            "4 reports each — this can take a few minutes…"
        )
        result = c.sync_stripe.fetch(plan)
        rows = [f.month for f in result.fetched]
        if rows:
            console.print(_months_table(rows, "Reconciled months"))
        for note in result.notes:
            console.print(f"[dim]note: {note}[/]")
        for problem in result.problems:
            console.print(f"[bold red]✗ {problem}[/]")
        if result.problems:
            fail("Some months did not reconcile — nothing was stored.")
        if dry_run:
            console.print("[dim]Dry run — nothing written.[/]")
            return
        if not yes:
            if not sys.stdin.isatty():
                fail("Not a terminal: re-run with --yes after checking the table.", code=2)
            if not typer.confirm(f"Store {len(rows)} months?", default=False):
                raise typer.Exit(1)
        stored = c.sync_stripe.save(result)
    console.print(
        f"[green]Stored {stored} months[/] (raw reports in {c.profile.root}/archive/stripe/)"
    )


@app.command("months")
def months(
    ctx: typer.Context,
    year: Annotated[int | None, typer.Option("--year", "-y")] = None,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Stored Stripe months and totals per year."""
    c = container(ctx)
    with domain_errors():
        stored = [
            m for m in c.platform_income.months("stripe") if not year or m.period.year == year
        ]
        overview = build_platform_overview(c.platform_income.months("stripe"), "stripe", year)
    if as_json:
        print_json(
            {
                "months": [views.platform_month_json(m) for m in stored],
                "overview": views.platform_overview_json(overview),
            }
        )
        return
    console.print(issuer_banner(ctx))
    if not stored or overview is None:
        console.print("No Stripe months stored. Run `stripe link` and `stripe sync`.")
        return
    console.print(_months_table(stored, "Stripe months"))
    cur = overview.currency
    table = Table(title="Per year", show_edge=False, header_style="bold", title_justify="left")
    for column in ("Year", "Months", "Gross", "Fees", "Net", "Payouts"):
        table.add_column(column, justify="left" if column == "Year" else "right")
    for b in overview.by_year:
        table.add_row(
            b.label,
            str(b.months),
            format_money(b.gross, cur),
            format_money(b.fees, cur),
            format_money(b.net, cur),
            format_money(b.payouts, cur),
        )
    console.print(table)
