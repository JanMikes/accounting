# CLAUDE.md — working on this repository

Local-first accounting app (Czech invoicing today; expenses and bookkeeping later). Built and
maintained autonomously by Claude Code. Read this file fully before changing anything.

## ⛔ Rule zero: this repository is PUBLIC

Private data lives only in the data directory (default `~/Documents/Fakturace`, see
`accounting config`). It must never reach git: not in code, tests, docs, commit messages,
examples or PR text.

- **Never** copy real values from the data dir (names of clients, IČ/DIČ, addresses, e-mails,
  phones, bank accounts/IBANs, amounts, invoice contents) into the repo. When debugging with real
  data, put the findings in chat, not in files.
- Tests and docs use **fictional** data only: `tests/conftest.py` has the canonical fixtures
  (`Testovací Dodavatel`, IČ `00000000`, accounts `19-2000145399/0800` and `1234567899/0800`).
- Client-specific business rules are **data** (client fields such as `recurring`,
  `preferred_bank_account`, `confirm_bank_account`), never code with a client's name in it.
- Commits use the GitHub noreply e-mail (repo-local `git config user.email`). Never change it.
- Git hooks run `tools/leak_guard.py` (pre-commit: staged, pre-push: full history). Never bypass
  them with `--no-verify`. If the guard blocks, remove the value, don't weaken the guard.
- Tests must never touch the real data dir (an autouse fixture redirects it). Never run
  `invoices new/amend/regenerate` against the real data dir to "check something"; use
  `invoices render <n> -o /tmp/x.pdf` or `--dry-run`.

## Commands

```bash
make setup        # uv sync + enable git hooks (run once per clone)
make check        # what must pass before every commit: lint, types, tests, leak scan
make fmt          # auto-format + autofix lint
uv run pytest -m "not pdf"   # fast tests (skip real WeasyPrint rendering)
uv run accounting --help     # the CLI
uv run accounting serve      # web UI on http://127.0.0.1:8765
```

System dependency: WeasyPrint needs pango (`brew install pango` / apt `libpango-1.0-0`).

## Definition of done (every change)

1. `make check` green (ruff format+lint, mypy --strict, pytest, leak guard).
2. New behaviour has tests: domain logic → `tests/unit`, adapters/use cases/CLI/web → `tests/integration`.
3. Business rule added or changed → update `docs/domain.md`.
4. Structural or trade-off decision → new ADR in `docs/decisions/` (copy the template, next number).
5. Stored JSON shape changed → bump `SCHEMA_VERSION`, write a migration, update `docs/data-format.md`.
6. This file updated if commands, layout or conventions changed.
7. Small, focused commits; conventional prefixes (`feat:`, `fix:`, `docs:`, `refactor:`, `test:`, `chore:`).

## Architecture (details: `docs/architecture.md`)

```
src/accounting/
  domain/          pure business model — no I/O, no frameworks
    shared/        money (Decimal), bank (IBAN/mod-11), party, periods
    payments/      SPAYD (QR Platba) string
    invoicing/     Invoice, LineItem, Client, Supplier, numbering, recurring
  application/     use cases + ports (Protocols) — orchestrates domain via ports
    invoicing/     IssueInvoice (prepare → issue), AmendInvoice, AddClient, queries
    reporting/     stats (overview per year / month / client, rolling 12 months)
  infrastructure/  adapters: JSON storage, WeasyPrint PDF, ARES, config, clock, legacy import
  interfaces/      CLI (typer) and web (stdlib http.server + vanilla JS), views.py = JSON shapes
  localization/    Czech formatting (numbers, dates, months) — leaf module
  bootstrap.py     composition root: the only place wiring adapters into use cases
```

Dependency rule (enforced by `tests/unit/test_architecture.py` and ruff TID251):
domain → nothing; application → domain; infrastructure → application/domain; interfaces → all.

## Conventions

- Code, identifiers, docs: English. User-facing invoice/PDF/web UI: Czech. CLI output: English.
- Money is `Decimal` everywhere, stored as strings (`"1234.50"`); never float.
- Domain objects are frozen dataclasses; changes produce new objects (`dataclasses.replace`).
- Use cases that write show a recap first: `prepare()` (no side effects) then `issue()`/`apply()`.
- Interfaces never build repositories; they get a `Container` from `bootstrap.build_container`.
- Errors meant for the user are `DomainError` subclasses with a readable message.
- Glossary Czech ↔ English: `docs/domain.md#glossary`.

## How to extend (e.g. expenses)

Add a sibling module per layer, mirroring invoicing:
`domain/expenses/` (entities, rules) → `application/expenses/` (use cases + new ports in
`application/ports.py`) → `infrastructure/storage/` (new JSON file + serialization, new
`DataLayout` path) → `interfaces/cli/expenses.py` + web API routes → wire in `bootstrap.py`.
Reporting that spans modules goes to `application/reporting/`. Write an ADR first.

## Workflow for issuing invoices (operational, when the user asks)

Use the CLI with `--dry-run` first, show the recap to the user, wait for explicit OK, then repeat
the same command with `--yes`. Clients with `confirm_bank_account` need `--account preferred|default`
— ask the user which. See `integrations/claude-skill/SKILL.md` for the full workflow.
