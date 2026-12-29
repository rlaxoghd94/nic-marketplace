"""What health.py and the other health_*.py modules share: errors, git, files. It imports none of them.
Standard library only.
"""
import hashlib
import os
import re
import stat
import subprocess
import tempfile


class HealthError(Exception):
    """What the user asked for cannot be done; main prints the message and exits 1."""


class ResultError(HealthError):
    """The reviewer's result breaks the format. `what` is the STR key of the reason, `detail` the text at fault."""

    def __init__(self, what, detail=""):
        super().__init__(what, detail)
        self.what, self.detail = what, detail


class Count(int):
    """A number in a text: `{n} file{n:s}` is "1 file" and "2 files", `branch{n:es}` the same with "es"."""

    def __format__(self, spec):
        return ("" if self == 1 else spec) if spec in ("s", "es") else super().__format__(spec)


def say(template, **values):
    """A STR template with its values."""
    return template.format(**{key: Count(v) if type(v) is int else v for key, v in values.items()})


def git(top, *args, stdin=None):
    # as bytes, since text mode would turn a carriage return in the name of a file into a line feed
    out = subprocess.run(["git", "-C", top] + list(args), input=None if stdin is None else stdin.encode(),
                         capture_output=True)
    if out.returncode:
        raise HealthError(out.stderr.decode(errors="replace").strip() or "git %s failed" % " ".join(args))
    return out.stdout.decode(errors="replace").rstrip("\n")


def is_scratch(home):
    """Whether `home` is a folder given with `--dir` rather than a factory home."""
    return not os.path.isdir(os.path.join(home, ".the-factory"))


def repo_path(top, printed):
    """`printed` relative to `top`, or None when it names no file inside the repository."""
    top = os.path.realpath(top)
    try:
        path = os.path.realpath(os.path.join(top, printed))
    except (ValueError, TypeError):  # a NUL byte, or not a string
        return None
    if not path.startswith(top + os.sep) or not os.path.isfile(path):
        return None
    return os.path.relpath(path, top)


def nul_list(output):
    return [entry for entry in output.split("\0") if entry]


def listed_files(top):
    """The tracked and new files that are there; a symbolic link counts, a submodule does not."""
    listed = dict.fromkeys(nul_list(git(top, "ls-files", "--cached", "--others", "--exclude-standard", "-z")))
    full = {path: os.path.join(top, path) for path in listed}
    return [path for path in listed if os.path.isfile(full[path]) or os.path.islink(full[path])]


def submodules(top):
    """The folders that hold a repository of their own; none of their files is in `listed_files`."""
    return [entry.split("\t", 1)[1] for entry in nul_list(git(top, "ls-files", "--stage", "-z"))
            if entry.startswith("160000 ")]


def pipe_rows(text):
    """The cells of every table row in `text`, rule rows left out. `\\|` stays in its cell and becomes `|`."""
    rows = []
    for line in text.split("\n"):
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = re.split(r"(?<!\\)\|", line[1:])
        if len(cells) > 1 and not cells[-1]:
            cells.pop()
        cells = [c.strip().replace("\\|", "|") for c in cells]
        if not all(re.fullmatch(r":?-{3,}:?", c) for c in cells):
            rows.append(cells)
    return rows


def read_lines(top, path):
    """The file's lines as bytes, split where git splits them; none when it cannot be read."""
    try:
        with open(os.path.join(top, path), "rb") as f:
            return f.readlines()
    except OSError:
        return []


def file_hash(path):
    """The content hash of a regular file, else None."""
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return None
        with open(path, "rb") as f:
            return hashlib.sha1(f.read()).hexdigest()
    except OSError:
        return None


def write_atomic(path, text):
    """Swap a file holding `text` in whole; an existing file keeps its permissions."""
    mode = os.stat(path).st_mode & 0o777 if os.path.exists(path) else 0o644
    prefix = ".%s." % os.path.splitext(os.path.basename(path))[0]
    fd, tmp = tempfile.mkstemp(prefix=prefix, dir=os.path.dirname(path) or ".")
    try:
        with open(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
