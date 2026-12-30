"""Command line interface for testblast."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import BinaryIO, Callable, List, Optional, Sequence, TextIO, Tuple

from . import __version__
from .gitinfo import GitError, changed_files_from_git, find_repo_root
from .graph import Analysis, AnalysisError, analyze

PROG = "testblast"
Runner = Callable[[List[str], Path], int]


class UsageError(Exception):
    """Bad arguments or an environment the tool cannot use."""


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise UsageError(message)


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog=PROG,
        description=(
            "Select the tests your changes can break. Uses static Python and "
            "JavaScript/TypeScript import graphs plus name matching. No cache, "
            "no coverage data, no network."
        ),
        epilog=(
            "Exit codes: 0 when analysis succeeds (or selected tests pass "
            "with --run), 1 when --run tests fail, 2 on errors."
        ),
    )
    parser.add_argument(
        "files",
        nargs="*",
        metavar="FILE",
        help=(
            "Changed files to analyse, relative to the current directory. "
            "Without FILE, the branch diff against --base is used."
        ),
    )
    parser.add_argument(
        "--base",
        metavar="REF",
        help="Git ref to compare against (default: first of origin/main, origin/master, main, master).",
    )
    parser.add_argument(
        "--allow-unmapped",
        action="store_true",
        help="Do not fall back to all tests when a changed source file has no mapped test.",
    )
    parser.add_argument(
        "--json", action="store_true", help="Print a machine-readable JSON document."
    )
    parser.add_argument(
        "--run",
        action="store_true",
        help="Run the selected tests with python -m pytest and return its exit code.",
    )
    parser.add_argument(
        "--list-all", action="store_true", help="List every detected test file and exit."
    )
    parser.add_argument("--version", action="version", version=PROG + " " + __version__)
    return parser


def _emit(stream: BinaryIO, text: str) -> None:
    stream.write(text.encode("utf-8"))
    stream.flush()


def _quote_arg(value: str) -> str:
    return '"' + value + '"' if " " in value else value


def _preview(analysis: Analysis) -> str:
    return " ".join(
        _quote_arg(part) for part in ["python", "-m", "pytest", *analysis.selected]
    )


def _resolve_changes(
    args: argparse.Namespace, cwd: Path
) -> Tuple[Path, List[str]]:
    cwd = cwd.resolve()
    if args.files:
        changed: List[str] = []
        for item in args.files:
            candidate = Path(item)
            if not candidate.is_absolute():
                candidate = cwd / candidate
            try:
                resolved = candidate.resolve()
            except OSError:
                raise UsageError("{}: no such file".format(item)) from None
            try:
                rel = resolved.relative_to(cwd).as_posix()
            except ValueError:
                raise UsageError("{}: path is outside {}".format(item, cwd)) from None
            if not resolved.exists():
                raise UsageError("{}: no such file".format(item))
            changed.append(rel)
        return cwd, changed
    try:
        root = find_repo_root(cwd)
        return root, changed_files_from_git(root, base=args.base)
    except GitError as exc:
        raise UsageError(str(exc)) from None


def _render(analysis: Analysis) -> str:
    lines: List[str] = []
    if analysis.changed:
        lines.append("Changed files: {}".format(len(analysis.changed)))
        lines.extend("  " + rel for rel in analysis.changed)
    else:
        lines.append("Changed files: 0 (working tree matches the base)")
    lines.append("")
    if analysis.fallback:
        lines.append("Selected all {} tests (fallback):".format(len(analysis.tests)))
        for reason in analysis.fallback_reasons:
            lines.append("  reason: " + reason)
    elif analysis.selected:
        lines.append(
            "Selected {} of {} tests:".format(len(analysis.selected), len(analysis.tests))
        )
        width = max(len(test) for test in analysis.selected) + 2
        for test in analysis.selected:
            reasons = "; ".join(analysis.reasons.get(test, [])) or "selected"
            lines.append("  {:<{}}{}".format(test, width, reasons))
    else:
        lines.append("No tests are affected by these changes.")
    if analysis.ignored:
        lines.append("")
        lines.append("Ignored (docs or assets): " + ", ".join(analysis.ignored))
    if analysis.unmapped and not analysis.fallback:
        lines.append("")
        lines.append("Unmapped source files: " + ", ".join(analysis.unmapped))
    if analysis.skipped:
        lines.append("")
        lines.append("Not selected: " + ", ".join(analysis.skipped))
    if analysis.selected:
        lines.append("")
        lines.append("Run:")
        lines.append("  " + _preview(analysis))
    return "\n".join(lines) + "\n"


def _payload(analysis: Analysis) -> dict:
    return {
        "root": str(analysis.root),
        "changed": analysis.changed,
        "tests_total": len(analysis.tests),
        "selected": analysis.selected,
        "reasons": {test: analysis.reasons.get(test, []) for test in analysis.selected},
        "skipped": analysis.skipped,
        "unmapped": analysis.unmapped,
        "ignored": analysis.ignored,
        "fallback": analysis.fallback,
        "fallback_reasons": analysis.fallback_reasons,
        "command": ["python", "-m", "pytest", *analysis.selected]
        if analysis.selected
        else [],
    }


def _default_runner(argv: List[str], cwd: Path) -> int:
    return subprocess.call(argv, cwd=str(cwd))


def run(
    argv: Optional[Sequence[str]] = None,
    cwd: Optional[Path] = None,
    out: Optional[BinaryIO] = None,
    err: Optional[TextIO] = None,
    runner: Optional[Runner] = None,
) -> int:
    """Run the CLI and return the process exit code (never calls sys.exit)."""
    cwd_path = Path(cwd) if cwd is not None else Path(os.getcwd())
    out_stream = out if out is not None else sys.stdout.buffer
    err_stream = err if err is not None else sys.stderr
    parser = build_parser()
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
        if args.list_all:
            root, changed = cwd_path.resolve(), []
        else:
            root, changed = _resolve_changes(args, cwd_path)
        analysis = analyze(root, changed, allow_unmapped=args.allow_unmapped)
    except (UsageError, AnalysisError) as exc:
        err_stream.write("{}: error: {}\n".format(PROG, exc))
        return 2
    if args.list_all:
        if args.json:
            _emit(
                out_stream,
                json.dumps({"root": str(analysis.root), "tests": analysis.tests}, indent=2)
                + "\n",
            )
        else:
            _emit(out_stream, "".join(test + "\n" for test in analysis.tests))
        return 0
    if args.json:
        _emit(out_stream, json.dumps(_payload(analysis), indent=2) + "\n")
    else:
        _emit(out_stream, _render(analysis))
    if args.run and analysis.selected:
        exec_argv = [sys.executable, "-m", "pytest", *analysis.selected]
        preview = _preview(analysis)
        if args.json:
            err_stream.write("Running: {}\n".format(preview))
        else:
            _emit(out_stream, "\nRunning: {}\n".format(preview))
        if runner is None:
            if importlib.util.find_spec("pytest") is None:
                err_stream.write(
                    "{}: error: pytest is not installed; copy the Run command "
                    "and use your own test runner\n".format(PROG)
                )
                return 2
            return _default_runner(exec_argv, analysis.root)
        return runner(exec_argv, analysis.root)
    return 0


def main() -> int:
    """Console entry point."""
    return run()
