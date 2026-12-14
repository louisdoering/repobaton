"""Read-only access to the Git metadata that goes into HANDOFF.md."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .errors import HandoffError

# These would make Git look at a repository other than the one around the
# current directory (they are set inside Git hooks, for example).
_REDIRECTING_VARIABLES = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_COMMON_DIR",
    "GIT_INDEX_FILE",
)

_CONFLICT_CODES = {"DD", "AU", "UD", "UA", "DU", "AA", "UU"}


@dataclass(frozen=True)
class Change:
    code: str  # two-letter porcelain status, e.g. " M" or "??"
    path: str  # relative to the repository root, always with "/"
    original_path: str | None = None  # set for renames and copies

    @property
    def untracked(self) -> bool:
        return self.code == "??"

    @property
    def conflicted(self) -> bool:
        return self.code in _CONFLICT_CODES

    @property
    def staged(self) -> bool:
        return not (self.untracked or self.conflicted) and self.code[0] != " "

    @property
    def unstaged(self) -> bool:
        return not (self.untracked or self.conflicted) and self.code[1] != " "


@dataclass(frozen=True)
class Commit:
    short_hash: str
    date: str
    subject: str


@dataclass(frozen=True)
class Head:
    branch: str | None  # None means detached HEAD
    short_hash: str | None  # None means there are no commits yet


def _run(cwd: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in _REDIRECTING_VARIABLES
    }
    env["LC_ALL"] = "C"  # stable, parseable error messages
    env["GIT_NO_LAZY_FETCH"] = "1"  # no downloads in partial clones
    command = [
        "git",
        "--no-optional-locks",  # "status" must not rewrite the index
        "-c",
        "core.fsmonitor=false",  # do not start a configured monitor program
        *args,
    ]
    try:
        return subprocess.run(
            command, cwd=cwd, env=env, capture_output=True, check=False
        )
    except FileNotFoundError:
        raise HandoffError(
            "Git was not found. Install Git and make sure it is on your PATH."
        ) from None
    except OSError as error:
        raise HandoffError(f"Could not run Git: {error}") from None


def _failure(result: subprocess.CompletedProcess[bytes]) -> HandoffError:
    detail = result.stderr.decode("utf-8", "replace").strip()
    return HandoffError(f"Git command failed: {detail or result.returncode}")


def _output(cwd: Path, *args: str) -> bytes:
    result = _run(cwd, *args)
    if result.returncode != 0:
        raise _failure(result)
    return result.stdout


def _text(data: bytes) -> str:
    return data.decode("utf-8", "surrogateescape")


def find_root(start: Path) -> Path:
    result = _run(start, "rev-parse", "--show-toplevel")
    if result.returncode != 0:
        if b"not a git repository" in result.stderr:
            raise HandoffError(
                "Not inside a Git repository. Change into your project, "
                'or run "git init" first.'
            )
        raise _failure(result)
    # Remove only the line ending: a directory name may end in a space.
    return Path(os.fsdecode(result.stdout.removesuffix(b"\n").removesuffix(b"\r")))


def read_head(root: Path) -> Head:
    ref = _run(root, "symbolic-ref", "--quiet", "HEAD")
    if ref.returncode not in (0, 1):  # 1 means detached
        raise _failure(ref)
    branch = None
    if ref.returncode == 0:
        branch = _text(ref.stdout).rstrip("\r\n").removeprefix("refs/heads/")

    commit = _run(root, "rev-parse", "--verify", "--quiet", "--short", "HEAD")
    if commit.returncode not in (0, 1):  # 1 means no commits yet
        raise _failure(commit)
    short_hash = _text(commit.stdout).strip() or None
    return Head(branch, short_hash)


def read_changes(root: Path) -> list[Change]:
    data = _output(
        root, "status", "--porcelain=v1", "-z", "--untracked-files=all"
    )
    return parse_status(data)


def parse_status(data: bytes) -> list[Change]:
    """Parse "git status --porcelain=v1 -z" output."""
    fields = iter(data.split(b"\0"))
    changes = []
    for field in fields:
        if not field:
            continue
        code = field[:2].decode("ascii", "replace")
        original = None
        if "R" in code or "C" in code:
            original = _text(next(fields))  # the old path follows the new one
        changes.append(Change(code, _text(field[3:]), original))
    return changes


def read_commits(root: Path, limit: int) -> list[Commit]:
    """Return the newest commits. The repository must have at least one."""
    data = _output(
        root,
        "log",
        f"--max-count={limit}",
        "--no-show-signature",
        "--encoding=UTF-8",
        "--date=short",
        "-z",
        "--format=%h%x00%cd%x00%s",
        "HEAD",
        "--",
    )
    fields = data.split(b"\0")
    return [
        Commit(*(_text(part) for part in fields[i : i + 3]))
        for i in range(0, len(fields) - 2, 3)
    ]
