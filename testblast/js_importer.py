"""Lightweight static relative-import discovery for JavaScript and TypeScript."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import List, Set

JS_EXTENSIONS = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")

# Treat comments, quoted strings and template literals as whole tokens so text
# such as // import './example' does not create an ordinary import edge.
# This is deliberately a scanner, not a complete JavaScript parser.
_TOKEN = re.compile(
    r"""//[^\n]*|/\*.*?(?:\*/|\Z)|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`|[A-Za-z_$][\w$]*|[^\s]""",
    re.DOTALL,
)
_IDENTIFIER = re.compile(r"[A-Za-z_$][\w$]*\Z")


def _relative_literal(token: str) -> str:
    if len(token) < 2 or token[0] not in ("'", '"') or token[-1] != token[0]:
        return ""
    value = token[1:-1]
    # Escaped specifiers need JS string decoding; do not guess.
    if "\\" in value or not (value in (".", "..") or value.startswith(("./", "../"))):
        return ""
    return value


def _from_literal(tokens: List[str], start: int) -> str:
    """Read a simple static import/export binding list followed by 'from'."""
    depth = 0
    for i in range(start, len(tokens)):
        token = tokens[i]
        if token == "from" and depth == 0:
            return _relative_literal(tokens[i + 1]) if i + 1 < len(tokens) else ""
        if token == "{":
            depth += 1
        elif token == "}":
            depth -= 1
            if depth < 0:
                break
        elif token not in (",", "*") and not _IDENTIFIER.fullmatch(token):
            break
        elif token in ("import", "export") and depth == 0:
            break
    return ""


def extract_js_imports(source: str) -> Set[str]:
    """Find literal relative import, re-export, require and dynamic-import paths.

    Bare package imports are ignored. Comments and ordinary string literals
    are skipped rather than searched as source code.
    """
    tokens = [
        match.group() for match in _TOKEN.finditer(source)
        if not match.group().startswith(("//", "/*"))
    ]
    found: Set[str] = set()
    for i, token in enumerate(tokens[:-1]):
        if token not in ("import", "export", "require"):
            continue
        if i and tokens[i - 1] == ".":
            continue  # property access, not a module import
        next_token = tokens[i + 1]
        if token in ("import", "require") and next_token == "(":
            if i + 3 < len(tokens) and tokens[i + 3] == ")":
                specifier = _relative_literal(tokens[i + 2])
            else:
                continue
        elif token == "require":
            continue
        elif token == "import" and next_token.startswith(("'", '"')):
            specifier = _relative_literal(next_token)
        else:
            start = i + 1
            if token == "export":
                if tokens[start] == "type":
                    start += 1
                if start >= len(tokens) or tokens[start] not in ("{", "*"):
                    continue
            specifier = _from_literal(tokens, start)
        if specifier:
            found.add(specifier)
    return found


def resolve_js_import(path: Path, specifier: str, files: Set[Path]) -> Set[Path]:
    """Resolve only indexed repository files; include ambiguous candidates.

    Relative paths are normalized lexically, not followed through symlinks.
    A known JS extension is an exact path; otherwise try common extensions
    and directory indexes without choosing potentially wrong bundler priority.
    """
    target = Path(os.path.normpath(path.parent / specifier))
    candidates = {target}
    if target.suffix.lower() not in JS_EXTENSIONS:
        for extension in JS_EXTENSIONS:
            candidates.add(Path(str(target) + extension))
            candidates.add(target / ("index" + extension))
    return (candidates & files) - {path}
