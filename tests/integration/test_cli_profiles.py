"""CLI with several issuer profiles: --profile on every command, the write guard, issuer banners,
`profiles …`, per-profile `init` and external numbers."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from typer.testing import CliRunner

from accounting.application.invoicing.set_up_supplier import SetUpSupplier, SetUpSupplierCommand
from accounting.application.ports import CompanyRecord
from accounting.domain.errors import ValidationError
from accounting.domain.shared.party import Address
from accounting.infrastructure.config import Settings
from accounting.infrastructure.profiles import Workspace
from accounting.infrastructure.storage.json_repositories import (
    JsonInvoiceRepository,
    JsonSupplierRepository,
)
from accounting.interfaces.cli import context as cli_context
from accounting.interfaces.cli.app import app
from tests.conftest import (
    SUPPLIER_ACCOUNT,
    FakeRenderer,
    make_builder,
    make_settings,
    other_supplier,
    seed_profile,
)

runner = CliRunner()


def run(*args: str) -> tuple[int, str]:
    result = runner.invoke(app, list(args))
    return result.exit_code, result.output


def use(settings: Settings) -> None:
    cli_context.set_test_hooks(lambda _d: settings, make_builder(FakeRenderer()))


@pytest.fixture
def root(tmp_path: Path) -> Iterator[Path]:
    seed_profile(tmp_path, "jana")
    seed_profile(tmp_path, "petr", other_supplier())
    use(make_settings(tmp_path))
    yield tmp_path
    cli_context.set_test_hooks()


def invoices(root: Path, slug: str) -> list[str]:
    return [str(i.number) for i in JsonInvoiceRepository(Workspace(root).get(slug).layout).all()]


def test_ambiguous_profile_refuses_reads_and_writes(root: Path) -> None:
    for args in (("invoices", "list"), ("invoices", "new", "-c", "acme", "-a", "1", "--yes")):
        code, out = run(*args)
        assert code == 1 and "--profile" in out and "jana, petr" in out, out
    assert invoices(root, "jana") == invoices(root, "petr") == []


def test_profile_flag_on_write_commands(root: Path) -> None:
    code, out = run("--profile", "petr", "invoices", "new", "-c", "acme", "-a", "1000", "--yes")
    assert code == 0, out
    assert invoices(root, "petr") == ["20260001"] and invoices(root, "jana") == []
    code, out = run("-p", "jana", "invoices", "new", "-c", "acme", "-a", "1000", "--yes")
    assert code == 0 and invoices(root, "jana") == ["20260001"]  # independent series
    code, out = run(
        "-p", "petr", "invoices", "amend", "20260001", "--reason", "Oprava", "-i", "X=900", "--yes"
    )
    assert code == 0 and "Petr Druhý" in out, out
    code, out = run("-p", "petr", "invoices", "regenerate", "20260001")
    assert code == 0 and "/profiles/petr/" in out
    code, out = run("-p", "petr", "clients", "add", "--name", "Nový", "--street", "A 1",
                    "--postal-code", "100 00", "--city", "Praha", "--no-lookup", "--yes")  # fmt: skip
    assert code == 0, out


def test_env_selects_profile(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ACCOUNTING_PROFILE", "petr")
    code, out = run("invoices", "new", "-c", "acme", "-a", "1000", "--yes")
    assert code == 0, out
    assert invoices(root, "petr") == ["20260001"]


def test_recap_names_the_issuer(root: Path) -> None:
    code, out = run("-p", "petr", "invoices", "new", "-c", "acme", "-a", "1000", "--dry-run")
    assert code == 0
    assert "Issuer" in out and "Petr Druhý" in out and "profile petr · --profile" in out
    code, out = run("-p", "petr", "invoices", "new", "-c", "acme", "-a", "1", "--dry-run", "--json")
    assert json.loads(out)["profile"] == {
        "slug": "petr",
        "issuer": "Petr Druhý",
        "initialised": True,
        "legacy_root": False,
    }


def test_config_default_applies_to_reads_only(root: Path) -> None:
    use(replace(make_settings(root), default_profile="jana"))
    code, out = run("invoices", "list")
    assert code == 0 and "Testovací Dodavatel" in out and "config default_profile" in out
    code, out = run("invoices", "new", "-c", "acme", "-a", "1000", "--yes")
    assert code == 1 and "writes data" in out and "--profile" in out
    assert invoices(root, "jana") == []
    code, out = run("-p", "jana", "invoices", "new", "-c", "acme", "-a", "1000", "--yes")
    assert code == 0 and invoices(root, "jana") == ["20260001"]


def test_config_default_is_fine_for_writes_with_one_profile(tmp_path: Path) -> None:
    seed_profile(tmp_path, "jana")
    use(replace(make_settings(tmp_path), default_profile="jana"))
    try:
        code, out = run("invoices", "new", "-c", "acme", "-a", "1000", "--yes")
        assert code == 0, out
    finally:
        cli_context.set_test_hooks()


def test_stats_and_config_show_the_issuer(root: Path) -> None:
    run("-p", "petr", "invoices", "new", "-c", "acme", "-a", "1000", "--yes")
    code, out = run("-p", "petr", "stats")
    assert code == 0 and "Petr Druhý" in out and "1 000,00 Kč" in out
    code, out = run("-p", "jana", "stats", "--json")
    stats = json.loads(out)
    assert stats["profile"]["issuer"] == "Testovací Dodavatel" and stats["count"] == 0
    code, out = run("-p", "petr", "config")
    assert code == 0 and "Petr Druhý" in out and "jana, petr" in out
    code, out = run("config")
    assert code == 0 and "Several profiles" in out  # config never fails, it explains


def test_profiles_list_show_create(root: Path) -> None:
    code, out = run("profiles", "list", "--json")
    listed = json.loads(out)
    assert [(p["slug"], p["issuer"], p["invoices"]) for p in listed] == [
        ("jana", "Testovací Dodavatel", 0),
        ("petr", "Petr Druhý", 0),
    ]
    code, out = run("profiles", "create", "nova")
    assert code == 0 and (root / "profiles" / "nova" / "data" / "invoices.json").exists()
    code, out = run("profiles", "create", "nova")
    assert code == 1 and "already exists" in out
    code, out = run("profiles", "create", "root")
    assert code == 1 and "reserved" in out
    code, out = run("profiles", "show", "nova")
    assert code == 0 and "no supplier yet" in out
    code, out = run("profiles", "list")
    assert code == 0 and "nova" in out


def test_init_per_profile(root: Path) -> None:
    run("profiles", "create", "nova")
    base = ["-p", "nova", "init", "--ic", "27074358", "--name", "Nová Fiktivní",
            "--street", "Nová 1", "--postal-code", "110 00", "--city", "Praha",
            "--account", SUPPLIER_ACCOUNT, "--no-lookup"]  # fmt: skip
    code, out = run(*base, "--dry-run")
    assert code == 0 and '"name": "Nová Fiktivní"' in out and "Dry run" in out
    assert not Workspace(root).get("nova").initialised
    code, out = run(*base)
    assert code == 2 and "--yes" in out  # never saves without confirmation
    code, out = run(*base, "--yes")
    assert code == 0, out
    assert JsonSupplierRepository(Workspace(root).get("nova").layout).get().name == "Nová Fiktivní"
    code, out = run(*base, "--yes")
    assert code == 1 and "already has a supplier" in out
    code, out = run(*base, "--vat-payer", "--dry-run")
    assert code == 1


def test_init_needs_an_existing_profile(root: Path) -> None:
    code, out = run("-p", "ghost", "init", "--ic", "1", "--account", SUPPLIER_ACCOUNT)
    assert code == 1 and "Unknown profile 'ghost'" in out


def test_external_number_continues_the_series(root: Path) -> None:
    code, out = run("-p", "petr", "invoices", "external", "add", "20260012", "--note", "iDoklad",
                    "--dry-run")  # fmt: skip
    assert code == 0 and "20260013" in out and "Petr Druhý" in out
    code, out = run("-p", "petr", "invoices", "external", "add", "20260012", "--note", "iDoklad",
                    "--yes")  # fmt: skip
    assert code == 0, out
    code, out = run("-p", "petr", "invoices", "external", "add", "20260012", "--yes")
    assert code == 1 and "already used" in out
    code, out = run("-p", "petr", "invoices", "new", "-c", "acme", "-a", "1000", "--yes")
    assert code == 0 and "Issued 20260013" in out
    assert invoices(root, "jana") == []  # the other issuer's series is untouched
    code, out = run("-p", "petr", "invoices", "external", "list")
    assert "20260012  iDoklad" in out


# ── SetUpSupplier with a fake registry ────────────────────────────────


class FakeRegistry:
    def lookup(self, company_id: str) -> CompanyRecord | None:
        return CompanyRecord(
            company_id=company_id,
            name="Registrovaná Osoba",
            address=Address("Rejstříková 5", "120 00", "Praha"),
            vat_id="CZ27074358",
        )


def test_set_up_supplier_prefills_from_registry(tmp_path: Path) -> None:
    profile = Workspace(tmp_path).create("nova")
    use_case = SetUpSupplier(JsonSupplierRepository(profile.layout), FakeRegistry())
    draft = use_case.prepare(SetUpSupplierCommand(account=SUPPLIER_ACCOUNT, company_id="27074358"))
    assert draft.supplier.name == "Registrovaná Osoba"
    assert draft.supplier.address.street == "Rejstříková 5"
    assert draft.supplier.vat_id is None and not draft.supplier.vat_payer
    assert any("DIČ" in n for n in draft.notes)
    use_case.save(draft)
    assert profile.initialised
    fresh = Workspace(tmp_path).create("dalsi")
    with pytest.raises(ValidationError, match="not supported"):
        SetUpSupplier(JsonSupplierRepository(fresh.layout), None).prepare(
            SetUpSupplierCommand(account=SUPPLIER_ACCOUNT, company_id="1", vat_payer=True)
        )
