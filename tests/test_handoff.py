"""End-to-end and unit tests. Every test uses its own temporary repository."""

from __future__ import annotations

import ast
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

from handoff_md import __version__, cli, document, render
from handoff_md.errors import HandoffError

START = document.START_MARKER.decode()
END = document.END_MARKER.decode()


class RepoTestCase(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.repo = self.base / "repo"
        self.repo.mkdir()

        # Isolate Git from the user's configuration and repositories.
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(
            HOME=str(self.base),
            XDG_CONFIG_HOME=str(self.base),
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CEILING_DIRECTORIES=str(self.base),
            GIT_AUTHOR_NAME="Test",
            GIT_AUTHOR_EMAIL="test@example.invalid",
            GIT_COMMITTER_NAME="Test",
            GIT_COMMITTER_EMAIL="test@example.invalid",
            PYTHONPATH=str(SRC),
        )
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

        self.git("init", "--quiet")
        self.git("symbolic-ref", "HEAD", "refs/heads/main")

    def git(self, *args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=self.repo, check=True, capture_output=True
        ).stdout.decode()

    def write(self, name: str, content: str = "x\n") -> Path:
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode())
        return path

    def commit(self, message: str) -> None:
        self.git("add", "--all")
        self.git("commit", "--quiet", "--allow-empty", "-m", message)

    def handoff(self, *args: str, cwd: Path | None = None, **env: str):
        return subprocess.run(
            [sys.executable, "-m", "handoff_md", *args],
            cwd=cwd or self.repo,
            env={**os.environ, **env},
            capture_output=True,
            encoding="utf-8",
            check=False,
        )

    def ok(self, *args: str, **kwargs) -> str:
        result = self.handoff(*args, **kwargs)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def fails(self, *args: str, message: str, code: int = 1, **kwargs) -> None:
        result = self.handoff(*args, **kwargs)
        self.assertEqual(result.returncode, code, result.stderr)
        self.assertIn(message, result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    @property
    def target(self) -> Path:
        return self.repo / "HANDOFF.md"

    def text(self) -> str:
        return self.target.read_text(encoding="utf-8")


class CreationTests(RepoTestCase):
    def test_creates_new_file(self) -> None:
        self.commit("Initial commit")
        output = self.ok()
        self.assertIn("Created", output)
        text = self.text()
        for expected in (START, END, "## Goal", "## Next step",
                         "## Notes and constraints", "Branch: `main`",
                         "Working tree: clean", "`Initial commit`"):
            self.assertIn(expected, text)
        self.assertRegex(text, r"Last updated: \d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")

    def test_finds_root_from_subdirectory(self) -> None:
        self.commit("Initial commit")
        nested = self.repo / "a" / "b"
        nested.mkdir(parents=True)
        self.ok(cwd=nested)
        self.assertTrue(self.target.exists())
        self.assertFalse((nested / "HANDOFF.md").exists())

    def test_repository_without_commits(self) -> None:
        self.ok()
        self.assertIn("No commits yet.", self.text())

    def test_detached_head(self) -> None:
        self.commit("Initial commit")
        self.git("checkout", "--quiet", "--detach")
        short = self.git("rev-parse", "--short", "HEAD").strip()
        self.ok()
        self.assertIn(f"Branch: detached HEAD at `{short}`", self.text())

    def test_does_not_report_itself(self) -> None:
        self.commit("Initial commit")
        self.ok()
        self.ok()
        self.assertIn("Working tree: clean", self.text())


class StatusTests(RepoTestCase):
    def test_counts_and_paths(self) -> None:
        for name in ("modified", "staged", "gone", "removed", "old", "both"):
            self.write(name, f"{name}\n" * 5)
        self.commit("Add files")
        self.write("modified", "changed\n")
        self.write("staged", "changed\n")
        self.git("add", "staged")
        (self.repo / "gone").unlink()
        self.git("rm", "--quiet", "removed")
        self.git("mv", "old", "new")
        self.write("both", "one\n")
        self.git("add", "both")
        self.write("both", "two\n")
        self.write("dir/untracked")

        self.ok()
        text = self.text()
        self.assertIn("changed (4 staged, 3 unstaged, 1 untracked)", text)
        for line in (
            "- `modified` — unstaged: modified",
            "- `staged` — staged: modified",
            "- `gone` — unstaged: deleted",
            "- `removed` — staged: deleted",
            "- `new` (from `old`) — staged: renamed",
            "- `both` — staged: modified, unstaged: modified",
            "- `dir/untracked` — untracked",
        ):
            self.assertIn(line, text)

    def test_unusual_file_names(self) -> None:
        names = ["with space.txt", "ümlaut 🚀.txt", "back`tick"]
        if os.name == "posix":
            names += ["line\nbreak", f"{END}", 'quote"<b>']
        for name in names:
            # "/" in the marker would create directories, so replace it.
            self.write(name.replace("/", "_"))
        self.ok()
        text = self.text()
        self.assertIn("- `with space.txt` — untracked", text)
        self.assertIn("- `ümlaut 🚀.txt` — untracked", text)
        self.assertIn("- ``back`tick`` — untracked", text)
        if os.name == "posix":
            self.assertIn("- `line\\nbreak` — untracked", text)
        self.ok()  # names must not confuse the marker detection

    def test_marker_text_in_commit_subject_is_harmless(self) -> None:
        self.commit(END)
        self.ok()
        self.ok()
        self.assertEqual(self.text().count(f"\n{END}\n"), 1)

    def test_merge_conflict(self) -> None:
        self.write("file", "base\n")
        self.commit("base")
        self.git("checkout", "--quiet", "-b", "other")
        self.write("file", "other\n")
        self.commit("other")
        self.git("checkout", "--quiet", "main")
        self.write("file", "main\n")
        self.commit("main")
        with self.assertRaises(subprocess.CalledProcessError):
            self.git("merge", "other")
        self.ok()
        self.assertIn("1 conflicted", self.text())

    def test_max_commits(self) -> None:
        for number in range(7):
            self.commit(f"commit-{number}")
        self.ok()
        self.assertIn("`commit-2`", self.text())
        self.assertNotIn("`commit-1`", self.text())
        self.ok("--max-commits", "1")
        self.assertIn("`commit-6`", self.text())
        self.assertNotIn("`commit-5`", self.text())

    def test_file_contents_are_never_copied(self) -> None:
        self.write("secret.env", "TOKEN=do-not-copy\n")
        self.commit("Add settings")
        self.write("secret.env", "TOKEN=still-do-not-copy\n")
        self.ok()
        self.assertNotIn("do-not-copy", self.text())

    def test_git_index_is_not_rewritten(self) -> None:
        path = self.write("file")
        self.commit("Add file")
        os.utime(path, (1, 1))  # stale timestamp would trigger an index refresh
        index = self.repo / ".git" / "index"
        before = index.read_bytes()
        self.ok()
        self.assertEqual(index.read_bytes(), before)


class UpdateTests(RepoTestCase):
    def test_update_preserves_manual_sections_byte_for_byte(self) -> None:
        self.commit("first")
        before = b"\xef\xbb\xbfMy title\r\n\r\n" + document.START_MARKER + b"\r\n"
        after = document.END_MARKER + b"\r\n## Goal\r\nShip it \xff  \r\nno newline"
        self.target.write_bytes(before + b"old\r\n" + after)

        self.assertIn("Updated", self.ok())
        result = self.target.read_bytes()
        self.assertTrue(result.startswith(before))
        self.assertTrue(result.endswith(after))
        self.assertNotIn(b"old\r\n", result)
        self.assertIn(b"`first`\r\n", result)

    def test_second_run_replaces_generated_region(self) -> None:
        self.commit("first")
        self.ok()
        edited = self.text().replace(
            "<!-- Write the next concrete action. -->", "Fix the parser."
        )
        self.target.write_text(edited, encoding="utf-8")
        self.commit("second")
        self.ok()
        text = self.text()
        self.assertIn("`second`", text)
        self.assertEqual(text.split(END)[1], edited.split(END)[1])

    def test_file_without_markers_is_untouched(self) -> None:
        for content in (b"", b"# My own notes\n"):
            self.target.write_bytes(content)
            self.fails(message="markers are missing")
            self.assertEqual(self.target.read_bytes(), content)

    def test_broken_markers_are_untouched(self) -> None:
        cases = {
            f"{START}\n": "end marker is missing",
            f"{END}\n": "start marker is missing",
            f"{START}\n{START}\n{END}\n": "more than once",
            f"{START}\n{END}\n{END}\n": "more than once",
            f"{START}\n{END}\n{START}\n{END}\n": "more than once",
            f"{END}\n{START}\n": "comes before",
            f"text {START}\n{END} text\n": "markers are missing",
        }
        for content, message in cases.items():
            for args in ((), ("--dry-run",)):
                with self.subTest(content=content, args=args):
                    self.target.write_bytes(content.encode())
                    self.fails(*args, message=message)
                    self.assertEqual(self.target.read_bytes(), content.encode())

    def test_dry_run_changes_nothing(self) -> None:
        self.commit("first")
        output = self.ok("--dry-run")
        self.assertIn("## Repository state", output)
        self.assertFalse(self.target.exists())

        self.ok()
        before = self.target.read_bytes()
        self.commit("second")
        self.assertIn("`second`", self.ok("--dry-run"))
        self.assertEqual(self.target.read_bytes(), before)
        self.assertEqual(
            sorted(p.name for p in self.repo.iterdir()), [".git", "HANDOFF.md"]
        )

    def test_output_is_relative_to_root(self) -> None:
        nested = self.repo / "docs"
        nested.mkdir()
        self.ok("--output", "docs/notes.md", cwd=nested)
        self.assertTrue((nested / "notes.md").is_file())

    def test_absolute_output(self) -> None:
        outside = self.base / "outside.md"
        self.ok("--output", str(outside))
        self.assertTrue(outside.is_file())


class FailureTests(RepoTestCase):
    def test_invalid_max_commits(self) -> None:
        for value in ("0", "-1", "abc", "1.5", "1001"):
            with self.subTest(value=value):
                self.fails(f"--max-commits={value}", message="whole number", code=2)
        self.assertFalse(self.target.exists())

    def test_outside_repository(self) -> None:
        plain = self.base / "plain"
        plain.mkdir()
        self.fails(cwd=plain, message="Not inside a Git repository")
        self.assertEqual(list(plain.iterdir()), [])

    def test_git_not_installed(self) -> None:
        self.fails(message="Git was not found", PATH=str(self.base))
        self.assertFalse(self.target.exists())

    def test_git_failure(self) -> None:
        (self.repo / ".git" / "index").write_bytes(b"broken")
        self.fails(message="Git command failed")
        self.assertFalse(self.target.exists())

    def test_missing_target_directory(self) -> None:
        self.fails("--output", "no/such.md", message="does not exist")
        self.assertFalse((self.repo / "no").exists())

    def test_target_is_directory(self) -> None:
        self.target.mkdir()
        self.fails(message="not a regular file")

    @unittest.skipUnless(os.name == "posix", "needs symlinks")
    def test_symlink_is_refused(self) -> None:
        real = self.base / "real.md"
        real.write_bytes(f"{START}\n{END}\n".encode())
        self.target.symlink_to(real)
        self.fails(message="symbolic link")
        self.assertEqual(real.read_bytes(), f"{START}\n{END}\n".encode())

    def test_failed_replace_keeps_file_and_removes_temporary(self) -> None:
        self.ok()
        before = self.target.read_bytes()
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.repo)
        errors = StringIO()
        with (
            mock.patch.object(os, "replace", side_effect=OSError("disk full")),
            redirect_stderr(errors),
            redirect_stdout(StringIO()),
        ):
            self.assertEqual(cli.main([]), 1)
        self.assertIn("disk full", errors.getvalue())
        self.assertEqual(self.target.read_bytes(), before)
        self.assertEqual(list(self.repo.glob(".handoff-*")), [])

    def test_concurrent_edit_is_not_overwritten(self) -> None:
        self.target.write_bytes(b"newer content")
        with self.assertRaisesRegex(HandoffError, "changed while"):
            document.write_atomically(self.target, b"mine", b"older content")
        self.assertEqual(self.target.read_bytes(), b"newer content")
        self.assertEqual(list(self.repo.glob(".handoff-*")), [])

    @unittest.skipUnless(
        os.name == "posix" and os.geteuid() != 0, "root ignores permissions"
    )
    def test_read_only_directory(self) -> None:
        locked = self.repo / "locked"
        locked.mkdir()
        locked.chmod(0o500)
        self.addCleanup(locked.chmod, 0o700)
        self.fails("--output", "locked/x.md", message="Could not write")


