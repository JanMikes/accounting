# Architecture

Clean / hexagonal architecture, kept deliberately small. One Python package, four layers, one
composition root.

```
            ┌──────────────── interfaces ────────────────┐
            │  CLI (typer)        web (http.server + JS) │
            └──────────────┬─────────────────────────────┘
                           │ calls use cases, renders views
            ┌──────────────▼─────────────┐
            │        application         │  use cases, queries, reporting
            │   ports.py (Protocols) ◄───┼──────────────┐
            └──────────────┬─────────────┘              │ implements
                           │ uses                       │
            ┌──────────────▼─────────────┐   ┌──────────┴───────────────┐
            │          domain            │   │      infrastructure      │
            │ entities, value objects,   │   │ JSON files, WeasyPrint,  │
            │ business rules (pure)      │   │ QR, ARES, config, clock  │
            └────────────────────────────┘   └──────────────────────────┘
                         bootstrap.py wires infrastructure into application
```

## Layers

| Layer | May import | Contains | Tested by |
|---|---|---|---|
| `domain` | `domain`, `localization` | `Invoice`, `LineItem`, `Client`, `Supplier`, `InvoiceNumber`, `BankAccount`, SPAYD, periods, money, `PlatformMonth` + reconciliation, VAT thresholds | `tests/unit` |
| `application` | + `application` | `IssueInvoice`, `AmendInvoice`, `RegenerateInvoicePdf`, `AddClient`, `SyncPlatformIncome` (+ Stripe CSV parsing), `filter_invoices`, `build_overview`, `build_platform_overview`, `build_turnover`, ports | `tests/unit`, `tests/integration` |
| `infrastructure` | + `application` | `Json*Repository`, `FileDocumentStore`, `WeasyPrintInvoiceRenderer`, `AresRegistry`, `load_settings`, `Workspace`/`Profile` (profiles), root→profile migration, `StripeCliReports`, `JsonPlatformIncomeRepository`, legacy import | `tests/integration` |
| `interfaces` | everything | `cli/` (typer app), `web/` (server, API handlers, static UI), `views.py` (JSON shapes) | `tests/integration` |

The rule is enforced by `tests/unit/test_architecture.py` (AST scan of imports) and by ruff's
`TID251` banned-API check.

## Profiles (ADR 0008)

A data root holds one book per issuer profile (`profiles/<slug>/`). `infrastructure/profiles.py`
discovers profiles (`Workspace`) and resolves which one a command uses. `bootstrap.build_container`
takes **one** profile and wires repositories to its `DataLayout`, so a container can never see
another issuer's files. `bootstrap.Books` builds containers per profile on demand for the web
server, which serves every profile under `/p/<slug>/`. The CLI resolves the profile in
`interfaces/cli/context.py`; `container(ctx, write=True)` refuses an implicit config default when
several profiles exist.

## Key flows

**Issue an invoice** (`application/invoicing/issue_invoice.py`)

1. `prepare(command)` — loads supplier, client, existing invoices; computes the next number,
   due date, bank account, recurring item; returns an `InvoiceDraft` with warnings. No side effects.
2. The interface shows the recap and asks for confirmation (CLI prompt / `--yes`, web "Vystavit").
3. `issue(draft)` — renders the PDF *first*, then appends the record (repository refuses a used
   number), then writes the PDF. A rendering failure leaves nothing behind.

**Storage** (`infrastructure/storage/`) — three JSON files in the profile's book, read fresh on every
call, written read-modify-write under an `flock`, atomically (temp file + `os.replace`), with
30 rolling backups per file in `data/.backups/`. Format: `docs/data-format.md`.

**PDF** (`infrastructure/pdf/`) — `InvoiceView` pre-formats everything (Czech numbers/dates),
Jinja2 renders `templates/invoice.html`, WeasyPrint makes the PDF; the QR code is a PNG data URI
of the SPAYD string. A file at `<book>/templates/invoice.html` overrides the packaged template (per profile).

**Web** (`interfaces/web/`) — stdlib `ThreadingHTTPServer`; `api.py` is pure request→response
functions for one profile's container; `server.py` does routing by `/p/<slug>/`, transport and
security (127.0.0.1, Host check, same-Origin + JSON for POST, CSP, slugs looked up never joined
into paths, PDFs served by invoice number only within the profile). Frontend is one HTML + one JS + one CSS file,
no build step; charts are inline SVG.

**Stripe sync** (`application/income/platform_sync.py`, ADR 0009)

1. `plan()` checks that the Stripe CLI is logged into the linked account and lists the missing
   closed months.
2. `fetch()` requests four reports per month through the `PlatformReports` port and reconciles
   them. The adapter is `infrastructure/stripe_cli.py`, which calls the Stripe CLI; tests use a
   fake. Nothing is written in this step.
3. `save()` archives the raw CSVs, then stores the months (refused if any month failed).

## Adding a module (e.g. expenses)

A module lives **inside a profile**. Mirror invoicing in each layer, add its ports to
`application/ports.py`, its files to `DataLayout` (per book), wire it in `bootstrap.Container`,
expose it in `interfaces/` (CLI commands get the profile via `container(ctx, write=…)`, web routes
sit under `/p/<slug>/api/`). Cross-module
reports belong in `application/reporting/`. Record the design in an ADR first.
