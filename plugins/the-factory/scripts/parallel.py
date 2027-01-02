"""Reserve work under the same directory lock as the run journal."""

from functools import cache
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from messages import say
from storage import digest, local, require, write

LEASE_SECONDS = 1800
WAIT_SECONDS = 1500  # default of `wait`; shorter than a lease, so that a wait never outlives its task
FIRST_LIMIT = 6
MAX_LIMIT = 9
ATTEMPTS = 2  # times one task is handed out before it is given up


def clock():
    return int(time.time())


def assigned(state, task):
    job = state["queue"].get(task)
    require(job and "lease" in job, say("not_assigned"))
    return job


def bind(state, task, agent):
    lease = assigned(state, task)["lease"]
    require(agent.strip() and lease.get("agent", agent) == agent, say("wrong_agent"))
    require(
        not any(k != task and j.get("lease", {}).get("agent") == agent for k, j in state["queue"].items()),
        say("agent_busy"),
    )
    lease.update(agent=agent, until=clock() + LEASE_SECONDS)
    write("state.json", state)
    return {"task": task, "agent": agent, "until": lease["until"]}


def given_up(state, mode):
    """Keys of the bundles whose task of this mode was given up in this run."""
    return {a["key"] for a in state["abandoned"] if a["mode"] == mode}


def requeue(state, task):
    """Take the task back. Returns whether that was its last attempt and it is given up."""
    job = assigned(state, task)
    del job["lease"]
    del state["queue"][task]
    stats = state["parallelism"]
    stats["reclaimed"] = stats.get("reclaimed", 0) + 1
    job["attempts"] = job.get("attempts", 0) + 1
    if job["attempts"] >= ATTEMPTS:
        state["abandoned"].append({"key": job["bundle"], "area": job["area"], "mode": job["mode"]})
        return True
    # A late worker's receipt and output path must never match its replacement.
    state["queue"][digest([task, "retry"])[:14]] = job
    return False


def reclaim(state):
    """Take back every task whose lease ran out without a submission."""
    now = clock()
    for task, job in list(state["queue"].items()):
        if "lease" in job and job["lease"]["until"] <= now and not submitted(state, task):
            requeue(state, task)


def submitted(state, task):
    return local(f"work/{state['run']}/{task}.json").is_file()


def release(state, task, *, discard=False):
    assigned(state, task)
    require(discard or not submitted(state, task), say("has_submission"))
    abandoned = requeue(state, task)
    write("state.json", state)
    return {"released": task, "abandoned": abandoned}


def check_wait(state, tasks):
    for task in tasks:
        if not submitted(state, task):
            assigned(state, task)  # nobody can submit any other task


def wait(state, tasks, timeout):
    """Sleep until every task is submitted or the time is up. Call it without the journal lock: `submit` needs it."""
    deadline = time.monotonic() + timeout
    while True:
        done = [task for task in tasks if submitted(state, task)]
        left = deadline - time.monotonic()
        if len(done) == len(tasks) or left <= 0:
            return {"submitted": done, "pending": [task for task in tasks if task not in done]}
        time.sleep(min(1, left))


@cache
def mac_host():
    import ctypes

    lib = ctypes.CDLL(None)
    return lib.mach_host_self(), lib.host_statistics


def cpu_ticks():
    """Cumulative host idle and total ticks. Load average alone counts waiting work."""
    try:
        if sys.platform == "darwin":
            import ctypes

            host, statistics = mac_host()
            ticks = (ctypes.c_uint * 4)()  # HOST_CPU_LOAD_INFO: user, system, idle, nice
            count = ctypes.c_uint(4)
            if statistics(host, 3, ticks, ctypes.byref(count)) == 0 and count.value == 4:
                return ticks[2], sum(ticks)
        elif sys.platform.startswith("linux"):
            with open("/proc/stat") as stream:
                values = [int(n) for n in stream.readline().split()[1:9]]
            if len(values) == 8:
                return values[3] + values[4], sum(values)  # idle and I/O wait
    except (OSError, AttributeError, ValueError, ImportError):
        pass
    return None


