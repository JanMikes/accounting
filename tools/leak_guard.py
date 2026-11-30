#!/usr/bin/env python3
"""Leak guard — keeps private data out of this PUBLIC repository.

The deny-list is built at runtime from the private data root — EVERY issuer profile in it
(profiles/<slug>/: supplier, clients, invoices) plus an old single-book root — so no secret
value ever has to be written into the repo itself. Findings are printed masked.

Checks:
  1. private values (IČ, DIČ, accounts, IBANs, e-mails, phones, streets, client names, supplier
     names, profile names, …) do not appear in the scanned content. A supplier name is public
     only if it is the repository's git identity (author/committer name, user.name) — that
     name is in LICENSE and every commit anyway; every other issuer's name is private;
  2. no data/PDF files are tracked;
  3. (--history) every commit author/committer e-mail is a GitHub noreply address.

Modes:
  --staged    staged changes only (pre-commit hook)
  --tree      all tracked files in the working tree (default)
  --history   every commit on every branch, incl. messages and metadata (pre-push hook)

Without a data dir (e.g. CI) check 1 is skipped with a notice; 2 and 3 still run.
Exit code 1 on any finding.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import unicodedata
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from accounting.infrastructure.config import load_settings  # noqa: E402
from accounting.infrastructure.storage.files import read_json  # noqa: E402

# Values too generic to be private, never flagged.
GENERIC = {
    "česká republika",
    "prevodem",
    "převodem",
    "ks",
    "czk",
    "eur",
    "usd",
    "0308",
    "praha",
}
PROFILE_SLUG = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?$")
FORBIDDEN_TRACKED = re.compile(r"(\.pdf$|(^|/)data/[^/]+\.json$|(^|/)config\.toml$|\.env$)")
FIXTURE_ALLOWED = re.compile(r"^tests/")
NOREPLY = re.compile(r"(@users\.noreply\.github\.com|^noreply@github\.com)$")


@dataclass(frozen=True)
class Secret:
    label: str
    value: str
    pattern: re.Pattern[str]


def _mask(value: str) -> str:
    return value[:2] + "…" + value[-2:] if len(value) > 6 else "…"


def _pattern(value: str) -> re.Pattern[str]:
    compact = re.sub(r"\s+", "", value)
    if compact.replace("+", "").replace("/", "").replace("-", "").isdigit() or re.fullmatch(
        r"[A-Z]{2}\d{2}[0-9A-Z]+", compact
    ):
        # numbers: tolerate any whitespace between characters (IBAN groups, phone spacing)
        body = r"\s*".join(re.escape(ch) for ch in compact)
        return re.compile(rf"(?<![0-9]){body}(?![0-9])", re.IGNORECASE)
    words = r"\s+".join(re.escape(w) for w in value.split())
    return re.compile(rf"(?<!\w){words}(?!\w)", re.IGNORECASE)


def _add(out: dict[str, Secret], label: str, value: Any, min_len: int = 4) -> None:
    if not isinstance(value, str):
        return
    value = value.strip()
    if len(re.sub(r"\s+", "", value)) < min_len or value.casefold() in GENERIC:
        return
    out.setdefault(value.casefold(), Secret(label, value, _pattern(value)))
    digits = re.sub(r"\D", "", value)
    if label.endswith(("phone", "telefon")) and len(digits) > 9:
        _add(out, label, digits[-9:])  # national form without +420
    if label.endswith("account") and "/" in value:
        _add(out, label, value.split("/")[0].split("-")[-1], min_len=6)  # bare account number


def _fold(text: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return ascii_text.casefold().strip()


def _is_public(value: Any, public_names: Iterable[str]) -> bool:
    """A public identity name, or one word of it (e.g. a profile named after its owner)."""
    if not isinstance(value, str):
        return False
    folded = _fold(value)
    for name in public_names:
        public = _fold(name)
        if folded == public or folded in public.replace("-", " ").split():
            return True
    return False


def _add_platform_account(out: dict[str, Secret], account_id: Any) -> None:
    """Stripe embeds the account's last 10 characters inside every object id (report runs,
    files, keys) — so the tail is matched as a substring, not as a whole word."""
    if not isinstance(account_id, str) or len(account_id) < 12:
        return
    tail = account_id[-10:]
    out.setdefault(
        f"platform:{tail}", Secret("platform.account", account_id, re.compile(re.escape(tail)))
    )


def _party(out: dict[str, Secret], prefix: str, d: dict[str, Any], include_name: bool) -> None:
    if include_name:
        _add(out, f"{prefix}.name", d.get("name") or d.get("nazev"))
        _add(out, f"{prefix}.id", d.get("id"))
    for key in ("company_id", "vat_id", "ic", "dic"):
        _add(out, f"{prefix}.{key}", d.get(key))
    contact = d.get("kontakt") or {}
    for key in ("email", "phone", "telefon"):
        _add(out, f"{prefix}.{key}", d.get(key) or contact.get(key))
    address = d.get("address") or d.get("adresa") or {}
    _add(out, f"{prefix}.street", address.get("street") or address.get("ulice"))
    for key in ("bank_account", "preferred_bank_account", "bankovni_ucet", "preferovany_ucet"):
        account = d.get(key)
        if isinstance(account, dict):
            _add(out, f"{prefix}.account", account.get("number") or account.get("cislo"))
            _add(out, f"{prefix}.iban", account.get("iban"))
    for alias in d.get("aliases") or d.get("zkratky") or ():
        _add(out, f"{prefix}.alias", alias, min_len=3)
    for person in d.get("contact_persons") or d.get("kontaktni_osoby") or ():
        _add(out, f"{prefix}.person", person.get("name") or person.get("jmeno"))
        _add(out, f"{prefix}.person_email", person.get("email"))


def load_secrets(data_root: Path, public_names: Iterable[str] = ()) -> list[Secret]:
    """Everything private in the data root: all profiles' books (and an old root book).
    Supplier names and profile names are private unless they are a public identity name."""
    public = list(public_names)
    found: dict[str, Secret] = {}
    files = [p for p in data_root.rglob("*.json") if ".backups" not in p.parts]
    for path in files:
        try:
            doc = read_json(path)
        except (ValueError, OSError):
            continue
        supplier = doc.get("supplier")
        if isinstance(supplier, dict):
            _party(found, "supplier", supplier, include_name=False)
            if not _is_public(supplier.get("name"), public):
                _add(found, "supplier.name", supplier.get("name"))
        if "jmeno" in doc and "ic" in doc:  # legacy dodavatel.json
            _party(found, "supplier", doc, include_name=False)
            if not _is_public(doc.get("jmeno"), public):
                _add(found, "supplier.name", doc.get("jmeno"))
        for client in doc.get("clients", []) + doc.get("kontakty", []):
            _party(found, "client", client, include_name=True)
        for invoice in doc.get("invoices", []):
            _party(found, "invoice.client", invoice.get("client") or {}, include_name=True)
            snapshot = invoice.get("supplier") or {}
            _party(found, "invoice.supplier", snapshot, include_name=False)
            if not _is_public(snapshot.get("name"), public):
                _add(found, "invoice.supplier.name", snapshot.get("name"))
            account = invoice.get("bank_account") or {}
            _add(found, "invoice.account", account.get("number"))
            _add(found, "invoice.iban", account.get("iban"))
            _add(found, "invoice.source_url", invoice.get("source_url"))
        for account in doc.get("accounts", []):  # platform_income.json (Stripe, ADR 0009)
            _add_platform_account(found, account.get("account_id"))
        for month in doc.get("months", []):
            _add_platform_account(found, month.get("account_id"))
    profiles_dir = data_root / "profiles"
    if profiles_dir.is_dir():
        for entry in profiles_dir.iterdir():
            slug = entry.name
            if entry.is_dir() and PROFILE_SLUG.fullmatch(slug) and not _is_public(slug, public):
                _add(found, "profile.name", slug)
    return list(found.values())


def public_identity_names() -> list[str]:
    """Names already public in this repository: every commit's author/committer + user.name."""
    names = set(_git("log", "--all", "--format=%an%n%cn").splitlines()) if _has_commits() else set()
    configured = subprocess.run(
        ["git", "config", "user.name"], cwd=ROOT, capture_output=True, text=True
    ).stdout.strip()
    names.add(configured)
    return sorted(n for n in names if n.strip())


