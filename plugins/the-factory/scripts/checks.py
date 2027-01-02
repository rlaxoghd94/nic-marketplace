"""Run existing checks only in a disposable, offline, write-confined workspace."""

import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile

from messages import say
from storage import local, source, digest, require

COMMANDS = {
    *(
        f"{runner} {task}"
        for runner in ("make", "just", "task", "rake", "composer run-script")
        for task in ("test", "lint", "check", "typecheck")
    ),
    "cargo test --offline --locked",
    "go vet ./...",
    "go test ./...",
    "golangci-lint run",
    "npm run lint",
    "npm run typecheck",
    "npm run type-check",
    "npm run test",
    "pytest",
    "ruff check .",
    "mypy .",
    "pyright",
    "flake8",
    "gradle --offline check",
    "mvn -o test",
}


def isolation(work, extra):
    if sys.platform == "darwin" and shutil.which("sandbox-exec"):
        reads = " ".join(f"(subpath {json.dumps(str(p))})" for p in [work, *extra])
        profile = f"""(version 1)
(deny default)
(import "system.sb")
(allow process-fork process-exec file-map-executable)
(allow process-info* signal (target self))
(allow file-read-metadata)
(allow sysctl-read mach-lookup)
(deny network*)
(allow file-read* (subpath "/bin") (subpath "/usr") (subpath "/System") (subpath "/Library")
    (subpath "/opt/homebrew") (subpath "/private/etc") (subpath "/dev")
    (subpath "/private/var/db/timezone") {reads})
(allow file-write* (subpath {json.dumps(str(work))}) (literal "/dev/null"))"""
        return ["/usr/bin/sandbox-exec", "-p", profile]
    if sys.platform.startswith("linux") and shutil.which("bwrap"):
        prefix = ["bwrap", "--die-with-parent", "--unshare-all", "--new-session", "--proc", "/proc", "--dev", "/dev"]
        for path in ("/usr", "/lib", "/lib64", "/bin", "/etc/alternatives", *extra):
            if Path(path).exists():
                prefix.extend(["--ro-bind", str(path), str(path)])
        return [*prefix, "--bind", str(work), str(work), "--"]
    return []


def execute(work, mapping, root, command):
    args = command.split()
    exe = shutil.which(args[0])
    if not exe or command not in COMMANDS:
        return "skipped", say("tool_missing")
    require(not Path(root).is_absolute() and ".." not in Path(root).parts, say("bad_tool_root"))
    base = work / "project"
    for name in mapping["files"]:
        content = source(name)
        dst = base / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        require(digest(content) == mapping["files"][name]["hash"], say("file_changed", path=name))
        dst.write_bytes(content)
    user = work / "home"
    user.mkdir()
    env = {
        "HOME": str(user),
        "TMPDIR": str(work),
        "CI": "true",
        "LANG": "en_US.UTF-8",
        "PATH": f"{Path(exe).parent}:/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin",
        "GOTOOLCHAIN": "local",
        "GOPROXY": "off",
        "GOFLAGS": "-mod=readonly",
        "GOTELEMETRY": "off",
        "PYTHONDONTWRITEBYTECODE": "1",
        "AWS_EC2_METADATA_DISABLED": "true",
        "npm_config_offline": "true",
        "npm_config_audit": "false",
        "npm_config_update_notifier": "false",
    }
    extra = []
    if args[0] in ("go", "golangci-lint"):
        modules = Path(os.getenv("GOMODCACHE", Path.home() / "go/pkg/mod")).resolve()
        if modules.is_dir():
            extra.append(modules)
            env["GOMODCACHE"] = str(modules)
    if args[0] == "npm":
        deps = Path(root, "node_modules")
        if deps.is_dir() and not deps.is_symlink():
            extra.append(deps.resolve())
            (base / root / "node_modules").symlink_to(deps.resolve())
    prefix = isolation(work, extra)
    if not prefix:
        return "skipped", say("no_isolation")
    with tempfile.TemporaryFile(dir=work) as stream:
        result = subprocess.Popen(
            [*prefix, exe, *args[1:]],
            cwd=base / root,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=stream,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            result.wait(timeout=180)
        finally:
            try:
                os.killpg(result.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            result.wait()
        stream.seek(0)
        log = stream.read(6000).decode(errors="replace").replace(str(work), ".")
        if stream.read(1):
            log += "\n" + say("log_cut")
    log = re.sub(r"(?i)\b(password|secret|api[_-]?key|token)\s*[:=]\s*\S+", r"\1=***", log)
    if result.returncode == 0:
        return "passed", log
    if result.returncode < 0:
        return "blocked", say("interrupted", signal=-result.returncode) + "\n" + log
    if re.search(
        r"sandbox-exec:|bwrap:|module lookup disabled|Operation not permitted|not found|permission denied",
        log,
        re.IGNORECASE,
    ):
        return "blocked", log
    return "failed", f"exit {result.returncode}\n{log}"


def collect(mapping, run):
    results = []
    folder = local(f"work/{run}")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    for root, command in mapping["checks"]:
        try:
            with tempfile.TemporaryDirectory(dir=folder) as work:
                status, detail = execute(Path(work).resolve(), mapping, root, command)
        except (OSError, subprocess.TimeoutExpired) as exc:
            status, detail = "blocked", str(exc)
        results.append({"root": root, "command": command, "status": status, "detail": detail})
    return results
