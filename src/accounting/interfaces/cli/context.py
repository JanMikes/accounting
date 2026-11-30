"""Shared CLI plumbing: container access, error handling, JSON output, client lookup."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from decimal import Decimal
from typing import Any, NoReturn

import typer
from rich.console import Console

from accounting.bootstrap import Container, build_container
from accounting.domain.errors import DomainError, NotFoundError
from accounting.domain.invoicing.client import Client
from accounting.infrastructure.config import load_settings

console = Console(highlight=False)
err_console = Console(stderr=True, highlight=False)

_container_factory: Callable[[str | None], Container] | None = None


def set_container_factory(factory: Callable[[str | None], Container] | None) -> None:
    """Tests inject a container (temp data dir, fixed clock) through this hook."""
    global _container_factory
    _container_factory = factory


def container(ctx: typer.Context) -> Container:
    root = ctx.find_root()
    if root.obj is None:
        data_dir = root.params.get("data_dir")
        if _container_factory is not None:
            root.obj = _container_factory(data_dir)
        else:
            root.obj = build_container(load_settings(data_dir_override=data_dir))
    assert isinstance(root.obj, Container)
    return root.obj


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
