"""`accounting profiles …` — issuer profiles: one independent book per issuer (ADR 0008)."""

from __future__ import annotations

import os
from datetime import datetime
from typing import Annotated

import typer
from rich.markup import escape
from rich.table import Table

from accounting.domain.errors import DomainError
from accounting.infrastructure.profile_migration import execute, plan_root_migration
from accounting.infrastructure.profiles import Profile
from accounting.infrastructure.storage.json_repositories import (
    JsonInvoiceRepository,
    JsonSupplierRepository,
)
from accounting.interfaces import views
from accounting.interfaces.cli.context import console, domain_errors, print_json, state

app = typer.Typer(help="Issuer profiles (one separate book per issuer).", no_args_is_help=True)


def _issuer(profile: Profile) -> str | None:
    try:
        return JsonSupplierRepository(profile.layout).get().name
    except (DomainError, OSError):
        return None


def _invoice_count(profile: Profile) -> int | None:
    try:
        return len(JsonInvoiceRepository(profile.layout).all())
    except (DomainError, OSError):
        return None


def _default_slug(ctx: typer.Context) -> str | None:
    st = state(ctx)
    try:
        return st.workspace.resolve(None, os.environ, st.settings.default_profile).profile.slug
    except DomainError:
        return None


@app.command("list")
def list_(ctx: typer.Context, as_json: Annotated[bool, typer.Option("--json")] = False) -> None:
    """All profiles under the data root."""
    st = state(ctx)
    profiles = st.workspace.profiles()
    default = _default_slug(ctx)
    if as_json:
        print_json(
            [
                {
                    **views.profile_json(p, _issuer(p)),
                    "invoices": _invoice_count(p),
                    "default": p.slug == default,
                }
                for p in profiles
            ]
        )
        return
    if not profiles:
        console.print(f"No profiles in {st.settings.data_root}. Run `accounting profiles create`.")
        return
    table = Table(show_edge=False, header_style="bold")
    for column in ("Profile", "Issuer", "Invoices", ""):
        table.add_column(column)
    for p in profiles:
        marks = []
        if p.slug == default:
            marks.append("default")
        if p.legacy:
            marks.append("old layout — run `profiles migrate-root <name>`")
        count = _invoice_count(p)
        table.add_row(
            p.slug,
            escape(_issuer(p) or "(no supplier yet — run init)"),
            "" if count is None else str(count),
            ", ".join(marks),
        )
    console.print(table)


@app.command("show")
def show(ctx: typer.Context, slug: str) -> None:
    """One profile: issuer, folder, counts."""
    with domain_errors():
        profile = state(ctx).workspace.get(slug)
    issuer = _issuer(profile)
    console.print(
        f"[bold]Profile[/]      {profile.slug}" + ("  (old root layout)" if profile.legacy else "")
    )
    console.print(f"[bold]Issuer[/]       {escape(issuer) if issuer else '(no supplier yet)'}")
    console.print(f"folder       {profile.root}")
    count = _invoice_count(profile)
    console.print(f"invoices     {'-' if count is None else count}")


@app.command("create")
def create(ctx: typer.Context, slug: str) -> None:
    """Create an empty profile; then set up its issuer with `accounting --profile <slug> init`."""
    with domain_errors():
        profile = state(ctx).workspace.create(slug)
    console.print(f"[green]Created profile {profile.slug}[/] → {profile.root}")
    console.print(
        f"Next: accounting --profile {profile.slug} init --ic <IČ> --account <účet> --dry-run"
    )


@app.command("migrate-root")
def migrate_root(
    ctx: typer.Context,
    slug: str,
    yes: Annotated[
        bool, typer.Option("--yes", help="Really migrate (default: dry run, nothing written).")
    ] = False,
) -> None:
    """Move the old single-book data root into profiles/<slug>/ (dry run unless --yes)."""
    st = state(ctx)
    with domain_errors():
        plan = plan_root_migration(st.workspace, slug, datetime.now().strftime("%Y%m%dT%H%M%S"))
        issuer = _issuer(Profile("root", plan.data_root, legacy=True))
        console.rule("Migrate data root → profile")
        console.print(f"[bold]Issuer[/]       {escape(issuer or '?')}")
        console.print(f"from         {plan.data_root}")
        console.print(f"to           {plan.target}")
        for entry, count in plan.count_by_entry().items():
            console.print(f"  {entry + '/':<20} {count} files")
        console.print(f"  total                {len(plan.files)} files, {plan.total_bytes} bytes")
        if plan.left_in_place:
            console.print(f"left as is   {', '.join(plan.left_in_place)}")
        console.print(f"backup       {plan.backup}")
        console.print(
            "steps        lock → backup + verify → copy to staging → SHA-256 verify → "
            "rename → verify → delete originals (supplier.json first)"
        )
        console.rule()
        if not yes:
            console.print(
                "[dim]Dry run — nothing written. Stop `accounting serve` first, then re-run with --yes.[/]"
            )
            return
        report = execute(plan)
    console.print(
        f"[green]Migrated[/] {report.files} files ({report.total_bytes} bytes) → {report.target}"
    )
    console.print(f"Backup: {report.backup}")
    if st.settings.default_profile is None:
        console.print(f'Tip: set default_profile = "{slug}" in your config for read-only commands.')


__all__ = ["app"]
