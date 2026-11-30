# accounting

Small, local-first accounting app. Today it issues Czech invoices — PDF with a QR Platba code,
numbering series, recurring monthly items, multiple clients — and shows overviews per year,
month and client in a local web UI. Several **issuer profiles** can live side by side, each a
fully separate book (supplier, clients, invoices, numbering, statistics). Expenses and
bookkeeping are planned.

- **Your data stays yours:** everything private lives in a separate data directory
  (default `~/Documents/Fakturace`), never in this repository. See [ADR 0001](docs/decisions/0001-data-outside-repo.md).
- **CLI first**, built to be driven by Claude Code; a no-build web UI for browsing and charts.
- Clean architecture, typed (mypy strict), tested, with CI.

## Quick start

Requires [uv](https://docs.astral.sh/uv/) and pango for WeasyPrint (`brew install pango`,
or `apt install libpango-1.0-0 libpangoft2-1.0-0`).

```bash
git clone https://github.com/JanMikes/accounting && cd accounting
make setup                      # deps + leak-guard git hooks

# optional: choose where your data lives (default ~/Documents/Fakturace)
cp config.example.toml config.toml

uv run accounting profiles create jana             # one book per issuer
uv run accounting -p jana init --ic 12345678 \
  --account 19-2000145399/0800 --email jana@example.com --dry-run   # name/address from ARES
uv run accounting -p jana init --ic 12345678 --account 19-2000145399/0800 --yes
uv run accounting clients add --ic 12345678        # prefilled from ARES, confirm
uv run accounting invoices new -c <client> -a 15000 # shows a recap, asks to confirm
uv run accounting serve                             # http://127.0.0.1:8765
```

## Commands

| Command | What it does |
|---|---|
| `accounting profiles list\|show\|create <slug>` | issuer profiles (one independent book each) |
| `accounting --profile <slug> …` / `ACCOUNTING_PROFILE` | choose the issuer (required for writes when several exist) |
| `accounting profiles migrate-root <slug> [--yes]` | move an old single-book data root into a profile (dry run first) |
| `accounting init --ic … --account … [--dry-run\|--yes]` | set up a profile's issuer (ARES prefill) |
| `accounting invoices external add 20260012 [--note …]` | register a number used elsewhere (continue a series) |
| `accounting invoices new -c X -a 1000 [-d text] [-i "Item=2x500"] [--recurring] [--dry-run] [--yes]` | issue an invoice (recap + confirmation) |
| `accounting invoices list [-c X] [-y 2026] [-m 3] [-s text] [--json]` | list / filter |
| `accounting invoices show 20260001` | detail incl. amendment history |
| `accounting invoices amend 20260001 --reason … [--due-date] [-i …]` | explicit correction, history kept |
| `accounting invoices regenerate 20260001` / `render 20260001 -o x.pdf` | re-render PDF / render elsewhere |
| `accounting clients list` / `clients add --ic …` | clients (ARES lookup) |
| `accounting stats [-y 2026] [-c X] [--json]` | totals per year / month / client, rolling 12 months |
| `accounting -p <slug> stripe link` / `stripe sync [--dry-run]` / `stripe months` | income through Stripe as reconciled monthly settlements (via the Stripe CLI) |
| `accounting serve` | local web UI per profile (`/p/<slug>/`, switcher in the header) |
| `accounting config` | where data is read from, which profile and issuer is active |
| `accounting migrate-legacy <dir>` | one-off import from the original prototype |

## Development

```bash
make check     # ruff, mypy --strict, pytest (+coverage), leak guard
make fmt
```

Read [CLAUDE.md](CLAUDE.md) (conventions, definition of done),
[docs/architecture.md](docs/architecture.md), [docs/domain.md](docs/domain.md) (business rules),
[docs/data-format.md](docs/data-format.md) and [docs/decisions/](docs/decisions/).

A Claude Code skill for invoicing from any directory lives in
[`integrations/claude-skill/`](integrations/claude-skill/SKILL.md); install it with
`ln -s "$PWD/integrations/claude-skill" ~/.claude/skills/invoicing`.

## License

MIT
