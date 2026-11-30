# 0007 — Migration from the Claude-Desktop prototype

- Status: accepted
- Date: 2026-11-30

## Context
The first version was a prototype with Czech-keyed JSON (`dodavatel.json`, `kontakty.json`,
`faktury.json`) and rules written in prose (a client-specific confirm rule, a client-specific
monthly item).

## Decision
`accounting migrate-legacy <prototype dir>` converts copy-only into schema v1:
- bank account per invoice resolved as the prototype renderer did (invoice override → client
  preferred account → supplier default) and frozen on the record;
- parties snapshotted from current contacts (ADR 0003);
- `puvod: "externi"` → external number; `puvod: "idoklad"` → origin `idoklad`, others `prototype`;
- prose rules become data: a client with a preferred account gets `confirm_bank_account: true`;
  a client whose latest invoice has an item ending in `(<Czech month> <year>)` gets a `recurring`
  item inferred from it; `service_period` is parsed from such items;
- totals and VS are validated; original JSON is copied to `<data_dir>/archive/prototype-<date>/`;
  PDFs are copied and checksum-verified; nothing in the source is modified.
