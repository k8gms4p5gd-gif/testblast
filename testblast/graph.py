"""Build an import graph for a repository and select the tests a change can break."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Sequence, Set

from .js_importer import JS_EXTENSIONS, extract_js_imports, resolve_js_import

from .importer import (
    build_module_index,
    extract_imports,
    module_name_for,
    should_skip_dir,
)

# Extensions that never affect tests.
IGNORED_SUFFIXES: Set[str] = {
    ".md", ".rst", ".txt", ".adoc", ".png", ".jpg", ".jpeg", ".gif", ".svg",
    ".webp", ".ico", ".pdf", ".mp4", ".mov", ".lock", ".woff", ".woff2",
    ".ttf", ".zip", ".gz",
}
IGNORED_NAMES: Set[str] = {".gitignore", ".gitattributes", ".editorconfig"}

# Files that can change how every test runs.
GLOBAL_FILES: Set[str] = {
    "pyproject.toml", "setup.py", "setup.cfg", "tox.ini", "pytest.ini", "conftest.py",
    "requirements.txt", "Pipfile", "Pipfile.lock", "poetry.lock", "uv.lock",
    "package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "tsconfig.json",
    "go.mod", "go.sum", "Cargo.toml", "Cargo.lock", "Gemfile", "Gemfile.lock",
    "pom.xml", "build.gradle", "build.gradle.kts", "Makefile", "Dockerfile",
}

CODE_EXTENSIONS: Set[str] = {
    ".py", ".pyi", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".go", ".rs",
    ".java", ".kt", ".kts", ".rb", ".php", ".cs", ".c", ".cc", ".cpp", ".h",
    ".hpp", ".swift", ".scala", ".sh", ".bash", ".ps1", ".lua", ".pl", ".r",
    ".dart", ".ex", ".exs", ".clj", ".vue", ".svelte",
}

TEST_DIR_NAMES: Set[str] = {"tests", "test", "__tests__", "spec", "specs"}


class AnalysisError(Exception):
    """Problem that stops the analysis and is shown to the user."""


@dataclass
class Analysis:
    """Result of analysing a set of changed files."""

    root: Path
    changed: List[str] = field(default_factory=list)
    tests: List[str] = field(default_factory=list)
    selected: List[str] = field(default_factory=list)
    skipped: List[str] = field(default_factory=list)
    reasons: Dict[str, List[str]] = field(default_factory=dict)
    unmapped: List[str] = field(default_factory=list)
    ignored: List[str] = field(default_factory=list)
    fallback: bool = False
    fallback_reasons: List[str] = field(default_factory=list)


def _name_tokens(value: str) -> List[str]:
    return [token for token in re.split(r"[^a-z0-9]+", value.lower()) if token]


def is_test_path(rel: str) -> bool:
    """True for files that look like tests, by naming conventions or location."""
    path = Path(rel)
    name = path.name
    lower = name.lower()
    suffix = path.suffix.lower()
    if suffix == ".py":
        return lower.startswith("test_") or lower.endswith("_test.py")
    if suffix not in CODE_EXTENSIONS:
        return False
    tokens = _name_tokens(name)
    if "test" in tokens or "spec" in tokens:
        return True
    stem = Path(name).stem.lower()
    if stem.endswith("test") or stem.endswith("tests"):
        return True  # FooTest.java, FooTests.cs
    return any(part.lower() in TEST_DIR_NAMES for part in path.parts[:-1])


def _is_global(rel: str) -> bool:
    path = Path(rel)
    name = path.name
    if name in GLOBAL_FILES:
        return True
    if name.startswith("requirements") and name.endswith(".txt"):
        return True
    return rel.startswith(".github/workflows/")


def _is_ignored(rel: str) -> bool:
    path = Path(rel)
    name = path.name
    upper = name.upper()
    if name in IGNORED_NAMES or upper.startswith(("README", "LICENSE", "CHANGELOG")):
        return True
    return path.suffix.lower() in IGNORED_SUFFIXES


def _normalize(root: Path, item: str) -> str:
    path = Path(item)
    if path.is_absolute():
        try:
            path = path.resolve().relative_to(root)
        except ValueError:
            raise AnalysisError("{}: path is outside {}".format(item, root)) from None
    return path.as_posix()


def iter_repo_files(root: Path) -> List[Path]:
    """Return every file under ``root``, pruning skipped directories."""
    root = Path(root)
    found: List[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(name for name in dirnames if not should_skip_dir(name))
        for name in sorted(filenames):
            found.append(Path(dirpath) / name)
    return found


class _RepoIndex:
    """Files, test list and import graph of one repository."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.files: List[Path] = iter_repo_files(root)
        self.rel: Dict[Path, str] = {
            path: path.relative_to(root).as_posix() for path in self.files
        }
        self.python_files: List[Path] = [
            path for path in self.files if path.suffix == ".py"
        ]
        self.js_files: Set[Path] = {
            path for path in self.files
            if path.suffix.lower() in JS_EXTENSIONS and not path.is_symlink()
        }
        self.tests: List[str] = sorted(
            self.rel[path] for path in self.files if is_test_path(self.rel[path])
        )
        self.test_paths: Set[Path] = {root / test for test in self.tests}
        module_index = build_module_index(root)
        # Canonical module name per Python file, preferring the shortest
        # candidate (src/pkg/mod.py -> pkg.mod rather than src.pkg.mod).
        self.module_names: Dict[Path, str] = {}
        for name, path in module_index.items():
            current = self.module_names.get(path)
            if current is None or len(name) < len(current):
                self.module_names[path] = name
        self.imports: Dict[Path, Set[Path]] = {}
        self.dependents: Dict[Path, Set[Path]] = {
            path: set() for path in self.python_files
        }
        self.dependents.update({path: set() for path in self.js_files})
        for path in self.python_files:
            try:
                source = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            module, is_package = module_name_for(root, path)
            resolved: Set[Path] = set()
            for candidate in extract_imports(source, module, is_package):
                target = module_index.get(candidate)
                if target is not None and target != path:
                    resolved.add(target)
            self.imports[path] = resolved
            for target in resolved:
                self.dependents[target].add(path)
        for path in sorted(self.js_files):
            try:
                source = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            resolved = set()
            for specifier in extract_js_imports(source):
                resolved.update(resolve_js_import(path, specifier, self.js_files))
            self.imports[path] = resolved
            for target in resolved:
                self.dependents[target].add(path)