def _has_commits() -> bool:
    return bool(_git("rev-parse", "--all").strip())


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=ROOT, check=True, capture_output=True, text=True
    ).stdout


def _staged() -> Iterator[tuple[str, str]]:
    for name in _git("diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z").split("\0"):
        if name:
            yield (
                name,
                subprocess.run(
                    ["git", "show", f":{name}"], cwd=ROOT, capture_output=True
                ).stdout.decode("utf-8", "replace"),
            )


def _tree() -> Iterator[tuple[str, str]]:
    for name in _git("ls-files", "-z").split("\0"):
        path = ROOT / name
        if name and path.is_file():
            yield name, path.read_bytes().decode("utf-8", "replace")


def _history() -> Iterator[tuple[str, str]]:
    if not _has_commits():
        return
    yield (
        "git history (diffs + messages)",
        _git("log", "--all", "-p", "--format=commit %H%n%an%n%cn%n%B"),
    )


def scan(sources: Iterable[tuple[str, str]], secrets: list[Secret]) -> list[str]:
    problems: list[str] = []
    for name, text in sources:
        if FORBIDDEN_TRACKED.search(name) and not FIXTURE_ALLOWED.match(name):
            problems.append(f"{name}: data/PDF/config file must never be committed")
        for secret in secrets:
            for match in secret.pattern.finditer(text):
                line = text.count("\n", 0, match.start()) + 1
                problems.append(
                    f"{name}:{line}: private value ({secret.label} {_mask(secret.value)})"
                )
    return problems


