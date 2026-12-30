import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from testblast.gitinfo import GitError, changed_files_from_git, find_repo_root

GIT = shutil.which("git")


def git(root, *args):
    result = subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", *args],
        cwd=str(root),
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise AssertionError("git {} failed: {}".format(" ".join(args), result.stderr))
    return result.stdout


@unittest.skipUnless(GIT, "git is required")
class GitInfoTests(unittest.TestCase):
    def make_repo(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        (root / "app.py").write_text("a = 1\n", encoding="utf-8")
        (root / "tests").mkdir()
        (root / "tests" / "test_app.py").write_text(
            "from app import a\n", encoding="utf-8"
        )
        git(root, "init", "-q")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "init")
        git(root, "branch", "-M", "main")
        return root

    def test_not_a_repository_raises(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with self.assertRaises(GitError):
            find_repo_root(Path(tmp.name))

    def test_find_repo_root_from_subdirectory(self):
        root = self.make_repo()
        self.assertEqual(find_repo_root(root / "tests"), root)

    def test_clean_repo_has_no_changes(self):
        root = self.make_repo()
        self.assertEqual(changed_files_from_git(root, base="main"), [])

    def test_committed_worktree_and_untracked_changes(self):
        root = self.make_repo()
        git(root, "checkout", "-q", "-b", "feature")
        (root / "app.py").write_text("a = 2\n", encoding="utf-8")
        git(root, "add", "app.py")
        git(root, "commit", "-q", "-m", "change app")
        (root / "tests" / "test_app.py").write_text(
            "from app import a\n\nassert a\n", encoding="utf-8"
        )
        (root / "notes.txt").write_text("todo\n", encoding="utf-8")
        changed = changed_files_from_git(root, base="main")
        self.assertEqual(changed, ["app.py", "notes.txt", "tests/test_app.py"])

    def test_committed_paths_with_spaces_and_unicode_are_reported(self):
        root = self.make_repo()
        git(root, "checkout", "-q", "-b", "feature")
        docs = root / "docs" / "guía de uso.md"
        source = root / "src" / "café.py"
        docs.parent.mkdir()
        source.parent.mkdir()
        docs.write_text("# guía\n", encoding="utf-8")
        source.write_text("VALUE = 2\n", encoding="utf-8")
        git(root, "add", "--", "docs/guía de uso.md", "src/café.py")
        git(root, "commit", "-q", "-m", "add unusual paths")
        changed = changed_files_from_git(root, base="main")
        self.assertEqual(changed, ["docs/guía de uso.md", "src/café.py"])

    def test_default_base_is_discovered(self):
        root = self.make_repo()
        git(root, "checkout", "-q", "-b", "feature")
        (root / "app.py").write_text("a = 3\n", encoding="utf-8")
        self.assertEqual(changed_files_from_git(root), ["app.py"])

    def test_unknown_base_raises(self):
        root = self.make_repo()
        with self.assertRaises(GitError) as ctx:
            changed_files_from_git(root, base="does-not-exist")
        self.assertIn("--base", str(ctx.exception))

    def test_deleted_file_is_listed(self):
        root = self.make_repo()
        (root / "app.py").unlink()
        self.assertEqual(changed_files_from_git(root, base="main"), ["app.py"])

    def test_repo_without_commits_raises(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        git(root, "init", "-q")
        with self.assertRaises(GitError):
            changed_files_from_git(root, base="main")


if __name__ == "__main__":
    unittest.main()
