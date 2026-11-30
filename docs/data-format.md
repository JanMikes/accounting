# Data directory format (schema v1)

The data root is private and lives outside the repo (default `~/Documents/Fakturace`). It holds
one **book per issuer profile** (ADR 0008):

```
<data_root>/
├── profiles/
│   ├── jana/                # one complete, independent book (layout below)
│   └── petr/
└── backups/                 # e.g. root-before-profiles-<timestamp>.tar.gz (from migrate-root)
```

Profile names (slugs) are 1–32 characters `[a-z0-9-]`. Folders with other names (dot-folders,
`.<slug>.migrating` staging) are ignored. A root that still has `data/supplier.json` directly in
it is the old single-book layout, served as the reserved profile `root` until
`accounting profiles migrate-root <slug>` moves it.

## One book (`profiles/<slug>/`)

```
<book>/
├── data/
│   ├── supplier.json        # the issuing business
│   ├── clients.json         # clients (odběratelé)
│   ├── invoices.json        # issued invoices + external numbers
│   ├── .backups/            # 30 rolling copies per file, written before every change
│   └── .lock                # flock for concurrent writers
├── vystavene-faktury/       # "Vydaná faktura - YYYYNNNN.pdf"
├── templates/invoice.html   # optional override of the packaged PDF template
└── archive/                 # e.g. the original prototype JSON, kept after migration
```

Every JSON file has `"schema_version": 1`. Amounts are strings with two decimals. Dates are ISO
`YYYY-MM-DD`. Hand edits are possible but validated on load (e.g. `total` must equal the sum of
the items, `variable_symbol` must equal `number`).

## supplier.json

```json
{
  "schema_version": 1,
  "supplier": {
    "id": "supplier",
    "name": "Testovací Dodavatel",
    "address": {"street": "Ukázková 1", "postal_code": "100 00", "city": "Praha", "country": "Česká republika"},
    "company_id": "00000000",
    "vat_id": null,
    "vat_payer": false,
    "email": "dodavatel@example.com",
    "phone": null,
    "web": null,
    "bank_account": {"number": "19-2000145399/0800", "iban": "CZ6508000000192000145399", "swift": "GIBACZPX", "bank_name": "Testbanka"},
    "invoice_defaults": {"constant_symbol": "0308", "due_days": 10, "currency": "CZK", "payment_method": "Převodem", "default_item_description": "Programování a vývojářské práce"}
  }
}
```

## clients.json

```json
{
  "schema_version": 1,
  "clients": [
    {
      "id": "retainer",
      "name": "Paušál, příspěvková organizace",
      "aliases": ["PAU"],
      "address": {"street": "Smyšlená 3", "postal_code": "300 00", "city": "Plzeň", "country": "Česká republika"},
      "company_id": "22222222",
      "vat_id": null,
      "email": null,
      "phone": null,
      "contact_persons": [{"name": "paní Testová", "email": "test@example.com", "phone": null}],
      "note": null,
      "preferred_bank_account": null,
      "confirm_bank_account": false,
      "recurring": {"description": "Měsíční podpora ({month} {year})", "amount": "1500.00"}
    }
  ]
}
```

## invoices.json

```json
{
  "schema_version": 1,
  "invoices": [
    {
      "number": "20260003",
      "origin": "app",
      "supplier_id": "supplier",
      "client_id": "retainer",
      "issue_date": "2026-09-30",
      "due_date": "2026-10-10",
      "service_period": "2026-10",
      "currency": "CZK",
      "items": [{"description": "Měsíční podpora (Říjen 2026)", "quantity": "1", "unit": "ks", "unit_price": "1500.00", "total": "1500.00"}],
      "total": "1500.00",
      "variable_symbol": "20260003",
      "constant_symbol": "0308",
      "payment_method": "Převodem",
      "vat_payer": false,
      "bank_account": {"number": "19-2000145399/0800", "iban": "CZ6508000000192000145399", "swift": "GIBACZPX", "bank_name": "Testbanka"},
      "supplier": {"name": "…", "address": {"…": "…"}, "company_id": "…", "vat_id": null, "email": "…", "phone": "…", "web": null},
      "client": {"name": "…", "address": {"…": "…"}, "company_id": "…", "vat_id": null, "email": null, "phone": null, "web": null},
      "note": null,
      "source_url": null,
      "amendments": [
        {"at": "2026-10-01T09:00:00+02:00", "reason": "Překlep v částce", "changes": [{"field": "items", "old": "…", "new": "…"}]}
      ]
    }
  ],
  "external_numbers": [{"number": "20260002", "note": "Vystaveno mimo systém."}]
}
```

Numbering, external numbers and statistics are per book: two profiles may both have an invoice
`20260001`.

`origin`: `app` (issued here), `prototype` (migrated from the earlier prototype), `idoklad`
(issued in iDoklad, migrated). Changing this format requires bumping `SCHEMA_VERSION` in
`infrastructure/storage/serialization.py` and shipping a migration.