def _chain_reason(chain: List[str]) -> str:
    # chain is [changed_module, ..., test_module]; show it test-first.
    modules = list(reversed(chain[:-1]))
    return "imports " + " -> ".join(modules) + " (changed)"


def _tests_reached_by(index: _RepoIndex, start: Path) -> Dict[Path, List[str]]:
    """Breadth-first walk over dependents; return test -> import chain."""
    start_name = index.module_names.get(start, index.rel.get(start, str(start)))
    chains: Dict[Path, List[str]] = {start: [start_name]}
    queue: List[Path] = [start]
    seen: Set[Path] = {start}
    found: Dict[Path, List[str]] = {}
    while queue:
        current = queue.pop(0)
        dependents = sorted(
            index.dependents.get(current, ()),
            key=lambda p: index.rel.get(p, str(p)),
        )
        for dependent in dependents:
            if dependent in seen:
                continue
            seen.add(dependent)
            name = index.module_names.get(
                dependent, index.rel.get(dependent, str(dependent))
            )
            chains[dependent] = chains[current] + [name]
            if dependent in index.test_paths:
                found[dependent] = [_chain_reason(chains[dependent])]
            queue.append(dependent)
    return found


def analyze(
    root: Path, changed_files: Sequence[str], allow_unmapped: bool = False
) -> Analysis:
    """Select the tests that ``changed_files`` can break.

    ``changed_files`` are paths relative to ``root`` (absolute paths inside
    ``root`` are accepted too). Raises :class:`AnalysisError` when ``root``
    has no test files or a path is outside it.
    """
    root = Path(root).resolve()
    index = _RepoIndex(root)
    if not index.tests:
        raise AnalysisError("no test files found under {}".format(root))
    changed = sorted({_normalize(root, item) for item in changed_files})
    result = Analysis(root=root, changed=changed, tests=index.tests)
    reasons: Dict[str, List[str]] = {}
    global_reasons: List[str] = []

    def add(test_rel: str, reason: str) -> None:
        reasons.setdefault(test_rel, []).append(reason)

    for rel in changed:
        path = root / rel
        if _is_global(rel):
            global_reasons.append("test configuration changed: " + rel)
            continue
        if is_test_path(rel):
            if rel in index.tests:
                add(rel, "changed file")
            else:
                result.ignored.append(rel)
            continue
        if _is_ignored(rel):
            result.ignored.append(rel)
            continue
        if not path.exists():
            # Deleted file: its dependents cannot be found statically, so be safe.
            result.unmapped.append(rel)
            continue
        if path in index.module_names:
            reached = _tests_reached_by(index, path)
            for test_path, test_reasons in reached.items():
                for reason in test_reasons:
                    add(index.rel[test_path], reason)
            if not reached:
                result.unmapped.append(rel)
            continue
        # JS/TS files retain name matching as well as graph reachability.
        matched = False
        if path in index.js_files:
            reached = _tests_reached_by(index, path)
            for test_path, test_reasons in reached.items():
                for reason in test_reasons:
                    add(index.rel[test_path], reason)
            matched = bool(reached)
        # Any non-Python file: match test file names by tokens.
        stem_tokens = _name_tokens(Path(rel).stem)
        if stem_tokens:
            for test_rel in index.tests:
                tokens = set(_name_tokens(Path(test_rel).name))
                if all(token in tokens for token in stem_tokens):
                    add(test_rel, "name matches " + Path(rel).stem)
                    matched = True
        if not matched:
            result.unmapped.append(rel)

    fallback_reasons = list(global_reasons)
    if result.unmapped and not allow_unmapped:
        fallback_reasons.append("no test mapped to: " + ", ".join(result.unmapped))
    if fallback_reasons:
        result.fallback = True
        result.fallback_reasons = fallback_reasons
        result.selected = list(index.tests)
        result.reasons = {test: reasons[test] for test in sorted(reasons)}
    else:
        result.selected = sorted(reasons)
        result.reasons = {test: reasons[test] for test in result.selected}
    selected_set = set(result.selected)
    result.skipped = [test for test in index.tests if test not in selected_set]
    return result