def sample(before=None, after=None, previous=None):
    """CPU busy fraction (fallback: load per logical CPU) and available memory percent."""
    cpu = free = None
    if before and after:
        idle, total = after[0] - before[0], after[1] - before[1]
        if before == after:
            cpu = previous  # macOS can return cached counters for adjacent completions.
        elif 0 <= idle <= total and total:
            cpu = 1 - idle / total
    try:
        cores = os.cpu_count()
        if cpu is None and cores:
            cpu = os.getloadavg()[0] / cores
    except OSError:
        pass
    try:
        if sys.platform == "darwin":
            text = subprocess.check_output(
                ["/usr/bin/memory_pressure", "-Q"], text=True, timeout=2, stderr=subprocess.DEVNULL, env={"LC_ALL": "C"}
            )
            if match := re.search(r"free percentage:\s*(\d+)%", text):
                free = int(match[1])
        elif sys.platform.startswith("linux"):
            text = Path("/proc/meminfo").read_text()
            fields = dict(re.findall(r"^(MemTotal|MemAvailable):\s*(\d+)", text, re.MULTILINE))
            if int(fields.get("MemTotal", 0)) and "MemAvailable" in fields:
                free = 100 * int(fields["MemAvailable"]) / int(fields["MemTotal"])
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return cpu, free if free is not None and 0 <= free <= 100 else None


def budget(state, slots, sample):
    """A completion, not a poll, permits one more worker. A drop never preempts work."""
    cpu, free = sample
    prior = state.get("parallelism", {})
    target, most = prior.get("limit", FIRST_LIMIT), min(slots, MAX_LIMIT)
    if free is not None and free <= 5:
        target, reason = 0, "memory-critical"
    elif cpu is None or free is None:
        target, reason = 1, "unknown"
    elif free <= 15:
        target, reason = 1, "memory-low"
    elif cpu >= 0.90:
        target, reason = 1, "cpu-busy"
    elif target == 0:
        target, reason = 1, "recover"
    elif cpu < 0.70 and free >= 20 and state.get("slot_freed") and target < most:
        target, reason = target + 1, "grow"
    else:
        reason = "steady"
    return dict(slots=slots, limit=min(target, most), reason=reason, cpu_load=cpu, free_pct=free)


def dispatch(state, slots, sample):
    require(slots >= 0, say("negative_slots"))
    now = clock()
    if "parallelism" not in state:  # Keep work already opened or submitted by 0.2.
        for task, job in state["queue"].items():
            receipt = local(f"work/{state['run']}/{task}.read.json")
            if receipt.is_file():
                job["lease"] = {"decision": {"reason": "legacy"}, "until": int(receipt.stat().st_mtime) + LEASE_SECONDS}
        state["parallelism"] = {}
    queue = state["queue"]
    active, tasks = [], []
    for task in [t for t, job in queue.items() if "lease" in job]:
        job = queue[task]
        lease = job["lease"]
        active.append(
            {
                "task": task,
                "area": job["area"],
                "mode": job["mode"],
                "submitted": submitted(state, task),
                "agent": lease.get("agent"),
                "until": lease["until"],
            }
        )
    decision = budget(state, slots, sample or (None, None))
    state["slot_freed"] = False
    for task, job in queue.items():
        if len(active) + len(tasks) >= decision["limit"]:
            break
        if "lease" not in job:
            job["lease"] = {"decision": decision, "until": now + LEASE_SECONDS}
            tasks.append({"task": task, "area": job["area"], "mode": job["mode"]})
    stats = state["parallelism"]
    stats.update(
        limit=decision["limit"],
        peak=max(stats.get("peak", 0), len(active) + len(tasks)),
    )
    reasons = stats.setdefault("reasons", {})
    reason = decision["reason"]
    reasons[reason] = reasons.get(reason, 0) + 1
    write("state.json", state)
    return {
        "status": "running",
        "wave": state["wave"],
        "tasks": tasks,
        "active": active,
        "pending": len(queue) - len(active) - len(tasks),
        **decision,
    }
