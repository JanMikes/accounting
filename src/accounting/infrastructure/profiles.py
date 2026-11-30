"""Issuer profiles — one complete, independent book per folder (docs/decisions/0008).

```
<data_root>/profiles/<slug>/{data/, vystavene-faktury/, templates/, archive/}
```

Each profile is a ``DataLayout`` of its own: supplier, clients, invoices, numbering, PDFs and
statistics never mix. A data root from before profiles existed (``data/supplier.json`` directly
in the root) keeps working as the reserved profile ``root`` until
``accounting profiles migrate-root <slug>`` moves it into ``profiles/<slug>/``.

Profile resolution (first hit wins): ``--profile`` → env ``ACCOUNTING_PROFILE`` →
``default_profile`` in config → the only existing profile → error listing the profiles.
A slug is only ever *looked up* among discovered folders; it is never joined into a path
unvalidated.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from accounting.domain.errors import DomainError, NotFoundError, ValidationError
from accounting.infrastructure.config import ENV_PROFILE, DataLayout
from accounting.infrastructure.storage import serialization as ser
from accounting.infrastructure.storage.files import write_json

PROFILES_DIR = "profiles"
LEGACY_SLUG = "root"  # the pre-profiles book stored directly in the data root
SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?$")
RESERVED_SLUGS = frozenset({LEGACY_SLUG})

SOURCE_FLAG = "--profile"
SOURCE_ENV = f"env {ENV_PROFILE}"
SOURCE_CONFIG = "config default_profile"
SOURCE_ONLY = "the only profile"


class ProfileError(DomainError):
    """The profile cannot be determined or does not exist."""


class UnknownProfile(ProfileError, NotFoundError):
    pass


def validate_slug(slug: str) -> str:
    if not SLUG_RE.fullmatch(slug):
        raise ValidationError(
            f"Invalid profile name {slug!r}: use 1-32 lowercase letters, digits or dashes "
            "(not starting or ending with a dash)."
        )
    if slug in RESERVED_SLUGS:
        raise ValidationError(f"{slug!r} is reserved (it names the pre-profiles data root)")
    return slug


@dataclass(frozen=True, slots=True)
class Profile:
    slug: str
    root: Path
    legacy: bool = False  # the old single-book layout in the data root itself

    @property
    def layout(self) -> DataLayout:
        return DataLayout(self.root)

    @property
    def initialised(self) -> bool:
        """True once a supplier (the issuer) has been set up with `accounting init`."""
        return self.layout.supplier_file.exists()


@dataclass(frozen=True, slots=True)
class ResolvedProfile:
    profile: Profile
    source: str  # SOURCE_* — shown to the user next to the issuer

    @property
    def explicit(self) -> bool:
        """Chosen for this invocation (flag or env), not by a stored default."""
        return self.source in (SOURCE_FLAG, SOURCE_ENV)


@dataclass(frozen=True, slots=True)
class Workspace:
    """All profiles under one data root."""

    data_root: Path

    @property
    def profiles_dir(self) -> Path:
        return self.data_root / PROFILES_DIR

    @property
    def legacy_root(self) -> Profile | None:
        if DataLayout(self.data_root).supplier_file.exists():
            return Profile(LEGACY_SLUG, self.data_root, legacy=True)
        return None

    def profiles(self) -> list[Profile]:
        """Every profile, read fresh from disk: the legacy root (if any) first, then by slug.
        Folders that are not valid slugs (dot-folders, migration staging) are ignored."""
        found: list[Profile] = []
        legacy = self.legacy_root
        if legacy is not None:
            found.append(legacy)
        if self.profiles_dir.is_dir():
            for entry in sorted(self.profiles_dir.iterdir()):
                if entry.is_dir() and SLUG_RE.fullmatch(entry.name) and entry.name != LEGACY_SLUG:
                    found.append(Profile(entry.name, entry))
        return found

    def find(self, slug: str) -> Profile | None:
        return next((p for p in self.profiles() if p.slug == slug), None)

    def get(self, slug: str) -> Profile:
        profile = self.find(slug)
        if profile is None:
            raise UnknownProfile(f"Unknown profile {slug!r}. {self._listing()}")
        return profile

    def create(self, slug: str) -> Profile:
        """An empty book: folders plus empty clients/invoices. The supplier comes from `init`."""
        validate_slug(slug)
        target = self.profiles_dir / slug
        if target.exists():
            raise ValidationError(f"Profile {slug!r} already exists ({target})")
        profile = Profile(slug, target)
        layout = profile.layout
        write_json(layout.clients_file, {"schema_version": ser.SCHEMA_VERSION, "clients": []})
        write_json(
            layout.invoices_file,
            {"schema_version": ser.SCHEMA_VERSION, "invoices": [], "external_numbers": []},
        )
        layout.issued_invoices_dir.mkdir(parents=True, exist_ok=True)
        return profile

    def _listing(self) -> str:
        slugs = [p.slug for p in self.profiles()]
        if not slugs:
            return "No profiles exist yet: run `accounting profiles create <name>`."
        return "Existing profiles: " + ", ".join(slugs) + "."

    def resolve(
        self,
        flag: str | None,
        env: Mapping[str, str],
        config_default: str | None,
    ) -> ResolvedProfile:
        for value, source in (
            (flag, SOURCE_FLAG),
            (env.get(ENV_PROFILE), SOURCE_ENV),
            (config_default, SOURCE_CONFIG),
        ):
            if value and value.strip():
                return ResolvedProfile(self.get(value.strip()), source)
        profiles = self.profiles()
        if len(profiles) == 1:
            return ResolvedProfile(profiles[0], SOURCE_ONLY)
        if not profiles:
            raise ProfileError(
                f"No profiles in {self.data_root}. "
                "Run `accounting profiles create <name>` and then `accounting init`."
            )
        raise ProfileError(
            "Several profiles exist — choose one with --profile <name> "
            f"(or env {ENV_PROFILE}). {self._listing()}"
        )
