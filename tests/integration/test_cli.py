from __future__ import annotations

import json
from decimal import Decimal

from typer.testing import CliRunner

from accounting.bootstrap import Container
from accounting.interfaces.cli.app import app
from accounting.interfaces.cli.invoices import parse_item

runner = CliRunner()


def run(*args: str, input: str | None = None) -> tuple[int, str]:
    result = runner.invoke(app, list(args), input=input)
    return result.exit_code, result.output


def test_parse_item_variants() -> None:
    assert parse_item("Vývoj=1500").unit_price == 1500
    item = parse_item("Konzultace=2x750,50")
    assert (item.quantity, item.unit_price, item.description) == (
        Decimal(2),
        Decimal("750.50"),
        "Konzultace",
    )


def test_dry_run_shows_recap_and_writes_nothing(cli_container: Container) -> None:
    code, out = run("invoices", "new", "--client", "acme", "--amount", "1000", "--dry-run")
    assert code == 0, out
    assert "20260001" in out and "1 000,00 Kč" in out and "Dry run" in out
    assert cli_container.invoices.all() == []


def test_new_with_yes_issues(cli_container: Container) -> None:
    code, out = run("invoices", "new", "-c", "ACME", "-a", "1000", "-d", "Vývoj", "--yes")
    assert code == 0, out
    assert "Issued 20260001" in out
    (inv,) = cli_container.invoices.all()
    assert inv.items[0].description == "Vývoj"


def test_new_uses_supplier_default_description(cli_container: Container) -> None:
    run("invoices", "new", "-c", "acme", "-a", "1000", "--yes")
    assert cli_container.invoices.all()[0].items[0].description == "Programování a vývojářské práce"


def test_non_interactive_without_yes_refuses(cli_container: Container) -> None:
    code, out = run("invoices", "new", "-c", "acme", "-a", "1000")
    assert code == 2
    assert "--yes" in out
    assert cli_container.invoices.all() == []


def test_account_confirmation_is_enforced_non_interactively(cli_container: Container) -> None:
    code, out = run("invoices", "new", "-c", "prefers", "-a", "1000", "--yes")
    assert code == 2 and "--account preferred" in out
    code, out = run(
        "invoices", "new", "-c", "prefers", "-a", "1000", "--account", "preferred", "--yes"
    )
    assert code == 0, out
    assert cli_container.invoices.all()[0].bank_account.number == "1234567899/0800"


def test_recurring_and_json_output(cli_container: Container) -> None:
    code, out = run("invoices", "new", "-c", "retainer", "--recurring", "--dry-run", "--json")
    assert code == 0, out
    draft = json.loads(out)["draft"]
    assert draft["items"][0]["description"] == "Měsíční podpora (Listopad 2026)"
    assert draft["service_period"] == "2026-11"


def test_list_show_stats(cli_container: Container) -> None:
    run("invoices", "new", "-c", "acme", "-a", "1000", "--yes")
    run("invoices", "new", "-c", "retainer", "--recurring", "--yes")
    code, out = run("invoices", "list", "--json")
    assert code == 0
    numbers = [i["number"] for i in json.loads(out)["invoices"]]
    assert numbers == ["20260002", "20260001"]
    code, out = run("invoices", "list", "--client", "retainer", "--json")
    assert [i["number"] for i in json.loads(out)["invoices"]] == ["20260002"]
    code, out = run("invoices", "show", "20260002", "--json")
    assert json.loads(out)["total"] == "1500.00"
    code, out = run("stats", "--json")
    stats = json.loads(out)
    assert stats["total"] == "2500.00" and stats["rolling_12m"]["count"] == 2
    code, out = run("stats", "--year", "2026")
    assert code == 0 and "2 500,00 Kč" in out


def test_amend_via_cli(cli_container: Container) -> None:
    run("invoices", "new", "-c", "acme", "-a", "1000", "--yes")
    code, out = run(
        "invoices", "amend", "20260001", "--reason", "Překlep v částce", "-i", "Vývoj=900", "--yes"
    )
    assert code == 0, out
    inv = cli_container.invoices.all()[0]
    assert inv.total == 900 and inv.amendments[0].reason == "Překlep v částce"


def test_unknown_and_ambiguous_clients(cli_container: Container) -> None:
    code, out = run("invoices", "new", "-c", "nobody", "-a", "1", "--dry-run")
    assert code == 1 and "No client matches" in out
    code, out = run("invoices", "new", "-c", "s.r.o", "-a", "1", "--dry-run")
    assert code == 0  # unique loose match: only Acme s.r.o.


def test_clients_list(cli_container: Container) -> None:
    code, out = run("clients", "list", "--json")
    assert code == 0
    ids = [c["id"] for c in json.loads(out)]
    assert ids == ["acme", "retainer", "prefers"]


def test_clients_add_without_lookup(cli_container: Container) -> None:
    code, out = run(
        "clients",
        "add",
        "--name",
        "Nový Klient s.r.o.",
        "--street",
        "Nová 5",
        "--postal-code",
        "500 00",
        "--city",
        "Hradec Králové",
        "--no-lookup",
        "--yes",
    )
    assert code == 0, out
    assert cli_container.clients.get("novy-klient") is not None