class SafetyTests(RepoTestCase):
    def test_git_is_called_without_a_shell(self) -> None:
        real_run = subprocess.run
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.repo)
        with (
            mock.patch.object(subprocess, "run", wraps=real_run) as run,
            redirect_stdout(StringIO()),
        ):
            self.assertEqual(cli.main([]), 0)
        self.assertGreater(run.call_count, 0)
        for call in run.call_args_list:
            self.assertIsInstance(call.args[0], list)
            self.assertEqual(call.args[0][0], "git")
            self.assertNotIn("shell", call.kwargs)

    def test_source_has_no_other_process_or_network_access(self) -> None:
        banned = {"socket", "urllib", "http", "ssl", "ftplib", "smtplib"}
        for path in (SRC / "handoff_md").glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    names = [node.module or ""]
                else:
                    names = []
                for name in names:
                    self.assertNotIn(name.split(".")[0], banned, path.name)
                if isinstance(node, ast.keyword):
                    self.assertNotEqual(node.arg, "shell", path.name)
                if isinstance(node, ast.Attribute):
                    self.assertNotIn(node.attr, {"system", "popen", "Popen"})

    def test_version(self) -> None:
        self.assertEqual(self.ok("--version").strip(), f"handoff {__version__}")


@unittest.skipUnless(os.name == "posix", "needs POSIX pipes and descriptors")
class OutputFailureTests(RepoTestCase):
    def run_with_stdout(self, stdout, *args: str, close: bool = False):
        return subprocess.run(
            [sys.executable, "-m", "handoff_md", *args],
            cwd=self.repo,
            stdout=stdout,
            stderr=subprocess.PIPE,
            preexec_fn=(lambda: os.close(1)) if close else None,
            encoding="utf-8",
            check=False,
        )

    def broken_pipe(self, *args: str):
        read_end, write_end = os.pipe()
        os.close(read_end)
        try:
            return self.run_with_stdout(write_end, *args)
        finally:
            os.close(write_end)

    def test_dry_run_into_closed_pipe_is_quiet(self) -> None:
        result = self.broken_pipe("--dry-run")
        self.assertEqual((result.returncode, result.stderr), (1, ""))

    def test_written_file_counts_as_success_without_a_reader(self) -> None:
        result = self.broken_pipe()
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertTrue(self.target.is_file())

    @unittest.skipUnless(os.path.exists("/dev/full"), "needs /dev/full")
    def test_full_disk(self) -> None:
        with open("/dev/full", "wb") as full:
            dry = self.run_with_stdout(full, "--dry-run")
            real = self.run_with_stdout(full)
        self.assertEqual(dry.returncode, 1, dry.stderr)
        self.assertIn("Could not write to standard output", dry.stderr)
        self.assertNotIn("Traceback", dry.stderr)
        self.assertEqual((real.returncode, real.stderr), (0, ""))

    def test_closed_stdout(self) -> None:
        dry = self.run_with_stdout(None, "--dry-run", close=True)
        self.assertEqual(dry.returncode, 1, dry.stderr)
        self.assertIn("Could not write to standard output", dry.stderr)
        self.assertNotIn("Traceback", dry.stderr)
        real = self.run_with_stdout(None, close=True)
        self.assertEqual((real.returncode, real.stderr), (0, ""))
        self.assertTrue(self.target.is_file())


class RenderTests(unittest.TestCase):
    def test_escape_and_code_span(self) -> None:
        self.assertEqual(render.escape("a\x1b\u202e\udcff\\"), "a\\u001b\\u202e\\xff\\\\")
        self.assertEqual(render.code_span("`x`"), "`` `x` ``")
        self.assertEqual(render.code_span(""), "(empty)")


if __name__ == "__main__":
    unittest.main()
