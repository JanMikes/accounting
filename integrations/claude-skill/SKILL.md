---
name: invoicing
description: Issue and look up the user's Czech invoices (faktury) from any directory via the local `accounting` CLI in ~/accounting. Use when the user says things like "vystav fakturu", "vystav fakturu pro X za prosinec", "nová faktura", "kolik mám vyfakturováno", "kolik jsem letos vyfakturoval", "poslední faktura pro X", "pošli mi PDF faktury", "přidej klienta", "issue an invoice", "how much have I invoiced", or asks about invoices, clients (odběratelé) or invoicing statistics.
---

# Invoicing (Fakturace)

All invoicing goes through the CLI — never edit the data files by hand and never compute
numbers, dates or totals yourself. Run every command from anywhere as:

```bash
uv run --project ~/accounting accounting <command>
```

(abbreviated `acc` below). Business rules: `~/accounting/docs/domain.md`.

## Issue an invoice — always this sequence

1. **Identify the client.** `acc clients list` (or `--json`). Accept the id, an alias, the
   name or the IČ. If ambiguous, show the options and ask. If the client does not exist:
   `acc clients add --ic <IČ>` (prefills from ARES; show the result, ask for OK, then add `--yes`).
2. **Build the command.** Defaults: today, due in 10 days, CZK, one item with the supplier's
   default description.
   - Amount only: `acc invoices new -c <client> -a 25000`
   - Custom description: `-d "…"`. Several items: `-i "Popis=1500" -i "Konzultace=2x750"`
   - Monthly recurring item (clients with a `recurring` rule, shown in `clients list`):
     `--recurring` bills the next unbilled month automatically; `--period YYYY-MM` overrides.
   - Other due date: `--due-days 14` or `--due-date 2026-12-31`. Other issue date: `--issue-date`.
3. **Bank account confirmation.** If `clients list` shows the rule "potvrdit účet" for the client,
   ASK the user every time: keep the client's preferred account, or use the default one? Then pass
   `--account preferred` or `--account default`. Never choose for them.
4. **Recap first:** run the command with `--dry-run`, show the user the recap (client, items,
   total, dates, account, warnings) and wait for an explicit "yes".
5. **Issue:** repeat the exact same command with `--yes` instead of `--dry-run`. Report the
   invoice number and the PDF path (`computer://` link if the client supports it).

Never issue without the user's explicit confirmation of the recap.

## Look things up

- List: `acc invoices list [-c <client>] [-y 2026] [-m 11] [-s text] [-n 5] [--json]`
- Latest for a client: `acc invoices list -c <client> -n 1`
- Detail / PDF path: `acc invoices show <number>`; open it: `acc invoices open <number>`
- Totals: `acc stats [-y 2026] [-c <client>]` (per year, per month, per client, rolling 12 months)
- Web overview with charts and a form: `acc serve` → http://127.0.0.1:8765

## Corrections

Issued invoices are never changed silently. Only on the user's explicit request:
`acc invoices amend <number> --reason "…" [--due-date …] [-i "Popis=1000" …] [--note …]`
— show the listed changes, get OK, then add `--yes`. The original values stay in the record.
`acc invoices regenerate <number>` re-renders a PDF from the stored record (no data change).

## Privacy

The data directory (`acc config` shows where) is private. Never copy client names, amounts, IČ,
accounts or invoice contents into the public `~/accounting` repository, its docs or commits.
