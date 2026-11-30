"""Clean-architecture dependency rule, enforced (docs/architecture.md).

domain          → domain, localization            (pure: no I/O, no frameworks)
application     → application, domain, localization
infrastructure  → anything except interfaces
interfaces      → anything
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src" / "accounting"

ALLOWED: dict[str, set[str]] = {
    "domain": {"domain", "localization"},
    "application": {"application", "domain", "localization"},
    "localization": {"localization"},
    "infrastructure": {"infrastructure", "application", "domain", "localization"},
}
THIRD_PARTY_FORBIDDEN_IN_CORE = {"jinja2", "weasyprint", "qrcode", "typer", "rich", "PIL"}


def imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
        elif isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
    return found


def modules(layer: str) -> list[Path]:
    return sorted((SRC / layer).rglob("*.py"))


@pytest.mark.parametrize("layer", sorted(ALLOWED))
def test_layer_dependencies(layer: str) -> None:
    violations = []
    for path in modules(layer):
        for module in imports(path):
            parts = module.split(".")
            if parts[0] == "accounting":
                target = parts[1] if len(parts) > 1 else ""
                if target not in ALLOWED[layer]:
                    violations.append(f"{path.relative_to(SRC)} imports {module}")
            elif layer in {"domain", "application"} and parts[0] in THIRD_PARTY_FORBIDDEN_IN_CORE:
                violations.append(f"{path.relative_to(SRC)} imports framework {module}")
    assert violations == []
