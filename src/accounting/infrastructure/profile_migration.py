"""Move a pre-profiles data root (the reserved profile ``root``) into ``profiles/<slug>/``.

Safety, in order (docs/decisions/0008):
1. ``plan_root_migration`` is read-only — the CLI shows it as a dry run;
2. ``execute`` holds the book's lock, refuses an existing target or a leftover staging folder,
   writes a tar.gz backup into ``<data_root>/backups/`` and verifies it;
3. copies every file into a hidden staging folder and verifies each SHA-256 against the source;
4. renames the staging folder into place (atomic) and verifies again;
5. only then deletes the originals — ``supplier.json`` first, so a crash midway can never leave
   two live copies of the same book (the root stops being a profile at the first deletion).
Nothing is deleted if any check fails.
"""

from __future__ import annotations

import hashlib
import shutil
import tarfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from accounting.domain.errors import ValidationError
from accounting.infrastructure.config import DataLayout
from accounting.infrastructure.profiles import Workspace, validate_slug
from accounting.infrastructure.storage.files import exclusive_lock

BOOK_ENTRIES = ("data", "vystavene-faktury", "templates", "archive")
BACKUPS_DIR = "backups"
LOCK_NAME = ".lock"


class MigrationVerificationError(ValidationError):
    pass


@dataclass(frozen=True, slots=True)
class RootMigrationPlan:
    data_root: Path
    slug: str
    target: Path
    staging: Path
    backup: Path
    files: tuple[Path, ...]  # relative to data_root
    total_bytes: int
    left_in_place: tuple[str, ...]  # root entries that are not part of the book

    def count_by_entry(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for rel in self.files:
            counts[rel.parts[0]] = counts.get(rel.parts[0], 0) + 1
        return counts


@dataclass(frozen=True, slots=True)
class RootMigrationReport:
    target: Path
    backup: Path
    files: int
    total_bytes: int


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _book_files(root: Path) -> list[Path]:
    found: list[Path] = []
    for entry in BOOK_ENTRIES:
        base = root / entry
        if not base.exists():
            continue
        for path in sorted(base.rglob("*")):
            if path.is_symlink():
                raise ValidationError(f"Refusing to migrate a symlink: {path}")
            if path.is_file() and not (path.name == LOCK_NAME and path.parent == root / "data"):
                found.append(path.relative_to(root))
    return found


def plan_root_migration(workspace: Workspace, slug: str, stamp: str) -> RootMigrationPlan:
    """Read-only: what would move where. Raises if the migration cannot be done safely."""
    validate_slug(slug)
    if workspace.legacy_root is None:
        raise ValidationError(
            f"No pre-profiles book in {workspace.data_root} (no data/supplier.json there)."
        )
    target = workspace.profiles_dir / slug
    if target.exists():
        raise ValidationError(f"Target {target} already exists — refusing to overwrite it.")
    staging = workspace.profiles_dir / f".{slug}.migrating"
    if staging.exists():
        raise ValidationError(
            f"Leftover staging folder {staging} from an interrupted run — inspect and remove it first."
        )
    root = workspace.data_root
    files = _book_files(root)
    left = tuple(sorted(e.name for e in root.iterdir() if e.name not in BOOK_ENTRIES))
    return RootMigrationPlan(
        data_root=root,
        slug=slug,
        target=target,
        staging=staging,
        backup=root / BACKUPS_DIR / f"root-before-profiles-{stamp}.tar.gz",
        files=tuple(files),
        total_bytes=sum((root / f).stat().st_size for f in files),
        left_in_place=left,
    )


def _write_backup(plan: RootMigrationPlan, hashes: dict[Path, str]) -> None:
    if plan.backup.exists():
        raise ValidationError(f"Backup {plan.backup} already exists")
    plan.backup.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(plan.backup, "w:gz") as tar:
        for rel in plan.files:
            tar.add(plan.data_root / rel, arcname=str(rel), recursive=False)
    with tarfile.open(plan.backup, "r:gz") as tar:
        for rel in plan.files:
            member = tar.extractfile(str(rel))
            if member is None or hashlib.sha256(member.read()).hexdigest() != hashes[rel]:
                raise MigrationVerificationError(f"Backup verification failed for {rel}")


def _verify(base: Path, hashes: dict[Path, str], stage: str) -> None:
    for rel, expected in hashes.items():
        copy = base / rel
        if not copy.is_file() or sha256(copy) != expected:
            raise MigrationVerificationError(f"{stage}: checksum mismatch for {rel}")


def _remove_originals(plan: RootMigrationPlan) -> None:
    root = plan.data_root
    supplier = DataLayout(root).supplier_file.relative_to(root)
    for rel in sorted(plan.files, key=lambda r: r != supplier):  # supplier.json first
        (root / rel).unlink()
    for entry in BOOK_ENTRIES:
        base = root / entry
        if not base.exists():
            continue
        for directory in sorted((d for d in base.rglob("*") if d.is_dir()), reverse=True):
            if not any(directory.iterdir()):
                directory.rmdir()


def execute(
    plan: RootMigrationPlan, copy: Callable[[Path, Path], object] = shutil.copy2
) -> RootMigrationReport:
    root = plan.data_root
    layout = DataLayout(root)
    with exclusive_lock(layout.lock_file):
        if plan.target.exists() or plan.staging.exists():
            raise ValidationError(f"{plan.target} (or its staging folder) appeared meanwhile")
        if _book_files(root) != list(plan.files):
            raise ValidationError("The data changed since the dry run — run it again.")
        hashes = {rel: sha256(root / rel) for rel in plan.files}
        _write_backup(plan, hashes)
        try:
            for rel in plan.files:
                destination = plan.staging / rel
                destination.parent.mkdir(parents=True, exist_ok=True)
                copy(root / rel, destination)
            for entry in BOOK_ENTRIES:  # keep empty book folders (e.g. templates/)
                if (root / entry).is_dir():
                    (plan.staging / entry).mkdir(parents=True, exist_ok=True)
            _verify(plan.staging, hashes, "copy")
        except BaseException:
            shutil.rmtree(plan.staging, ignore_errors=True)
            raise
        plan.staging.rename(plan.target)
        try:
            _verify(plan.target, hashes, "after rename")
        except MigrationVerificationError:
            plan.target.rename(plan.staging)  # hide it again: never two live copies of a book
            raise
        _remove_originals(plan)
    layout.lock_file.unlink(missing_ok=True)
    for entry in BOOK_ENTRIES:
        base = root / entry
        if base.is_dir() and not any(base.iterdir()):
            base.rmdir()
    return RootMigrationReport(
        target=plan.target, backup=plan.backup, files=len(plan.files), total_bytes=plan.total_bytes
    )
