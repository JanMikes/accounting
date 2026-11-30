"""Issuer profiles: discovery, resolution precedence, isolation (docs/decisions/0008)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from accounting.application.invoicing.issue_invoice import IssueInvoiceCommand, ItemInput
from accounting.bootstrap import Books, build_container
from accounting.domain.errors import ValidationError
from accounting.infrastructure.clock import FixedClock
from accounting.infrastructure.profiles import (
    LEGACY_SLUG,
    SOURCE_CONFIG,
    SOURCE_ENV,
    SOURCE_FLAG,
    SOURCE_ONLY,
    ProfileError,
    UnknownProfile,
    Workspace,
    validate_slug,
)
from tests.conftest import (
    FIXED_NOW,
    FakeRenderer,
    make_settings,
    other_supplier,
    seed_legacy_root,
    seed_profile,
)

ENV = "ACCOUNTING_PROFILE"


def two_profiles(root: Path) -> Workspace:
    seed_profile(root, "jana")
    seed_profile(root, "petr", other_supplier())
    return Workspace(root)


# ── discovery ─────────────────────────────────────────────────────────


def test_profiles_are_discovered_sorted_and_junk_ignored(tmp_path: Path) -> None:
    ws = two_profiles(tmp_path)
    (ws.profiles_dir / ".petr.migrating").mkdir()
    (ws.profiles_dir / "Not Valid").mkdir()
    (ws.profiles_dir / "stray.txt").write_text("x")
    assert [p.slug for p in ws.profiles()] == ["jana", "petr"]
    assert all(not p.legacy for p in ws.profiles())


def test_legacy_root_is_the_reserved_profile_next_to_new_ones(tmp_path: Path) -> None:
    seed_legacy_root(tmp_path)
    seed_profile(tmp_path, "petr", other_supplier())
    profiles = Workspace(tmp_path).profiles()
    assert [(p.slug, p.legacy) for p in profiles] == [(LEGACY_SLUG, True), ("petr", False)]
    assert profiles[0].root == tmp_path


def test_create_validates_and_refuses_existing(tmp_path: Path) -> None:
    ws = Workspace(tmp_path)
    created = ws.create("jana")
    assert created.layout.invoices_file.exists() and not created.initialised
    with pytest.raises(ValidationError, match="already exists"):
        ws.create("jana")
    for bad in ("root", "../x", "Jana", "-x", "a" * 40, "", "a/b", "x."):
        with pytest.raises(ValidationError):
            validate_slug(bad)


# ── resolution precedence ─────────────────────────────────────────────


def test_flag_beats_env_beats_config(tmp_path: Path) -> None:
    ws = two_profiles(tmp_path)
    r = ws.resolve("jana", {ENV: "petr"}, "petr")
    assert (r.profile.slug, r.source, r.explicit) == ("jana", SOURCE_FLAG, True)
    r = ws.resolve(None, {ENV: "petr"}, "jana")
    assert (r.profile.slug, r.source, r.explicit) == ("petr", SOURCE_ENV, True)
    r = ws.resolve(None, {}, "petr")
    assert (r.profile.slug, r.source, r.explicit) == ("petr", SOURCE_CONFIG, False)


def test_single_profile_is_used_implicitly(tmp_path: Path) -> None:
    seed_profile(tmp_path, "jana")
    r = Workspace(tmp_path).resolve(None, {}, None)
    assert (r.profile.slug, r.source) == ("jana", SOURCE_ONLY)


def test_ambiguous_profile_error_lists_profiles(tmp_path: Path) -> None:
    ws = two_profiles(tmp_path)
    with pytest.raises(ProfileError, match="--profile") as exc:
        ws.resolve(None, {}, None)
    assert "jana, petr" in str(exc.value)


def test_unknown_profile_and_no_profiles(tmp_path: Path) -> None:
    ws = two_profiles(tmp_path / "a")
    with pytest.raises(UnknownProfile, match="Existing profiles: jana, petr"):
        ws.resolve("nobody", {}, None)
    with pytest.raises(UnknownProfile):
        ws.resolve(None, {}, "nobody")  # a stale config default is an error, not a fallback
    with pytest.raises(ProfileError, match="profiles create"):
        Workspace(tmp_path / "empty").resolve(None, {}, None)


def test_slug_is_looked_up_never_joined(tmp_path: Path) -> None:
    ws = two_profiles(tmp_path / "root")
    (tmp_path / "root" / "outside").mkdir()
    assert ws.find("../outside") is None
    assert ws.find("..") is None


# ── isolation ─────────────────────────────────────────────────────────


def test_invoices_and_numbering_are_independent(tmp_path: Path) -> None:
    ws = two_profiles(tmp_path)
    settings = make_settings(tmp_path)
    clock = FixedClock(FIXED_NOW)
    jana = build_container(settings, ws.get("jana"), clock=clock, renderer=FakeRenderer())
    petr = build_container(settings, ws.get("petr"), clock=clock, renderer=FakeRenderer())
    command = IssueInvoiceCommand(
        client_id="acme", items=(ItemInput("Vývoj", Decimal(1000)),), issue_date=date(2026, 11, 20)
    )
    for _ in range(2):
        jana.issue_invoice.issue(jana.issue_invoice.prepare(command))
    first_petr = petr.issue_invoice.issue(petr.issue_invoice.prepare(command))

    assert [str(i.number) for i in jana.invoices.all()] == ["20260001", "20260002"]
    assert [str(i.number) for i in petr.invoices.all()] == ["20260001"]
    assert first_petr.invoice.supplier.name == "Petr Druhý"
    assert first_petr.pdf_path.is_relative_to(ws.get("petr").root)
    assert petr.invoices.get(jana.invoices.all()[1].number) is None
    assert petr.documents.invoice_pdf_path(jana.invoices.all()[1].number) is None


def test_books_builds_one_container_per_profile(tmp_path: Path) -> None:
    two_profiles(tmp_path)
    books = Books(make_settings(tmp_path))
    jana, petr = books.container("jana"), books.container("petr")
    assert jana is not None and petr is not None and jana is not petr
    assert books.container("jana") is jana
    assert books.container("nobody") is None
    seed_profile(tmp_path, "nova")  # created while a server runs → visible without restart
    assert books.container("nova") is not None
