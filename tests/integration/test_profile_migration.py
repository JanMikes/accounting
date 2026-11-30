"""`profiles migrate-root`: the old single-book data root moves into profiles/<slug>/ safely."""

from __future__ import annotations

import json
import tarfile
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from typer.testing import CliRunner

from accounting.application.invoicing.issue_invoice import IssueInvoiceCommand, ItemInput
from accounting.bootstrap import build_container
from accounting.domain.errors import ValidationError
from accounting.infrastructure.clock import FixedClock
from accounting.infrastructure.profile_migration import (
    MigrationVerificationError,
    execute,
    plan_root_migration,
    sha256,
)
from accounting.infrastructure.profiles import LEGACY_SLUG, Workspace
from accounting.interfaces.cli import context as cli_context
from accounting.interfaces.cli.app import app
from tests.conftest import (
    FIXED_NOW,
    FakeRenderer,
    make_builder,
    make_settings,
    seed_legacy_root,
    seed_profile,
)

runner = CliRunner()


@pytest.fixture
def legacy(tmp_path: Path) -> Path:
    """An old-layout root with two issued invoices, PDFs, backups, an archive and a template."""
    root = tmp_path / "Fakturace"
    settings = seed_legacy_root(root)
    profile = Workspace(root).get(LEGACY_SLUG)
    c = build_container(settings, profile, clock=FixedClock(FIXED_NOW), renderer=FakeRenderer())
    command = IssueInvoiceCommand(
        client_id="acme", items=(ItemInput("Vývoj", Decimal(1000)),), issue_date=date(2026, 11, 2)
    )
    for _ in range(2):
        c.issue_invoice.issue(c.issue_invoice.prepare(command))
    (root / "archive" / "prototype-x").mkdir(parents=True)
    (root / "archive" / "prototype-x" / "old.json").write_text("{}")
    (root / "templates").mkdir()
    (root / "templates" / "invoice.html").write_text("<html></html>")
    (root / "notes.txt").write_text("not part of the book")
    return root


def snapshot(base: Path, exclude: tuple[str, ...] = ()) -> dict[str, str]:
    return {
        str(p.relative_to(base)): sha256(p)
        for p in sorted(base.rglob("*"))
        if p.is_file() and p.name != ".lock" and p.relative_to(base).parts[0] not in exclude
    }


def test_plan_is_read_only_and_complete(legacy: Path) -> None:
    before = snapshot(legacy)
    plan = plan_root_migration(Workspace(legacy), "jana", "T1")
    assert snapshot(legacy) == before
    assert plan.target == legacy / "profiles" / "jana"
    assert {str(f) for f in plan.files} == set(before) - {"notes.txt"}
    assert plan.left_in_place == ("notes.txt",)
    assert plan.count_by_entry()["vystavene-faktury"] == 2
    assert not plan.target.exists() and not plan.backup.exists()


def test_execute_moves_verifies_and_keeps_totals(legacy: Path) -> None:
    before = snapshot(legacy, exclude=("notes.txt",))
    report = execute(plan_root_migration(Workspace(legacy), "jana", "T1"))

    target = legacy / "profiles" / "jana"
    assert snapshot(target) == before  # byte-identical copies
    assert not (legacy / "data").exists() and not (legacy / "vystavene-faktury").exists()
    assert (legacy / "notes.txt").exists()
    with tarfile.open(report.backup) as tar:
        assert sorted(tar.getnames()) == sorted(before)

    ws = Workspace(legacy)
    assert [p.slug for p in ws.profiles()] == ["jana"]
    resolved = ws.resolve(None, {}, None)
    assert resolved.profile.slug == "jana" and not resolved.profile.legacy
    c = build_container(make_settings(legacy), resolved.profile, renderer=FakeRenderer())
    assert [str(i.number) for i in c.invoices.all()] == ["20260001", "20260002"]
    assert sum(i.total for i in c.invoices.all()) == Decimal(2000)
    assert c.documents.invoice_pdf_path(c.invoices.all()[0].number) is not None


def test_refuses_existing_target_and_missing_root(legacy: Path, tmp_path: Path) -> None:
    seed_profile(legacy, "jana")
    with pytest.raises(ValidationError, match="refusing to overwrite"):
        plan_root_migration(Workspace(legacy), "jana", "T1")
    with pytest.raises(ValidationError, match="No pre-profiles book"):
        plan_root_migration(Workspace(tmp_path / "empty"), "jana", "T1")
    with pytest.raises(ValidationError, match="reserved"):
        plan_root_migration(Workspace(legacy), "root", "T1")


def test_refuses_leftover_staging(legacy: Path) -> None:
    (legacy / "profiles" / ".jana.migrating").mkdir(parents=True)
    with pytest.raises(ValidationError, match="Leftover staging"):
        plan_root_migration(Workspace(legacy), "jana", "T1")


def test_verification_failure_deletes_nothing(legacy: Path) -> None:
    before = snapshot(legacy)

    def corrupting_copy(src: Path, dst: Path) -> None:
        dst.write_bytes(src.read_bytes() + (b"x" if src.name == "invoices.json" else b""))

    with pytest.raises(MigrationVerificationError, match=r"invoices\.json"):
        execute(plan_root_migration(Workspace(legacy), "jana", "T1"), copy=corrupting_copy)
    assert snapshot(legacy, exclude=("backups",)) == before  # originals untouched
    assert not (legacy / "profiles" / "jana").exists()
    assert not (legacy / "profiles" / ".jana.migrating").exists()
    assert [p.slug for p in Workspace(legacy).profiles()] == [LEGACY_SLUG]


def test_refuses_when_data_changed_since_plan(legacy: Path) -> None:
    plan = plan_root_migration(Workspace(legacy), "jana", "T1")
    (legacy / "vystavene-faktury" / "Vydaná faktura - 20260003.pdf").write_bytes(b"%PDF")
    with pytest.raises(ValidationError, match="changed since the dry run"):
        execute(plan)


# ── CLI ───────────────────────────────────────────────────────────────


@pytest.fixture
def cli(legacy: Path) -> Iterator[Path]:
    cli_context.set_test_hooks(lambda _d: make_settings(legacy), make_builder(FakeRenderer()))
    yield legacy
    cli_context.set_test_hooks()


def test_legacy_root_keeps_working_as_profile_root(cli: Path) -> None:
    result = runner.invoke(app, ["invoices", "list", "--json"])
    assert result.exit_code == 0, result.output
    assert len(json.loads(result.output)["invoices"]) == 2
    result = runner.invoke(app, ["profiles", "list"])
    assert "root" in result.output and "migrate-root" in result.output


def test_cli_dry_run_then_yes(cli: Path) -> None:
    before = snapshot(cli)
    result = runner.invoke(app, ["profiles", "migrate-root", "jana"])
    assert result.exit_code == 0, result.output
    assert "Dry run" in result.output and "Testovací Dodavatel" in result.output
    assert "notes.txt" in result.output
    assert snapshot(cli) == before
    result = runner.invoke(app, ["profiles", "migrate-root", "jana", "--yes"])
    assert result.exit_code == 0, result.output
    assert "Migrated" in result.output
    result = runner.invoke(app, ["-p", "jana", "invoices", "list", "--json"])
    assert len(json.loads(result.output)["invoices"]) == 2
    result = runner.invoke(app, ["profiles", "migrate-root", "jana", "--yes"])
    assert result.exit_code == 1  # nothing left to migrate, target exists
