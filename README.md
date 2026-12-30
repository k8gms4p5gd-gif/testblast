# testblast

[![CI](https://github.com/k8gms4p5gd-gif/testblast/actions/workflows/ci.yml/badge.svg)](https://github.com/k8gms4p5gd-gif/testblast/actions/workflows/ci.yml)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue.svg)](https://www.python.org/)
[![Zero dependencies](https://img.shields.io/badge/dependencies-0-brightgreen.svg)](#how-it-decides)

**See which tests your change can break, before you run the whole suite.**

`testblast` reads your git diff, follows static Python and JavaScript/TypeScript
import graphs to the tests that use changed files, matches non-Python tests
by name as well, and prints the short list of tests worth running plus a
ready Python command. No cache. No coverage data. No previous run. No dependencies.

```console
$ testblast testblast/importer.py LICENSE
Changed files: 2
  LICENSE
  testblast/importer.py

Selected 4 of 5 tests:
  tests/test_cli.py       imports testblast.cli -> testblast.graph -> testblast.importer (changed)
  tests/test_graph.py     imports testblast.graph -> testblast.importer (changed)
  tests/test_importer.py  imports testblast.importer (changed)
  tests/test_js_graph.py  imports testblast.graph -> testblast.importer (changed)

Ignored (docs or assets): LICENSE

Not selected: tests/test_gitinfo.py

Run:
  python -m pytest tests/test_cli.py tests/test_graph.py tests/test_importer.py tests/test_js_graph.py
```

That output is real: it is what `testblast` prints on its own repository.
Changing `importer.py` selects the four test files that import it, directly
or through `graph.py` and `cli.py`, and skips the one that does not.

## Why

Most pull requests touch a small part of a codebase, but CI runs every test
every time. Smart test selection usually needs coverage data from a previous
run, a cache, or an external service. `testblast` needs none of that:

- It works on the first checkout, on any branch, in any CI job.
- It explains every selection with the import chain that caused it.
- When it cannot tell which tests a change affects, it runs **all** of them
  and says why, instead of silently skipping tests.
- It is one small Python package with zero dependencies and no telemetry.

## Who this is for

- **Repository owners and maintainers** who want faster pull request checks,
  cheaper CI minutes, and a clear reason for every test that ran.
- **Contributors** who want to run only the relevant tests before pushing.
- **Reviewers and maintainers on call** who need to see the impact of a diff
  at a glance.
- **CI owners** who want a deterministic list of test files they can pass to
  any runner, as text or JSON.
- **Problem solvers** who like small tools that do one job and do it in the
  open.

## Install

```console
pip install git+https://github.com/k8gms4p5gd-gif/testblast
```

Requirements: Python 3.9 or newer. `git` is needed only for the branch-diff
mode; explicit-file mode needs no git at all.

## Usage

```console
testblast                         # tests affected by this branch vs origin/main
testblast --base origin/dev       # compare against another ref
testblast app/core.py README.md   # explicit files, current directory is the root
testblast --json                  # machine-readable output
testblast --run                   # run the selected tests with python -m pytest
testblast --list-all              # print every detected test file
testblast --allow-unmapped        # never fall back to the full suite
```

Every command is a dry run unless you pass `--run`. Exit codes:

| Code | Meaning |
| ---- | ------- |
| 0 | Analysis finished (or selected tests passed with `--run`). |
| 1 | Selected tests failed with `--run`. |
| 2 | Error: not a repository, no tests found, bad path, bad option. |

Without file arguments, `testblast` finds the git repository root and
compares your branch with the first ref that exists among `origin/main`,
`origin/master`, `main`, and `master`. The comparison includes commits since
the merge base, staged and unstaged edits, deletions, and untracked files.

With file arguments, the current directory is the project root and git is not
used. That mode is handy in CI jobs that already have a custom list of changed
files.

## How it decides

1. **Python files go through the import graph.** Every `.py` file is parsed
   with `ast` (nothing is imported or executed). Absolute imports, relative
   imports, and `from pkg import name` forms are resolved against the files
   that actually exist, including `src/` layouts. A changed module selects
   every test that imports it directly or through other modules, and the
   full chain is printed:

   ```text
   tests/test_cli.py  imports testblast.cli -> testblast.graph -> testblast.importer (changed)
   ```

2. **A changed test file selects itself.** `tests/test_cli.py` is always in
   the list when it changed.

3. **JavaScript and TypeScript also use a lightweight import graph.** Literal
   relative imports, re-exports, `require()` and `import()` connect
   `.js`, `.jsx`, `.ts`, `.tsx`, `.mjs` and `.cjs` files. Extensionless
   specifiers and directory indexes are resolved against existing files;
   ambiguous candidates are kept conservatively. Chains are shown in the
   same reasons as Python. Name matching is retained for non-Python files.
   A changed `web/button.ts` selects
   `web/button.test.ts`, `pkg/server.go` selects `pkg/server_test.go`, and
   `src/User.java` selects `src/UserTest.java`, as long as the file looks like
   a test by name or lives in a `tests`, `test`, `__tests__`, `spec`, or
   `specs` directory.

4. **Test configuration selects everything.** A changed `conftest.py`,
   `pyproject.toml`, `setup.cfg`, `tox.ini`, `pytest.ini`, `requirements*.txt`,
   `package.json`, `go.mod`, `Cargo.toml`, `Makefile`, `Dockerfile`, or
   `.github/workflows/*` file can change how every test runs, so all tests are
   selected and the reason is shown.

5. **Docs and assets are ignored.** Markdown, reStructuredText, plain text,
   images, media, archives, lock files, and files named like `README*`,
   `LICENSE*`, or `CHANGELOG*` do not select any test.

6. **Unmapped source files trigger the safety net.** If a changed source file
   is not ignored and no test maps to it (a new module nobody imports yet, a
   deleted file, a dynamic import, an unknown extension), `testblast` runs
   every test and prints `no test mapped to: <file>`. Pass `--allow-unmapped`
   to skip the fallback when you trust the shorter list.

7. **Nothing is cached and nothing is sent anywhere.** No state is written,
   no network is used, and the same inputs always give the same output.

Skipped directories such as `.venv`, `venv`, `node_modules`, `__pycache__`,
`build`, `dist`, `target`, `vendor`, and `*.egg-info` are never scanned.

## Use in CI

```yaml
- name: Tests that matter for this change
  run: |
    python -m pip install . pytest
    testblast --base origin/${{ github.base_ref }} --run
```

Or keep your own runner and consume the list:

```console
testblast --base origin/main --json > tests.json
```

The JSON document contains `changed`, `tests_total`, `selected`, `reasons`,
`skipped`, `unmapped`, `ignored`, `fallback`, `fallback_reasons`, and
`command`.

## Use as a library

```python
from testblast import analyze

result = analyze(".", ["app/core.py"])
print(result.selected)   # ['tests/test_cli.py', 'tests/test_core.py', ...]
print(result.reasons)    # {'tests/test_cli.py': ['imports app.cli -> app.core (changed)']}
print(result.fallback)   # False
```

`analyze(root, changed_files, allow_unmapped=False)` accepts paths relative to
`root` or absolute paths inside it, and raises `testblast.AnalysisError` when
there are no tests or a path is outside the root.

## Limits, stated plainly

- The Python graph is static. Dynamic imports (`importlib.import_module`,
  `__import__`, plugin loaders) are invisible to it. The `unmapped` fallback
  protects you when the changed file has no mapped test at all, but it cannot
  see a missing edge in a file that other tests do import. Keep a full test
  run on your main branch or nightly job.
- The JavaScript/TypeScript graph is a lightweight static scanner, not a
  parser or a bundler resolver. It skips bare packages, escaped specifiers,
  template literals, path aliases and non-literal dynamic imports; syntax
  such as regex literals, JSX text and nested templates can obscure edges.
  It does not implement package exports or TypeScript path rewriting.
  The same unmapped fallback and regular full-suite recommendation apply.
  Use the selected paths or JSON with your JS/TS test runner; the built-in
  run command remains pytest-only.
- Other languages (including Go and Rust) match tests by file name only.
- Coupling through subprocess calls, HTTP, databases, or shared data files is
  not tracked.
- `testblast` selects test files, not individual test functions. pytest
  collects each selected file on its own, so names must be importable in the
  usual way.

## Contributing

```console
git clone https://github.com/k8gms4p5gd-gif/testblast
cd testblast
python -m unittest discover -s tests -v
```

Issues labelled `good first issue` are small and well defined. Pull requests
are welcome with tests that cover the change. Please keep the runtime free of
third-party dependencies. For behaviour changes, a short note in this README
is part of the change.

## License

MIT. See [LICENSE](LICENSE).

## Spread the word

If `testblast` saves you time, star the repository and send it to the person
whose CI takes twenty minutes to run three tests. Real usage, bug reports, and
honest feedback are what make a tool like this better.
