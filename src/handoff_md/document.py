"""Merge the generated region into HANDOFF.md and write it safely.

Everything works on bytes so that manual notes survive exactly, whatever their
encoding or line endings.
"""

from __future__ import annotations

import os
import stat
import tempfile
from pathlib import Path

from .errors import HandoffError

START_MARKER = b"<!-- handoff-md:generated:start -->"
END_MARKER = b"<!-- handoff-md:generated:end -->"
_BOM = b"\xef\xbb\xbf"

_NOTES = """\
## Goal

<!-- Describe what you are trying to accomplish. -->

## Next step

<!-- Write the next concrete action. -->

## Notes and constraints

<!-- Add decisions, constraints, or useful context. -->
"""


def new_document(generated: str) -> bytes:
    return b"".join(
        (
            b"# Handoff\n\n",
            START_MARKER + b"\n",
            generated.encode("utf-8"),
            END_MARKER + b"\n\n",
            _NOTES.encode("utf-8"),
        )
    )


def replace_region(existing: bytes, generated: str) -> bytes:
    """Replace what is between the markers; keep every other byte.

    A marker only counts when it is alone on its line.
    """
    starts: list[tuple[int, int, bytes]] = []
    ends: list[int] = []
    offset = 0
    for line in existing.splitlines(keepends=True):
        content = line.rstrip(b"\r\n")
        newline = line[len(content) :]
        if offset == 0:
            content = content.removeprefix(_BOM)
        if content == START_MARKER:
            starts.append((offset, offset + len(line), newline))
        elif content == END_MARKER:
            ends.append(offset)
        offset += len(line)

    if not starts or not ends:
        missing = "start and end markers are" if not (starts or ends) else (
            "start marker is" if not starts else "end marker is"
        )
        raise _marker_error(f"the {missing} missing")
    if len(starts) > 1 or len(ends) > 1:
        raise _marker_error("a marker appears more than once")
    _, region_start, newline = starts[0]
    if ends[0] < region_start:
        raise _marker_error("the end marker comes before the start marker")

    block = generated.encode("utf-8").replace(b"\n", newline or b"\n")
    return existing[:region_start] + block + existing[ends[0] :]


def _marker_error(problem: str) -> HandoffError:
    return HandoffError(
        f"Refusing to change the file: {problem}. Each of these must appear "
        f"exactly once, on its own line, in this order: "
        f"{START_MARKER.decode()} and {END_MARKER.decode()}. "
        "Fix the file, move it away, or choose another path with --output."
    )


def read_existing(path: Path) -> bytes | None:
    """Return the file content, or None if the file does not exist yet."""
    try:
        info = os.lstat(path)
        if stat.S_ISLNK(info.st_mode):
            raise HandoffError(
                "The target is a symbolic link. Point --output at a regular file."
            )
        if not stat.S_ISREG(info.st_mode):
            raise HandoffError("The target exists but is not a regular file.")
        return path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as error:
        raise HandoffError(f"Could not read the target file: {error}") from None


def write_atomically(path: Path, content: bytes, previous: bytes | None) -> None:
    """Write through a temporary file in the same directory.

    "previous" is what read_existing() returned. If the file changed since then,
    nothing is written.
    """
    if not path.parent.is_dir():
        raise HandoffError(
            "The target directory does not exist. Create it first."
        )
    temporary: str | None = None
    try:
        if previous is None:
            umask = os.umask(0)
            os.umask(umask)
            mode = 0o666 & ~umask
        else:
            mode = stat.S_IMODE(os.stat(path).st_mode)
            if not os.access(path, os.W_OK):
                raise HandoffError(
                    "The target file is read-only. Allow writing and retry."
                )
        descriptor, temporary = tempfile.mkstemp(
            dir=path.parent, prefix=".handoff-", suffix=".tmp"
        )
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, mode)
        if read_existing(path) != previous:
            raise HandoffError(
                "The target file changed while handoff was running. Run it again."
            )
        os.replace(temporary, path)
        temporary = None
    except OSError as error:
        raise HandoffError(
            f"Could not write the target file: {error}. "
            "Check the permissions and free space; the old file was kept."
        ) from None
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except OSError:
                pass
