"""Health Keeper command boundary: `hk [--repo <path>] <command> ...`. Starts on any Python 3 to say which it needs."""

import argparse
import json
from pathlib import Path
import subprocess
import sys


def python_problem(version=sys.version_info):
    """(exit code, message): (0, "") when `version` can run the check."""
    if tuple(version[:2]) >= (3, 11):
        return 0, ""
    return 2, "Python 3.11 or newer is required."


if not python_problem()[0]:  # these need tomllib
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import engine
    from messages import say
    import parallel
    import protocol
    import render
    from storage import NotARepository, locate, locked, read_state, require, target


def parse(argv):
    parser = argparse.ArgumentParser(prog="health", allow_abbrev=False)
    parser.add_argument("--repo", default=".", help="the repository to check, default: the current directory")
    commands = parser.add_subparsers(required=True, dest="cmd")
    commands.add_parser("plan")
    commands.add_parser("start").add_argument("run")
    commands.add_parser("next").add_argument("--slots", type=int, default=1)
    for name in ("show", "submit", "accept", "release", "bind"):
        sub = commands.add_parser(name)
        sub.add_argument("task")
        if name == "show":
            sub.add_argument("--part", type=int, default=1)
        if name in ("accept", "bind"):
            sub.add_argument("agent")
        if name == "release":
            sub.add_argument("--discard", action="store_true")
    wait = commands.add_parser("wait")
    wait.add_argument("tasks", nargs="+", metavar="task")
    wait.add_argument("--timeout", type=float, default=parallel.WAIT_SECONDS, help="seconds, default: %(default)s")
    ignore = commands.add_parser("ignore")
    ignore.add_argument("id")
    ignore.add_argument("reason")
    commands.add_parser("restore").add_argument("id")
    report = commands.add_parser("report", allow_abbrev=False)
    report.add_argument("format", nargs="?", default="html", choices=["html", "cli", "pdf", "markdown"])
    report.add_argument("--severity", choices=protocol.SEVERITIES)
    report.add_argument("--status", choices=["new", "open", "resolved", "ignored", "all"])
    report.add_argument("--area")
    report.add_argument("--summary", action="store_true")
    return parser.parse_args(argv)


def wait(args):
    limit = parallel.LEASE_SECONDS
    require(0 < args.timeout < limit, say("bad_timeout", limit=limit))
    tasks = list(dict.fromkeys(args.tasks))
    with locked(False):
        state = saved_state()
        parallel.check_wait(state, tasks)
    return parallel.wait(state, tasks, args.timeout)


def saved_state():
    state = read_state()
    require(state, say("no_check"))
    return state


def finished_state():
    """For the commands on a finished check."""
    state = read_state()
    require(state.get("latest"), say("no_check"))
    return state


def run(args):
    if args.cmd == "wait":
        return wait(args)
    data = json.load(sys.stdin) if args.cmd == "submit" else None
    sample = parallel.sample() if args.cmd == "next" else None
    with locked(args.cmd == "plan"):
        if args.cmd == "plan":
            return engine.plan()
        if args.cmd == "report":
            return render.report(finished_state(), args.format, args.severity, args.status, args.area, args.summary)
        if args.cmd in ("ignore", "restore"):
            return engine.disposition(finished_state(), args.id, getattr(args, "reason", None))
        state = saved_state()
        if args.cmd == "release":
            return parallel.release(state, args.task, discard=args.discard)
        if args.cmd == "bind":
            return parallel.bind(state, args.task, args.agent)
        if args.cmd == "start":
            return engine.start(state, args.run)
        if args.cmd == "next":
            return engine.advance(state, slots=args.slots, sample=sample)
        built = engine.load_graph(state)
        if args.cmd == "show":
            return protocol.show(state, built, args.task, args.part)
        if args.cmd == "submit":
            return protocol.submit(state, built, args.task, data)
        return protocol.accept(state, built, args.task, args.agent)


def main(argv=None):
    """Run one command and return its exit code. The working directory and the umask are put back."""
    code, message = python_problem()
    if code:
        print(f"Health Keeper · {message}", file=sys.stderr)
        return code
    args = parse(argv)
    try:
        with target(*locate(args.repo)):
            result = run(args)
        if result is not None:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1 if args.cmd == "wait" and result["pending"] else 0
    except NotARepository as exc:
        print("\n".join(exc.names), end="\n" if exc.names else "")
        message = str(exc)
    except (ValueError, KeyError, OSError, TypeError, subprocess.SubprocessError) as exc:
        message = str(exc)
    print(f"Health Keeper · {message}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
