import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from testblast.cli import run

FILES = {
    "app/__init__.py": "",
    "app/core.py": "VALUE = 1\n",
    "app/service.py": "from app.core import VALUE\n",
    "app/cli.py": "from app.service import VALUE\n",
    "tests/test_core.py": "from app.core import VALUE\n",
    "tests/test_service.py": "from app.service import VALUE\n",
    "tests/test_cli.py": "from app.cli import VALUE\n",
    "tests/test_other.py": "import json\n",
    "README.md": "# demo\n",
    "pyproject.toml": "[project]\nname = 'demo'\n",
}
ALL_TESTS = [
    "tests/test_cli.py",
    "tests/test_core.py",
    "tests/test_other.py",
    "tests/test_service.py",
]


def git(root, *args):
    result = subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", *args],
        cwd=str(root),
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise AssertionError("git {} failed: {}".format(" ".join(args), result.stderr))


class CliTests(unittest.TestCase):
    def make_repo(self, files=None, base=True):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        merged = dict(FILES) if base else {}
        if files:
            merged.update(files)
        for rel, text in merged.items():
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        return root

    def run_cli(self, args, cwd, runner=None):
        out = io.BytesIO()
        err = io.StringIO()
        code = run(args, cwd=cwd, out=out, err=err, runner=runner)
        return code, out.getvalue().decode("utf-8"), err.getvalue()

    def test_explicit_files_human_output(self):
        root = self.make_repo()
        code, out, err = self.run_cli(["app/cli.py", "README.md"], root)
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertIn("Changed files: 2", out)
        self.assertIn("  README.md", out)
        self.assertIn("  app/cli.py", out)
        self.assertIn("Selected 1 of 4 tests:", out)
        self.assertIn("imports app.cli (changed)", out)
        self.assertIn("Ignored (docs or assets): README.md", out)
        self.assertIn(
            "Not selected: tests/test_core.py, tests/test_other.py, tests/test_service.py",
            out,
        )
        self.assertIn("Run:\n  python -m pytest tests/test_cli.py", out)

    def test_explicit_paths_with_spaces_and_unicode_are_preserved(self):
        root = self.make_repo(
            {
                "mi carpeta/app.py": "VALUE = 2\n",
                "notas/guía.md": "# guía\n",
            }
        )
        code, out, err = self.run_cli(
            ["mi carpeta/app.py", "notas/guía.md"], root
        )
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertIn("  mi carpeta/app.py", out)
        self.assertIn("  notas/guía.md", out)

    def test_run_command_quotes_selected_test_path_with_space(self):
        root = self.make_repo(
            {"tests/test_selected file.py": "from app.core import VALUE\n"}
        )
        code, out, err = self.run_cli(["app/core.py"], root)
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertIn("tests/test_selected file.py", out)
        self.assertIn('"tests/test_selected file.py"', out)

    def test_json_output(self):
        root = self.make_repo()
        code, out, err = self.run_cli(["--json", "app/cli.py"], root)
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        payload = json.loads(out)
        self.assertEqual(payload["changed"], ["app/cli.py"])
        self.assertEqual(payload["tests_total"], 4)
        self.assertEqual(payload["selected"], ["tests/test_cli.py"])
        self.assertEqual(
            payload["reasons"], {"tests/test_cli.py": ["imports app.cli (changed)"]}
        )
        self.assertFalse(payload["fallback"])
        self.assertEqual(
            payload["command"], ["python", "-m", "pytest", "tests/test_cli.py"]
        )

    def test_no_tests_affected(self):
        root = self.make_repo()
        code, out, err = self.run_cli(["README.md"], root)
        self.assertEqual(code, 0)
        self.assertIn("No tests are affected by these changes.", out)
        self.assertNotIn("Run:", out)
        code, out, err = self.run_cli(["--json", "README.md"], root)
        payload = json.loads(out)
        self.assertEqual(payload["selected"], [])
        self.assertEqual(payload["command"], [])

    def test_fallback_output(self):
        root = self.make_repo()
        code, out, err = self.run_cli(["pyproject.toml"], root)
        self.assertEqual(code, 0)
        self.assertIn("Selected all 4 tests (fallback):", out)
        self.assertIn("test configuration changed: pyproject.toml", out)
        self.assertNotIn("Not selected:", out)
        self.assertIn(
            "Run:\n  python -m pytest tests/test_cli.py tests/test_core.py "
            "tests/test_other.py tests/test_service.py",
            out,
        )

    def test_allow_unmapped_flag(self):
        root = self.make_repo({"scripts/deploy.py": "print('deploy')\n"})
        code, out, err = self.run_cli(["scripts/deploy.py"], root)
        self.assertEqual(code, 0)
        self.assertIn("(fallback)", out)
        self.assertIn("no test mapped to: scripts/deploy.py", out)
        code, out, err = self.run_cli(
            ["--allow-unmapped", "scripts/deploy.py"], root
        )
        self.assertEqual(code, 0)
        self.assertIn("No tests are affected by these changes.", out)
        self.assertIn("Unmapped source files: scripts/deploy.py", out)

    def test_list_all(self):
        root = self.make_repo()
        code, out, err = self.run_cli(["--list-all"], root)
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), ALL_TESTS)

    def test_missing_file_is_an_error(self):
        root = self.make_repo()
        code, out, err = self.run_cli(["nope.py"], root)
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("testblast: error: nope.py: no such file", err)

    def test_path_outside_root_is_an_error(self):
        root = self.make_repo()
        outside = root.parent / "outside.py"
        code, out, err = self.run_cli([str(outside)], root)
        self.assertEqual(code, 2)
        self.assertIn("path is outside", err)

    def test_unknown_option_is_an_error(self):
        root = self.make_repo()
        code, out, err = self.run_cli(["--nope"], root)
        self.assertEqual(code, 2)
        self.assertTrue(err.startswith("testblast: error:"))

    def test_version_exits_zero(self):
        root = self.make_repo()
        with self.assertRaises(SystemExit) as ctx:
            run(["--version"], cwd=root, out=io.BytesIO(), err=io.StringIO())
        self.assertEqual(ctx.exception.code, 0)

    def test_run_calls_runner_and_returns_its_code(self):
        root = self.make_repo()
        calls = []

        def fake_runner(argv, cwd):
            calls.append((list(argv), Path(cwd)))
            return 3

        code, out, err = self.run_cli(["--run", "app/cli.py"], root, runner=fake_runner)
        self.assertEqual(code, 3)
        self.assertEqual(
            calls,
            [([sys.executable, "-m", "pytest", "tests/test_cli.py"], root)],
        )
        self.assertIn("Running: python -m pytest tests/test_cli.py", out)

    def test_run_without_selected_tests_does_not_call_runner(self):
        root = self.make_repo()

        def fail_runner(argv, cwd):
            raise AssertionError("runner must not be called")

        code, out, err = self.run_cli(["--run", "README.md"], root, runner=fail_runner)
        self.assertEqual(code, 0)
        self.assertNotIn("Running:", out)

    def test_json_with_run_keeps_stdout_machine_readable(self):
        root = self.make_repo()
        code, out, err = self.run_cli(
            ["--json", "--run", "app/cli.py"], root, runner=lambda argv, cwd: 0
        )
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["selected"], ["tests/test_cli.py"])
        self.assertIn("Running: python -m pytest tests/test_cli.py", err)

    def test_not_a_git_repository(self):
        root = self.make_repo()
        code, out, err = self.run_cli([], root)
        self.assertEqual(code, 2)
        self.assertIn("not inside a git repository", err)

    @unittest.skipUnless(shutil.which("git"), "git is required")
    def test_git_mode_selects_tests_for_branch(self):
        root = self.make_repo()
        git(root, "init", "-q")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "init")
        git(root, "branch", "-M", "main")
        git(root, "checkout", "-q", "-b", "feature")
        (root / "app" / "cli.py").write_text("from app.service import VALUE\n# tweak\n", encoding="utf-8")
        git(root, "add", "app/cli.py")
        git(root, "commit", "-q", "-m", "tweak cli")
        code, out, err = self.run_cli(["--base", "main"], root)
        self.assertEqual(code, 0)
        self.assertIn("Selected 1 of 4 tests:", out)
        self.assertIn("imports app.cli (changed)", out)
        code, out, err = self.run_cli(["--base", "main", "--json"], root)
        payload = json.loads(out)
        self.assertEqual(payload["selected"], ["tests/test_cli.py"])

    @unittest.skipUnless(shutil.which("git"), "git is required")
    def test_git_mode_default_base(self):
        root = self.make_repo()
        git(root, "init", "-q")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "init")
        git(root, "branch", "-M", "main")
        git(root, "checkout", "-q", "-b", "feature")
        (root / "app" / "core.py").write_text("VALUE = 2\n", encoding="utf-8")
        code, out, err = self.run_cli([], root)
        self.assertEqual(code, 0)
        self.assertIn("Selected 3 of 4 tests:", out)


if __name__ == "__main__":
    unittest.main()
