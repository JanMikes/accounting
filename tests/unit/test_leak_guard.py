"""The leak guard must catch private values from the data dir — tested with fictional data."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

from tests.conftest import PREFERRED_ACCOUNT, other_supplier, seed_legacy_root, seed_profile

PUBLIC = ("Testovací Dodavatel",)  # stands in for the repo's git identity name


def load_guard() -> ModuleType:
    path = Path(__file__).resolve().parents[2] / "tools" / "leak_guard.py"
    spec = importlib.util.spec_from_file_location("leak_guard", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["leak_guard"] = module
    spec.loader.exec_module(module)
    return module


guard = load_guard()


def findings(tmp_path: Path, text: str, name: str = "src/x.py") -> list[str]:
    settings = seed_legacy_root(tmp_path / "books")
    secrets = guard.load_secrets(settings.data_root, PUBLIC)
    return list(guard.scan([(name, text)], secrets))


def test_detects_private_values_in_various_spellings(tmp_path: Path) -> None:
    for leaked in (
        "IČ: 11111111",
        "IBAN CZ55 0800 0000 0012 3456 7899",
        f"account {PREFERRED_ACCOUNT}",
        "pay to 1234567899 please",
        "mail dodavatel@example.com",
        "call 000 000 000",
        "street Fiktivní 2",
        "client Acme s.r.o.",
        "alias PAU here",
    ):
        assert findings(tmp_path, leaked), leaked


def test_findings_are_masked(tmp_path: Path) -> None:
    (problem,) = findings(tmp_path, "x 11111111 y")
    assert "11111111" not in problem and "11…11" in problem


def test_clean_text_and_supplier_name_pass(tmp_path: Path) -> None:
    assert (
        findings(tmp_path, "Copyright Testovací Dodavatel. Česká republika, Praha, 0308, CZK") == []
    )
    assert findings(tmp_path, "number 111111112 is longer and not a match") == []


def test_tracked_data_files_are_flagged(tmp_path: Path) -> None:
    assert findings(tmp_path, "", name="vystavene-faktury/x.pdf")
    assert findings(tmp_path, "", name="data/invoices.json")
    assert findings(tmp_path, "", name="config.toml")
    assert not findings(tmp_path, "", name="config.example.toml")
    assert not findings(tmp_path, "", name="tests/fixtures/data/invoices.json")


def profile_findings(root: Path, text: str, public: tuple[str, ...] = PUBLIC) -> list[str]:
    return list(guard.scan([("src/x.py", text)], guard.load_secrets(root, public)))


def test_reads_every_profile_and_the_old_root(tmp_path: Path) -> None:
    root = tmp_path / "books"
    seed_legacy_root(root)
    seed_profile(root, "jana")
    seed_profile(root, "petr", other_supplier())
    for leaked in ("IČ 44444444", "Jiná 9", "petr@example.com", "client Acme s.r.o."):
        assert profile_findings(root, leaked), leaked


def test_other_issuers_name_is_private_owner_name_is_not(tmp_path: Path) -> None:
    root = tmp_path / "books"
    seed_profile(root, "jana")
    seed_profile(root, "petr", other_supplier())
    assert profile_findings(root, "Faktury pro Petr Druhý")
    assert profile_findings(root, "Faktury pro PETR DRUHÝ")
    assert not profile_findings(root, "Copyright Testovací Dodavatel")
    # without the identity exemption the owner's name is private too
    assert profile_findings(root, "Copyright Testovací Dodavatel", public=())


def test_profile_names_are_private_unless_part_of_the_identity(tmp_path: Path) -> None:
    root = tmp_path / "books"
    seed_profile(root, "jana")
    seed_profile(root, "petr-druhy", other_supplier())
    assert profile_findings(root, "accounting --profile petr-druhy")
    assert profile_findings(root, "accounting --profile jana", public=())
    assert not profile_findings(root, "accounting --profile jana", public=("Jana Testová",))
    seed_profile(root, "ana")  # too short to scan without false positives
    assert not profile_findings(root, "banana ana")


def test_public_identity_names_come_from_git() -> None:
    names = guard.public_identity_names()
    assert names and all(n.strip() for n in names)


def test_identity_check_exempts_only_the_listed_commits() -> None:
    accepted = frozenset({"a" * 40})
    ok = "1+someone@users.noreply.github.com"
    commits = [
        ("a" * 40, ok, "owner@example.com"),  # listed: accepted
        ("b" * 40, ok, ok),  # fine
        ("c" * 40, "owner@example.com", ok),  # not listed: flagged
    ]
    (problem,) = guard.identity_problems(commits, accepted)
    assert problem.startswith("commit cccccccccc") and "owner@example.com" not in problem


def test_accepted_identity_commits_are_full_shas() -> None:
    assert all(len(sha) == 40 for sha in guard.ACCEPTED_IDENTITY_COMMITS)


def test_platform_account_ids_are_caught_inside_other_ids(tmp_path: Path) -> None:
    import json

    root = tmp_path / "books"
    profile = seed_profile(root, "jana")
    profile.layout.platform_income_file.write_text(
        json.dumps({"schema_version": 1, "accounts": [{"platform": "stripe",
                    "account_id": "acct_9ZZTESTFAKE7654321"}], "months": []})
    )  # fmt: skip
    assert profile_findings(root, "acct_9ZZTESTFAKE7654321")
    assert profile_findings(root, "run frr_1AbCdTESTFAKE7654321xyz")  # embedded in another id
    assert not profile_findings(root, "frr_1AbCdOTHERxyzabcdefg")
