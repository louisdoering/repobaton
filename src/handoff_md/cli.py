"""The "handoff" command."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path

from . import __version__, document, git, render
from .errors import HandoffError

MAX_COMMITS_LIMIT = 1000


def _commit_count(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        number = 0
    if not 1 <= number <= MAX_COMMITS_LIMIT:
        raise argparse.ArgumentTypeError(
            f"must be a whole number from 1 to {MAX_COMMITS_LIMIT}, got {value!r}"
        )
    return number


def _output_path(value: str) -> str:
    if not value:
        raise argparse.ArgumentTypeError("must not be empty")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="handoff",
        description="Create or update HANDOFF.md from Git metadata.",
        allow_abbrev=False,
    )
    parser.add_argument(
        "--output",
        metavar="PATH",
        type=_output_path,
        default="HANDOFF.md",
        help="target file, relative to the repository root (default: %(default)s)",
    )
    parser.add_argument(
        "--max-commits",
        metavar="N",
        type=_commit_count,
        default=5,
        help="number of commits to list (default: %(default)s)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the resulting Markdown and write nothing",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    return parser


def _relative_to_root(target: Path, root: Path) -> str | None:
    """Return the target as Git would name it, or None if it is outside."""
    resolved = target.parent.resolve() / target.name
    try:
        return resolved.relative_to(root.resolve()).as_posix()
    except ValueError:
        return None


def run(args: argparse.Namespace) -> int:
    try:
        cwd = Path.cwd()
    except OSError:
        raise HandoffError("The current directory no longer exists.") from None

    root = git.find_root(cwd)
    target = root / args.output  # an absolute --output replaces the root
    previous = document.read_existing(target)

    head = git.read_head(root)
    # The handoff file must not report itself as a change.
    own_path = _relative_to_root(target, root)
    changes = [c for c in git.read_changes(root) if c.path != own_path]
    commits = (
        git.read_commits(root, args.max_commits) if head.short_hash else []
    )

    generated = render.render(head, changes, commits, datetime.now(timezone.utc))
    if previous is None:
        content = document.new_document(generated)
    else:
        content = document.replace_region(previous, generated)

    if args.dry_run:
        try:
            _write_stdout(content)
        except BrokenPipeError:
            return 1  # the reader stopped early, as in "... | head"
        except OSError as error:
            raise HandoffError(
                f"Could not write to standard output: {error}"
            ) from None
        return 0

    document.write_atomically(target, content, previous)
    action = "Created" if previous is None else "Updated"
    branch = head.branch or f"detached at {head.short_hash}"
    _say(f"{action} {os.fspath(target)}")
    _say(
        f"Branch: {branch} | Working tree: {render.summarize(changes)} | "
        f"Commits listed: {len(commits)}"
    )
    return 0


def _discard(stream) -> None:
    """Point a broken stream at the null device.

    Otherwise Python fails again when it flushes the stream on exit.
    """
    try:
        null = os.open(os.devnull, os.O_WRONLY)
        os.dup2(null, stream.fileno())
        os.close(null)
    except (OSError, ValueError):
        pass


def _write_stdout(data: bytes) -> None:
    if sys.stdout is None:  # Python sets this if the descriptor is closed
        raise OSError("it is closed")
    try:
        sys.stdout.flush()
        sys.stdout.buffer.write(data)
        sys.stdout.flush()
    except OSError:
        _discard(sys.stdout)
        raise


def _say(message: str, stream=None) -> None:
    """Print a message; a terminal or pipe problem must not fail the run."""
    stream = stream or sys.stdout
    if stream is None:
        return
    encoding = stream.encoding or "utf-8"
    safe = "\n".join(
        line if line.isprintable() else render.escape(line)
        for line in message.split("\n")
    )
    try:
        print(
            safe.encode(encoding, "replace").decode(encoding),
            file=stream,
            flush=True,
        )
    except OSError:
        _discard(stream)


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return run(args)
    except HandoffError as error:
        if sys.stderr is not None:  # never send errors to stdout instead
            _say(f"handoff: error: {error}", sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
