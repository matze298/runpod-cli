"""Check that source imports are declared as runtime dependencies."""

import ast
import sys
import tomllib
from collections.abc import Mapping
from collections.abc import Set as AbstractSet
from importlib.metadata import packages_distributions
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name


def check_source_tree(
    source: Path,
    *,
    declared: AbstractSet[str],
    distributions: Mapping[str, list[str]],
) -> list[str]:
    """Find undeclared external imports under one source root.

    Returns:
        Diagnostics with source paths and line numbers.
    """
    local = {path.name if path.is_dir() else path.stem for path in source.iterdir()}
    failures = []
    for path in sorted(source.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                modules = [node.module]
            else:
                continue
            for name in modules:
                module = name.split(".", maxsplit=1)[0]
                if module in sys.stdlib_module_names or module in local:
                    continue
                candidates = distributions.get(module, [module])
                if declared.isdisjoint(canonicalize_name(candidate) for candidate in candidates):
                    failures.append(f"{path}:{node.lineno}: undeclared import {module!r}")
    return failures


def main() -> None:
    """Check the standalone project's source tree for undeclared imports.

    Raises:
        SystemExit: If any runtime import lacks a dependency declaration.
    """
    root = Path(__file__).resolve().parents[1]
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    requirements = [
        *project.get("dependencies", []),
        *(value for extra in project.get("optional-dependencies", {}).values() for value in extra),
    ]
    declared = {canonicalize_name(Requirement(value).name) for value in requirements}
    failures = check_source_tree(root / "src", declared=declared, distributions=packages_distributions())
    if failures:
        raise SystemExit("\n".join(failures))


if __name__ == "__main__":
    main()
