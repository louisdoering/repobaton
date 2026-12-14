# handoff-md

`handoff` creates or updates a readable `HANDOFF.md` in your Git project, so
that you, a colleague or any AI coding tool can pick up the work later.

The file holds a generated summary (branch, working tree status, changed file
paths, recent commits) and sections for your own notes (goal, next step,
constraints).

## What it does not do

- It is not an AI agent and calls no AI, cloud service or network.
- It has no runtime dependencies beyond Python and Git.
- It does not copy diffs or file contents.
- It does not write your goal or next step for you.
- It never commits, stages or deletes anything in your repository.

## Requirements

- Python 3.10 or newer
- A recent Git on your `PATH` (tested with 2.43)

## Installation

From a cloned or unpacked copy of this repository:

```sh
python3 -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
python -m pip install .
handoff --version
```

Installing builds the package with `setuptools` (77 or newer), which pip
normally downloads for that step. The installed tool itself never needs a
network connection.

To have `handoff` available in every project without activating a virtual
environment, you can use [pipx](https://pipx.pypa.io/): `pipx install .`

## Usage

Run it anywhere inside a Git repository:

```sh
cd my-project
handoff
```

| Option | Meaning |
| --- | --- |
| `--output PATH` | Target file. Relative paths start at the repository root. Default: `HANDOFF.md`. |
| `--max-commits N` | Number of commits to list, 1 to 1000. Default: 5. |
| `--dry-run` | Print the resulting file to stdout and write nothing. |
| `--version` | Show the installed version. |
| `-h`, `--help` | Show help. |

```sh
handoff --output docs/HANDOFF.md   # the docs/ directory must already exist
handoff --max-commits 10
handoff --dry-run
handoff --version
```

Exit codes: `0` success, `1` error (for example not a Git repository, or
invalid markers), `2` invalid arguments, `130` interrupted.

## Markers and your notes

The generated part sits between two marker lines:

```markdown
<!-- handoff-md:generated:start -->
...
<!-- handoff-md:generated:end -->
```

Later runs replace only what is between them. Everything else is kept byte for
byte, including your notes, line endings and encoding.

Nothing is written if an existing target has no markers, if a marker is missing
or duplicated, or if the markers are in the wrong order. A marker counts only
when it is alone on its line, so also avoid putting an exact marker line inside
a code block in your notes.

Writes go to a temporary file in the same directory, which then replaces the
target. Symbolic links and read-only targets are refused.

Notes on the summary:

- The target file itself is left out of the status, so that a fresh
  `HANDOFF.md` does not make a clean tree look changed.
- A file with both staged and unstaged changes counts in both numbers.
- Merge conflicts are counted separately.
- The timestamp is in UTC.
- Special characters in paths and subjects are escaped (for example `\n`, and
  `\\` for a backslash).

## Privacy

`handoff` itself opens only one file: the target, to keep your notes. It gets
everything else from these Git commands: `rev-parse`, `symbolic-ref`, `status`
and `log`. Git reads working files internally to find out whether they changed,
but their contents never reach `handoff` or the output.

**File paths, the branch name and commit subjects are copied into the file.**
They can contain sensitive information, such as a customer name or a token
pasted into a commit message. Review `HANDOFF.md` before you share or commit it.

## Tests

No installation or extra packages needed:

```sh
python -m unittest discover -s tests -v
```

The tests use temporary repositories and ignore your Git configuration.

## Known limitations

- Developed and tested on Linux. Windows and macOS are untested.
- `git status` can run filter programs (such as Git LFS) that are configured in
  your Git configuration **or in the project's `.git/config`**. `handoff` does
  not prevent this. Do not run it, or `git status`, in a repository folder from
  a source you do not trust, such as a downloaded archive.
- In partial clones, preventing on-demand downloads depends on a Git version
  that supports `GIT_NO_LAZY_FETCH`.
- Untracked files are listed one by one, so a large directory that is not in
  `.gitignore` produces a long list.
- Changes inside a submodule are shown only as a change of the submodule.
- There is no locking. An edit saved in the split second during replacement
  can be lost.
- Replacing the file breaks hard links to it.

## Reporting problems

Open an issue in the repository you got this project from. Include your
operating system, the output of `python --version`, `git --version` and
`handoff --version`, the command you ran and the error message. Remove private
paths and names first.

## License

MIT, see [LICENSE](LICENSE).