# Commits already public whose committer e-mail is not a noreply address: GitHub's web
# rebase-merge of PR #1 (2026-11-30) stamped the merging account's e-mail as committer. The owner
# accepted it; rewriting public history was not worth it. Only these exact commits are exempt —
# every other commit must still use noreply identities. Never extend this list to silence a
# new finding: fix the commit instead (merge locally, never with GitHub's merge buttons).
ACCEPTED_IDENTITY_COMMITS = frozenset(
    {
        "998878e53a14b3bede1aea9baa967421d5baa642",
        "feff6e2f9cc04f21d039c6b10fa60eb5dea0accc",
        "be6f87128916380a41b0fde6f8e0eb4bd7574a7e",
        "3758f2e7cae2d9fb99324dc467b9049aeeb082a1",
        "130aceeb9e538128aa17a6e33bcdc83f9d7c5f6d",
    }
)


def identity_problems(
    commits: Iterable[tuple[str, str, str]], accepted: frozenset[str] = ACCEPTED_IDENTITY_COMMITS
) -> list[str]:
    """(sha, author e-mail, committer e-mail) → findings for non-noreply identities."""
    problems = set()
    for sha, *emails in commits:
        if sha in accepted:
            continue
        for email in emails:
            if email and not NOREPLY.search(email):
                problems.add(
                    f"commit {sha[:10]} identity uses a non-noreply e-mail ({_mask(email)}); "
                    "set `git config user.email <id>+<login>@users.noreply.github.com`"
                )
    return sorted(problems)


def check_identities() -> list[str]:
    rows = _git("log", "--all", "--format=%H %ae %ce").splitlines()
    commits = [[*r.split(" "), "", ""][:3] for r in rows if r.strip()]
    return identity_problems((c[0], c[1], c[2]) for c in commits)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--staged", action="store_true")
    mode.add_argument("--tree", action="store_true")
    mode.add_argument("--history", action="store_true")
    parser.add_argument("--data-dir", help="Override the data root used to build the deny-list.")
    args = parser.parse_args(argv)

    data_root = load_settings(data_dir_override=args.data_dir).data_root
    secrets = load_secrets(data_root, public_identity_names()) if data_root.is_dir() else []
    if not secrets:
        print(
            f"leak-guard: no private data found at {data_root} — value scan skipped (structural checks only)"
        )

    if args.staged:
        problems = scan(_staged(), secrets)
    elif args.history:
        problems = scan(_tree(), secrets) + scan(_history(), secrets) + check_identities()
    else:
        problems = scan(_tree(), secrets)

    if problems:
        print("leak-guard: BLOCKED — private data would be published:", file=sys.stderr)
        for problem in sorted(set(problems)):
            print(f"  - {problem}", file=sys.stderr)
        return 1
    print(f"leak-guard: ok ({len(secrets)} private values checked)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
