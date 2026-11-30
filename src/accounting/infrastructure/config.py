"""Configuration: where the private data root lives, the default profile, web server settings.

Resolution order for the data root (first hit wins) — docs/decisions/0001:
1. explicit override (CLI ``--data-dir``)
2. env ``ACCOUNTING_DATA_DIR``
3. ``data_dir`` in the first existing config file:
   env ``ACCOUNTING_CONFIG`` → ``<repo>/config.toml`` → ``~/.config/accounting/config.toml``
4. default ``~/Documents/Fakturace``

The data root holds one book per issuer profile (``profiles/<slug>/``, docs/decisions/0008);
which profile a command works on is resolved in ``infrastructure/profiles.py``.
"""

from __future__ import annotations

import os
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

ENV_DATA_DIR = "ACCOUNTING_DATA_DIR"
ENV_PROFILE = "ACCOUNTING_PROFILE"
ENV_CONFIG = "ACCOUNTING_CONFIG"
DEFAULT_DATA_DIR = Path("~/Documents/Fakturace")
USER_CONFIG = Path("~/.config/accounting/config.toml")
PROJECT_ROOT = Path(__file__).resolve().parents[3]


@dataclass(frozen=True, slots=True)
class DataLayout:
    """Files inside one book (a profile's folder). The only place that knows these paths."""

    root: Path

    @property
    def data_dir(self) -> Path:
        return self.root / "data"

    @property
    def supplier_file(self) -> Path:
        return self.data_dir / "supplier.json"

    @property
    def clients_file(self) -> Path:
        return self.data_dir / "clients.json"

    @property
    def invoices_file(self) -> Path:
        return self.data_dir / "invoices.json"

    @property
    def platform_income_file(self) -> Path:
        """Monthly settlements from payment platforms (Stripe), ADR 0009."""
        return self.data_dir / "platform_income.json"

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / ".backups"

    @property
    def lock_file(self) -> Path:
        return self.data_dir / ".lock"

    @property
    def issued_invoices_dir(self) -> Path:
        return self.root / "vystavene-faktury"

    @property
    def templates_dir(self) -> Path:
        """Optional per-user template overrides (e.g. invoice.html)."""
        return self.root / "templates"

    @property
    def archive_dir(self) -> Path:
        return self.root / "archive"

    def invoice_pdf(self, number: str) -> Path:
        return self.issued_invoices_dir / f"Vydaná faktura - {number}.pdf"


@dataclass(frozen=True, slots=True)
class Settings:
    data_root: Path
    data_root_source: str  # human-readable: where the value came from
    config_file: Path | None
    default_profile: str | None = None  # used only when --profile / ACCOUNTING_PROFILE are unset
    web_host: str = "127.0.0.1"  # bind address — keep it loopback
    web_port: int = 8765
    web_hostname: str | None = None  # optional friendly name, e.g. from /etc/hosts
    currency: str = "CZK"

    @property
    def web_url(self) -> str:
        return f"http://{self.web_hostname or self.web_host}:{self.web_port}/"


def default_config_candidates(env: Mapping[str, str]) -> list[Path]:
    candidates: list[Path] = []
    if env.get(ENV_CONFIG):
        candidates.append(Path(env[ENV_CONFIG]).expanduser())
    if (PROJECT_ROOT / "pyproject.toml").exists():
        candidates.append(PROJECT_ROOT / "config.toml")
    candidates.append(USER_CONFIG.expanduser())
    return candidates


def load_settings(
    *,
    data_dir_override: str | Path | None = None,
    env: Mapping[str, str] | None = None,
    config_candidates: Sequence[Path] | None = None,
) -> Settings:
    env = os.environ if env is None else env
    candidates = default_config_candidates(env) if config_candidates is None else config_candidates
    config_file = next((p for p in candidates if p.is_file()), None)
    config: dict[str, object] = {}
    if config_file is not None:
        with config_file.open("rb") as handle:
            config = tomllib.load(handle)

    if data_dir_override:
        data_dir, source = Path(data_dir_override), "--data-dir"
    elif env.get(ENV_DATA_DIR):
        data_dir, source = Path(env[ENV_DATA_DIR]), f"env {ENV_DATA_DIR}"
    elif isinstance(config.get("data_dir"), str):
        data_dir, source = Path(str(config["data_dir"])), f"config {config_file}"
    else:
        data_dir, source = DEFAULT_DATA_DIR, "default"

    web = config.get("web") if isinstance(config.get("web"), dict) else {}
    assert isinstance(web, dict)
    default_profile = config.get("default_profile")
    return Settings(
        data_root=data_dir.expanduser().resolve(),
        data_root_source=source,
        config_file=config_file,
        default_profile=str(default_profile).strip() if default_profile else None,
        web_host=str(web.get("host", "127.0.0.1")),
        web_port=int(web.get("port", 8765)),
        web_hostname=str(web["hostname"]).strip().lower() if web.get("hostname") else None,
        currency=str(config.get("currency", "CZK")),
    )
