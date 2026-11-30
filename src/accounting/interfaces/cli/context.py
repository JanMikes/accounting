"""Shared CLI plumbing: profile resolution, container access, error handling, JSON output,
client lookup."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, NoReturn

import typer
from rich.console import Console
from rich.markup import escape

from accounting.bootstrap import Books, Container, build_container
from accounting.domain.errors import DomainError, NotFoundError
from accounting.domain.invoicing.client import Client
from accounting.infrastructure.config import ENV_PROFILE, Settings, load_settings
from accounting.infrastructure.profiles import (
    SOURCE_CONFIG,
    Profile,
    ResolvedProfile,
    Workspace,
)

console = Console(highlight=False)
err_console = Console(stderr=True, highlight=False)

SettingsLoader = Callable[[str | None], Settings]
ContainerBuilder = Callable[[Settings, Profile], Container]


@dataclass
class _Hooks:
    load_settings: SettingsLoader | None = None
    build_container: ContainerBuilder | None = None


_hooks = _Hooks()


def set_test_hooks(
    settings_loader: SettingsLoader | None = None,
    container_builder: ContainerBuilder | None = None,
) -> None:
    """Tests inject settings (temp data root) and a container builder (fake renderer, fixed
    clock). Profile resolution itself always runs for real."""
    _hooks.load_settings = settings_loader
    _hooks.build_container = container_builder


@dataclass
class CliState:
    settings: Settings
    workspace: Workspace
    resolved: ResolvedProfile | None = None
    container: Container | None = None


def state(ctx: typer.Context) -> CliState:
    root = ctx.find_root()
    if root.obj is None:
        data_dir = root.params.get("data_dir")
        loader = _hooks.load_settings or (lambda d: load_settings(data_dir_override=d))
        settings = loader(data_dir)
        root.obj = CliState(settings=settings, workspace=Workspace(settings.data_root))
    assert isinstance(root.obj, CliState)
    return root.obj


def resolved_profile(ctx: typer.Context) -> ResolvedProfile:
    st = state(ctx)
    if st.resolved is None:
        flag = ctx.find_root().params.get("profile")
        with domain_errors():
            st.resolved = st.workspace.resolve(flag, os.environ, st.settings.default_profile)
    return st.resolved


def container(ctx: typer.Context, *, write: bool = False) -> Container:
    """The container of the resolved profile. Commands that write pass ``write=True``: with
    several profiles they refuse a profile that only came from ``default_profile`` in the
    config — the issuer must be named for this very invocation (docs/decisions/0008)."""
    st = state(ctx)
    resolved = resolved_profile(ctx)
    if write and resolved.source == SOURCE_CONFIG and len(st.workspace.profiles()) > 1:
        fail(
            "Several profiles exist and this command writes data: name the issuer explicitly "
            f"with --profile <name> (or env {ENV_PROFILE}). The config's default_profile only "
            "applies to read-only commands."
        )
    if st.container is None:
        builder = _hooks.build_container or (lambda s, p: build_container(s, p))
        st.container = builder(st.settings, resolved.profile)
    return st.container


def issuer_name(c: Container) -> str | None:
    try:
        return c.supplier.get().name
    except (DomainError, OSError):
        return None


def issuer_banner(ctx: typer.Context) -> str:
    """One prominent line naming the issuer — part of every recap and overview."""
    c = container(ctx)
    resolved = resolved_profile(ctx)
    name = issuer_name(c)
    shown = f"[bold reverse] {escape(name)} [/]" if name else "[yellow](no supplier yet)[/]"
    return f"[bold]Issuer[/]       {shown}  [dim]profile {resolved.profile.slug} · {resolved.source}[/]"


def workspace(ctx: typer.Context) -> Workspace:
    return state(ctx).workspace


def books(ctx: typer.Context) -> Books:
    """Containers for every profile — the web server serves them side by side."""
    return Books(state(ctx).settings, _hooks.build_container)


def fail(message: str, code: int = 1) -> NoReturn:
    err_console.print(f"[bold red]Error:[/] {message}")
    raise typer.Exit(code)


@contextmanager
def domain_errors() -> Iterator[None]:
    try:
        yield
    except DomainError as exc:
        fail(str(exc))


def print_json(payload: Any) -> None:
    def default(value: object) -> str:
        if isinstance(value, Decimal):
            return str(value)
        return str(value)

    sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2, default=default) + "\n")


def resolve_client(c: Container, query: str) -> Client:
    """Exact id first, then a unique loose match on name/alias/IČ."""
    clients = c.clients.all()
    exact = next((cl for cl in clients if cl.id == query), None)
    if exact:
        return exact
    matches = [cl for cl in clients if cl.matches(query)]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise NotFoundError(f"No client matches {query!r}. See `accounting clients list`.")
    options = ", ".join(f"{m.id} ({m.name})" for m in matches)
    raise NotFoundError(f"{query!r} is ambiguous: {options}")
