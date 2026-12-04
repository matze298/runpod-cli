"""Tests for the standalone runtime dependency check."""

import sys
from pathlib import Path


def _check_source_tree(source: Path, declared: set[str], distributions: dict[str, list[str]]) -> list[str]:
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))
    try:
        from scripts.check_dependencies import check_source_tree  # ruff: ignore[import-outside-top-level] - load repository tooling after the tests add its root.

        return check_source_tree(source, declared=declared, distributions=distributions)
    finally:
        sys.path.remove(str(root))


def test_check_source_tree_resolves_distribution_aliases_and_local_modules(tmp_path: Path) -> None:
    """Treat standard-library, package-local and declared aliased imports as valid."""
    source = tmp_path / "src"
    package = source / "runpod_cli"
    package.mkdir(parents=True)
    module = package / "catalog.py"
    module.write_text("import yaml\nimport os\nfrom runpod_cli import cli\n", encoding="utf-8")

    failures = _check_source_tree(
        source,
        declared={"pyyaml"},
        distributions={"yaml": ["PyYAML"]},
    )

    assert failures == []  # ruff: ignore[assert] - pytest expectation.


def test_check_source_tree_reports_undeclared_import_with_line(tmp_path: Path) -> None:
    """Report an undeclared third-party import with its source line."""
    source = tmp_path / "src"
    package = source / "runpod_cli"
    package.mkdir(parents=True)
    module = package / "catalog.py"
    module.write_text("import os\nimport requests\n", encoding="utf-8")

    failures = _check_source_tree(source, declared=set(), distributions={})

    assert failures == [f"{module}:2: undeclared import 'requests'"]  # ruff: ignore[assert] - pytest expectation.
