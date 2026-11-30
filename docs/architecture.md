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
| `domain` | `domain`, `localization` | `Invoice`, `LineItem`, `Client`, `Supplier`, `InvoiceNumber`, `BankAccount`, SPAYD, periods, money | `tests/unit` |
| `application` | + `application` | `IssueInvoice`, `AmendInvoice`, `RegenerateInvoicePdf`, `AddClient`, `filter_invoices`, `build_overview`, ports | `tests/unit`, `tests/integration` |
| `infrastructure` | + `application` | `Json*Repository`, `FileDocumentStore`, `WeasyPrintInvoiceRenderer`, `AresRegistry`, `load_settings`, legacy import | `tests/integration` |
| `interfaces` | everything | `cli/` (typer app), `web/` (server, API handlers, static UI), `views.py` (JSON shapes) | `tests/integration` |

The rule is enforced by `tests/unit/test_architecture.py` (AST scan of imports) and by ruff's
`TID251` banned-API check.

## Key flows

**Issue an invoice** (`application/invoicing/issue_invoice.py`)

1. `prepare(command)` — loads supplier, client, existing invoices; computes the next number,
   due date, bank account, recurring item; returns an `InvoiceDraft` with warnings. No side effects.
2. The interface shows the recap and asks for confirmation (CLI prompt / `--yes`, web "Vystavit").
3. `issue(draft)` — renders the PDF *first*, then appends the record (repository refuses a used
   number), then writes the PDF. A rendering failure leaves nothing behind.

**Storage** (`infrastructure/storage/`) — three JSON files in the data dir, read fresh on every
call, written read-modify-write under an `flock`, atomically (temp file + `os.replace`), with
30 rolling backups per file in `data/.backups/`. Format: `docs/data-format.md`.

**PDF** (`infrastructure/pdf/`) — `InvoiceView` pre-formats everything (Czech numbers/dates),
Jinja2 renders `templates/invoice.html`, WeasyPrint makes the PDF; the QR code is a PNG data URI
of the SPAYD string. A file at `<data_dir>/templates/invoice.html` overrides the packaged template.

**Web** (`interfaces/web/`) — stdlib `ThreadingHTTPServer`; `api.py` is pure request→response
functions; `server.py` does transport and security (127.0.0.1, Host check, same-Origin + JSON for
POST, CSP, PDFs served by invoice number only). Frontend is one HTML + one JS + one CSS file,
no build step; charts are inline SVG.

## Adding a module (e.g. expenses)

Mirror invoicing in each layer, add its ports to `application/ports.py`, its files to
`DataLayout`, wire it in `bootstrap.Container`, expose it in `interfaces/`. Cross-module
reports belong in `application/reporting/`. Record the design in an ADR first.
