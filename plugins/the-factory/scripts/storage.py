"""Where a repository is checked and where its run journal is kept. `target` sets both for the process: sources are
relative to the working directory, records to RECORDS."""

import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

import messages
from messages import say

RECORDS = None  # the absolute path of <home>/.the-factory/health/<repo>, set by `target`
VERSION = 2  # the check before this one wrote 1
RUN_ID = r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}"
GIT_LOCATION = {
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_COMMON_DIR",
    "GIT_INDEX_FILE",
    "GIT_PREFIX",
    "GIT_OBJECT_DIRECTORY",
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(value):
    if not isinstance(value, bytes):
        value = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(value).hexdigest()


def git(*args, check=True, stdin=None, cwd=None):
    # The folder decides the repository, not what a hook or a caller left in the environment.
    env = {k: v for k, v in os.environ.items() if k not in GIT_LOCATION}
    return subprocess.run(
        ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", *args],
        capture_output=True,
        input=stdin,
        check=check,
        cwd=cwd,
        env={**env, "LC_ALL": "C"},
    )


def git_path(top, *args):
    return os.path.realpath(os.fsdecode(git("rev-parse", "--path-format=absolute", *args, cwd=top).stdout[:-1]))


def common_dir(path):
    """The git directory shared by the worktrees of the repository at `path`, or None when there is none."""
    try:
        return git_path(path, "--git-common-dir")
    except (OSError, subprocess.CalledProcessError):
        return None


def has_profile(home):
    return os.path.isfile(os.path.join(home, ".the-factory", "PROJECT.md"))


def home_above(path):
    """`path` or its nearest ancestor with a PROJECT.md, else None."""
    return next((str(p) for p in [Path(path), *Path(path).parents] if has_profile(p)), None)


def marker_home(top):
    """The home named by the marker `init` leaves in the repository, or None."""
    try:
        with open(os.path.join(common_dir(top), "info", "the-factory-home"), encoding="utf-8") as f:
            home = f.read().strip()
    except OSError:
        return None
    return os.path.realpath(home) if os.path.isabs(home) and has_profile(home) else None


def find_home(top):
    """A linked worktree that carries its own copy of a tracked home gives way to the marker, so that every
    checkout writes the same records."""
    home = home_above(top)
    if home is None or (home == top and git_path(top, "--git-dir") != common_dir(top)):
        return marker_home(top) or home
    return home


def read_profile(home):
    return Path(home, ".the-factory", "PROJECT.md").read_text(encoding="utf-8", errors="replace")


def language(home):
    return "ko" if re.search(r"(?m)^language:[ \t]*ko\s*$", read_profile(home)) else "en"


def home():
    """The factory home of the records in use."""
    return RECORDS.parents[2]


def registered(home):
    """(name, common_dir of its path) of every row in the home's Repos table."""
    section = re.search(r"(?ms)^## (?:Repos|저장소)[ \t\r]*$(.*?)(?=^## |\Z)", read_profile(home))
    rows = []
    for line in section[1].splitlines() if section else []:
        cells = [c.strip().strip("`") for c in re.split(r"(?<!\\)\|", line.strip())[1:]]
        if len(cells) > 1 and not re.fullmatch(r":?-{3,}:?", cells[0]):
            rows.append((cells[0], cells[1].replace("\\|", "|")))
    return [(name, common_dir(os.path.join(home, os.path.expanduser(path)))) for name, path in rows[1:]]


def main_worktree(top):
    """The same folder for all worktrees of a repository; a submodule's is its own. Where git does not know it (a
    bare repository, a separate git directory) the git directory stands for it."""
    common = common_dir(top)
    found = git("--git-dir=" + common, "config", "core.worktree", check=False, cwd=top)
    if found.returncode == 0:
        return os.path.realpath(os.path.join(common, os.fsdecode(found.stdout[:-1])))
    return os.path.dirname(common) if os.path.basename(common) == ".git" else common


def records_name(home, top):
    """The row's name in the Repos table, else the main worktree's path from the home, or its folder name when the
    home is a worktree of the repository."""
    common, rows = common_dir(top), registered(home)
    name = next((name for name, its_common in rows if its_common == common), None)
    if name is None:
        taken = {name.replace("/", "-") for name, _ in rows}
        at_home = common_dir(home) if os.path.exists(os.path.join(home, ".git")) else None
        if at_home == common:
            name = os.path.basename(main_worktree(top))
        else:
            name = os.path.relpath(main_worktree(top), home)
            if at_home and at_home not in [its_common for _, its_common in rows]:
                taken.add(os.path.basename(main_worktree(home)))
        require(
            name.replace("/", "-") not in taken,
            say("name_taken", top=top, name=name),
        )
    name = name.replace("/", "-")
    require(
        name not in ("", ".", ".."),
        say("no_records_name", top=top),
    )
    return name


class NotARepository(ValueError):
    """`names`: the repositories whose records the home above the path has."""

    def __init__(self, path, names):
        super().__init__(say("not_a_repository", path=path))
        self.names = names


def locate(path):
    """(top of the repository at `path`, its records folder). Creates nothing. Until a home is found the messages
    are in English, since its language is not known."""
    path = os.path.abspath(path)
    folder = os.path.dirname(path) if os.path.isfile(path) else path
    found = git("rev-parse", "--show-toplevel", check=False, cwd=folder) if os.path.isdir(folder) else None
    if found and found.returncode == 0:
        top = os.path.realpath(os.fsdecode(found.stdout[:-1]))
        home = find_home(top)
    else:
        # A repository git refuses to read (its owner, a broken .git) must not pass for a plain folder.
        reason = found.stderr.decode(errors="replace").strip() if found else ""
        broken = any((p / ".git").exists() for p in [Path(folder), *Path(folder).parents])
        require(not found or ("not a git repository" in reason and not broken), f"Cannot read {path} with git: {reason}")
        top, home = None, home_above(folder)
    require(home, f"No factory home found for {path}. Run /the-factory:init first. Nothing was checked.")
    health = Path(home, ".the-factory", "health")
    messages.LANGUAGE = language(home)  # a home is found: what follows is said in its language
    if top is None:
        raise NotARepository(path, sorted(p.name for p in health.iterdir() if p.is_dir()) if health.is_dir() else [])
    records = health / records_name(home, top)
    real = records.resolve()
    require(
        not records.is_symlink()
        and (not real.is_relative_to(top) or ".the-factory" in real.relative_to(top).parts),
        say("records_misplaced", records=records),
    )
    return top, records


@contextlib.contextmanager
def target(top, records):
    """Check the repository at `top` and keep its journal in `records`. Puts the process back as it was."""
    global RECORDS
    before, mask, spoken = RECORDS, os.umask(0o077), messages.LANGUAGE
    try:
        with contextlib.chdir(top):
            RECORDS = Path(records)
            messages.LANGUAGE = language(home())
            yield
    finally:
        RECORDS, messages.LANGUAGE = before, spoken
        os.umask(mask)


def local(rel):
    rel = Path(rel)
    require(not rel.is_absolute() and ".." not in rel.parts, say("bad_record_path"))
    path = RECORDS
    for part in rel.parts:
        path /= part
        require(not path.is_symlink(), say("record_is_link", path=path))
    return path


def source(rel):
    p = Path(rel)
    require(
        not p.is_absolute()
        and ".." not in p.parts
        and ".the-factory" not in p.parts
        and p.resolve() == Path.cwd() / p
        and p.is_file(),
        say("bad_source_path", path=rel),
    )
    return p.read_bytes()


def old_records():
    """What the check before this one left in the home, apart from its state.json. Paths from the home."""
    factory = home() / ".the-factory"
    places = [RECORDS / "map.md", RECORDS / "units", RECORDS / "lock"]
    places += [factory / "work" / f"health-{RECORDS.name}", factory / "HEALTH.md"]
    return [path.relative_to(home()).as_posix() for path in places if os.path.lexists(path)]


def remove_old_records():
    """Delete the `old_records`, and nothing else. Returns their paths from the home."""
    removed = old_records()
    for path in (home() / rel for rel in removed):
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
    return removed


def read(rel, default=None):
    f = local(rel)
    if not f.exists() and default is not None:
        return default
    data = json.loads(f.read_bytes())
    # The ignore list is `{"items": ...}` (C2): one written without a version is read too.
    unversioned = VERSION if rel == "ignored.json" else None
    require(isinstance(data, dict) and data.get("version", unversioned) == VERSION, say("bad_record_form", rel=rel))
    return data


def read_state():
    """state.json, or {} when there is none or it is of the check before this one (without `snapshot`). Its IDs become
    arguments of shell commands, so a state with a malformed one is refused before anything is made of it."""
    path = local("state.json")
    if path.exists():
        data = json.loads(path.read_bytes())
        if isinstance(data, dict) and "snapshot" not in data:
            return {}
    state = read("state.json", {})
    if state:
        queue, runs = state.get("queue"), [state.get("run")]
        if state.get("latest") is not None:
            runs.append(state["latest"])
        require(
            isinstance(queue, dict)
            and all(re.fullmatch(r"[0-9a-f]{14}", task) for task in queue)
            and all(isinstance(r, str) and re.fullmatch(RUN_ID, r) for r in runs),
            say("corrupt_state"),
        )
    return state


def write(rel, data):
    path = local(rel)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if isinstance(data, dict):
        data = json.dumps({**data, "version": VERSION}, ensure_ascii=False, indent=2) + "\n"
    if isinstance(data, str):
        data = data.encode()
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        try:
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
            tmp.close()
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    return str(path.absolute())


@contextlib.contextmanager
def locked(initialize):
    """Hold the journal. Commands started at the same time take turns."""
    if initialize:
        RECORDS.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(RECORDS.is_dir(), say("no_check"))
    fd = os.open(RECORDS, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)
