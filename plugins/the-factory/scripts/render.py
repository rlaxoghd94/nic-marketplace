"""Local-only views over the last published run. No reviewer or project calls."""

from collections import Counter, defaultdict
import base64
import hashlib
import html
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

import messages
from messages import say
from protocol import SEVERITIES
from storage import local, read, require, write

ASSETS = Path(__file__).resolve().parents[1] / "assets"
STATUS = ("new", "open", "resolved", "ignored")
DETAILS = ("evidence", "impact", "fix", "test")
esc = html.escape


def severity_name(severity):
    return say(f"severity_{severity}")


def view(state, severity=None, status=None, area=None):
    run = read(f"runs/{state['latest']}.json")
    ignored = read("ignored.json", {"items": {}})["items"]
    items = {i["id"]: dict(i) for i in run["issues"]}
    prev = run.get("previous")
    before, history, seen = {}, [], set()
    while prev:
        require(prev not in seen, say("history_cycle"))
        seen.add(prev)
        past = read(f"runs/{prev}.json")
        if prev == run["previous"]:
            before = {i["id"]: i for i in past["issues"]}
        history.append(sum(i["id"] not in past["ignored"] for i in past["issues"]))
        prev = past["previous"]
    for key, item in items.items():
        if key in ignored:
            item.update(status="ignored", reason=ignored[key])
        else:
            item["status"] = "new" if run["previous"] and key not in before else "open"
    for key in before.keys() - items.keys():
        if key not in ignored and key not in run["unverified"]:
            items[key] = {**before[key], "status": "resolved"}
    history = history[::-1] + [sum(i["status"] in ("new", "open") for i in items.values())]
    filtered = [
        i
        for i in items.values()
        if (not severity or i["severity"] == severity)
        and ((not status and i["status"] != "ignored") or status == "all" or i["status"] == status)
        and (not area or area.casefold() in i["area"].casefold())
    ]
    filtered.sort(
        key=lambda i: (
            i["status"] in ("ignored", "resolved"),
            SEVERITIES.index(i["severity"]),
            i["area"],
            i["path"],
            i["line"],
            i["id"],
        )
    )
    selected = status in ("resolved", "ignored")
    counts = Counter(i["severity"] for i in filtered if selected or i["status"] in ("new", "open"))
    events = Counter(e["mode"] for e in run["events"])
    links = sum(len(b["deps"]) for b in run["coverage"])
    connections = say("links_checked", checked=run["checked"], links=links) if links else say("no_links")
    coverage = say("coverage_line", files=run["files"], bundles=len(run["coverage"]), connections=connections)
    named = [severity and severity_name(severity), status in STATUS and say(f"status_{status}"), area]
    scope = " · ".join(t for t in named if t)
    return dict(
        run=run,
        items=filtered,
        counts={s: counts[s] for s in SEVERITIES},
        events=events,
        statuses=Counter(i["status"] for i in filtered),
        coverage=coverage,
        scope=scope,
        history=history,
        selected=selected,
        incomplete=state["status"] != "complete",
    )


def output_info(data):
    run, events = data["run"], data["events"]
    return {
        "status": "complete",
        "run": run["id"],
        "counts": data["counts"],
        "changes": dict(data["statuses"]) if run["previous"] else None,
        "coverage": data["coverage"],
        "reviewed": events["review"],
        "connections": events["connect"],
        "challenged": events["challenge"],
        "unverified": len(run["unverified"]),
        "limitations": run["notes"],
        "checks": [f"{t['command']} · {t['status']}" for t in run["tools"]],
    }


def allocation_summary(run):
    stats = run.get("parallelism", {})
    if not stats:
        return ""
    details = [say("peak", count=stats["peak"])]
    if pauses := stats["reasons"].get("memory-critical"):
        details.append(say("memory_paused", count=pauses))
    if reclaimed := stats.get("reclaimed"):
        details.append(say("reclaimed", count=reclaimed))
    return " · ".join(details)


def status_name(run, issue):
    first = not run["previous"] and issue["status"] == "open"
    return say("status_confirmed" if first else f"status_{issue['status']}")


def count_line(data):
    events, run = data["events"], data["run"]
    return say("count_line", review=events["review"], connect=events["connect"], unverified=len(run["unverified"]))


def run_remarks(data):
    """What is said once about the run, between the counts and the findings."""
    out = [count_line(data)]
    if allocation := allocation_summary(data["run"]):
        out.append(allocation)
    if data["incomplete"]:
        out.append(say("in_progress"))
    if data["scope"]:
        out.append(say("selection", scope=data["scope"]))
    return out


def gap_lines(run):
    return [f"{u['area']} · {say('gap_' + u['mode'])}" for u in run["unreviewed"]] + run["notes"]


def printable(text):
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", "", text)


def cli(data, summary):
    run = data["run"]
    out = [
        f"Health Keeper  /  {run['project']}  ·  {run['finished']}",
        data["coverage"],
        "   ".join(f"{severity_name(s)} {data['counts'][s]}" for s in SEVERITIES),
        *run_remarks(data),
    ]
    for issue in [] if summary else data["items"]:
        label = f"{severity_name(issue['severity'])} · {status_name(run, issue)}"
        out.append(f"\n[{label}] {issue['id']}  {issue['title']}")
        out.append(f"  {issue['path']}:{issue['line']}  {issue['symbol']}")
        if "reason" in issue:
            out.append(f"  {say('ignore_reason')} · {issue['reason']}")
        out.extend(f"  {say('detail_' + key)} · {issue[key]}" for key in DETAILS)
        out.append(f"  {say('independent')} · {issue['verdict']['reason']}")
    if not summary and not data["items"]:
        out.append(say("no_findings"))
    out.extend(["\n" + say("scope_and_tools"), *gap_lines(run)])
    for t in run["tools"]:
        out.append(f"{t['root']} · {t['command']} · {t['status']}")
        if not summary and t["status"] != "passed":
            out.append(t["detail"])
    print(printable("\n".join(out)))


def md(value):
    """A text of a reviewer or of the project as one line that stays text, also inside a table cell."""
    line = " ".join(printable(str(value)).split())
    return re.sub(r"([\\`*_\[\]|])", r"\\\1", html.escape(line, quote=False))


def markdown(data, summary):
    run = data["run"]
    out = [
        f"# Health Keeper · {md(run['project'])}",
        "",
        f"{md(run['finished'])} · {md(data['coverage'])}",
        "",
        f"## {say('counts_heading')}",
        "",
        "| " + " | ".join(map(severity_name, SEVERITIES)) + " |",
        "|" + " --- |" * len(SEVERITIES),
        "| " + " | ".join(str(data["counts"][s]) for s in SEVERITIES) + " |",
        "",
        *(f"- {md(line)}" for line in run_remarks(data)),
    ]
    if not summary:
        out += ["", f"## {say('findings')}", ""]
        if data["items"]:
            columns = [say(f"column_{c}") for c in ("severity", "status", "title", "location")]
            out += [f"| ID | {' | '.join(columns)} |", "| --- | --- | --- | --- | --- |"]
        else:
            out.append(say("no_findings"))
        for i in data["items"]:
            cells = [i["id"], severity_name(i["severity"]), status_name(run, i), i["title"], f"{i['path']}:{i['line']}"]
            out.append("| " + " | ".join(map(md, cells)) + " |")
        for i in data["items"]:
            out += ["", f"### {md(i['id'])} · {md(i['title'])}", ""]
            out.append(f"- {md(i['path'])}:{i['line']} · {md(i['symbol'])}")
            if "reason" in i:
                out.append(f"- {say('ignore_reason')} · {md(i['reason'])}")
            out.extend(f"- {say('detail_' + key)} · {md(i[key])}" for key in DETAILS)
            out.append(f"- {say('independent')} · {md(i['verdict']['reason'])}")
    out += ["", f"## {say('scope_and_tools')}", ""]
    out.extend(f"- {md(line)}" for line in gap_lines(run))
    for t in run["tools"]:
        out.append(f"- {md(t['root'])} · {md(t['command'])} · {md(t['status'])}")
        if not summary and t["status"] != "passed":
            # An indented block: nothing in the output of a tool can close it.
            out += ["", *("      " + line for line in printable(t["detail"]).splitlines()), ""]
    return "\n".join(out) + "\n"


def trend(values):
    hi, lo = max(values), min(values)
    points = [
        (4 + 224 * i / max(1, len(values) - 1), 8 + 46 * (hi - n) / max(hi - lo, 1)) for i, n in enumerate(values)
    ]
    coords = " ".join(f"{x:.1f},{y:.1f}" for x, y in points)
    return f'''<svg class="trend" viewBox="0 0 232 66" role="img" aria-label="{say("trend_label", values=", ".join(map(str, values)))}">
    <path d="M4 62 L{coords} L228 62 Z" fill="currentColor" opacity=".10"/>
    <polyline points="{coords}" fill="none" stroke="currentColor" stroke-width="2.5"/>
    <circle cx="228" cy="{points[-1][1]}" r="4" fill="currentColor"/></svg>'''


def issue_html(i, summary, printing):
    label = severity_name(i["severity"])
    detail = "".join(f"<dt>{say('detail_' + key)}</dt><dd>{esc(i[key])}</dd>" for key in DETAILS)
    if not summary:
        detail += f"<dt>{say('independent')}</dt><dd>{esc(i['verdict']['reason'])}</dd>"
    if "reason" in i:
        detail += f"<dt>{say('ignore_reason')}</dt><dd>{esc(i['reason'])}</dd>"
    state = say(f"status_{i['status']}") if i["status"] != "open" else ""
    body = f"<dl>{detail}</dl>" if not summary else ""
    return f'''<details class="issue" id="{esc(i["id"])}" data-status="{i["status"]}" data-area="{esc(i["area"])}"
        data-level="{i["severity"]}" {"open" if printing else ""}>
      <summary><span class="badge {i["severity"]}">{label}</span>
        <span class="subject"><strong>{esc(i["title"])}</strong>
        <code>{esc(i["path"])}:{i["line"]} · {esc(i["symbol"])}</code></span>
        <small>{state}</small><code class="key">{esc(i["id"])}</code><b class="chev">＋</b></summary>
      {body}</details>'''


def page(data, summary, printing=False):
    run, counts, items = data["run"], data["counts"], data["items"]
    areas = defaultdict(Counter)
    for issue in items:
        if data["selected"] or issue["status"] in ("open", "new"):
            areas[issue["area"]][issue["severity"]] += 1
    maximum = max((sum(v.values()) for v in areas.values()), default=1)
    rows = []
    for area, parts in sorted(areas.items(), key=lambda kv: (-sum(kv[1].values()), kv[0])):
        bars = "".join(
            f'<i class="{s}" style="width:{n * 100 / maximum:.3f}%" title="{severity_name(s)} {say("finding_count", n=n)}"></i>'
            for s, n in sorted(parts.items(), key=lambda kv: SEVERITIES.index(kv[0]))
        )
        rows.append(
            f'<button class="area" data-target="{esc(area)}"><code>{esc(area)}</code><span>{bars}</span>'
            f"<strong>{sum(parts.values())}</strong></button>"
        )
    changes = ""
    if run["previous"] and not data["scope"]:
        changes = f"""<div class="delta"><span>{say("since_last")}</span>
            <strong>{say("resolved_count", n=data["statuses"]["resolved"])}</strong>
            <span>{say("new_count", n=data["statuses"]["new"])}</span>
            {trend(data["history"])}</div>"""
    stats = "".join(
        f'<button data-filter="{s}"><span><i class="{s}"></i>{severity_name(s)}</span><strong>{counts[s]}</strong></button>'
        for s in SEVERITIES
    )
    options = "".join(f"<option>{esc(area)}</option>" for area in sorted({i["area"] for i in items}))
    labels = {s: say(f"status_{s}") for s in STATUS}
    if not run["previous"]:
        labels["open"] = say("status_confirmed")
    tabs = "".join(
        f'<button data-view="{s}">{name} {data["statuses"][s]}</button>'
        for s, name in labels.items()
        if data["statuses"][s]
    )
    if len(data["statuses"]) <= 1:
        tabs = ""
    highlights = ""
    if not printing and not data["scope"] and len(areas) > 1:
        top = [i for i in items if i["status"] in ("new", "open")][:3]
        shortcuts = "".join(
            f'<a href="#{esc(i["id"])}" class="jump"><span class="badge {i["severity"]}">{severity_name(i["severity"])}</span>'
            f"<strong>{esc(i['title'])}</strong><code>{esc(i['area'])} ↘</code></a>"
            for i in top
        )
        highlights = f'<section class="priority"><h2>{say("priority")}</h2>{shortcuts}</section>'
    cards = "".join(issue_html(i, summary, printing) for i in items)
    by_id = {b["key"]: b["area"] for b in run["coverage"]}
    bundles = []
    for b in sorted(run["coverage"], key=lambda x: (x["layer"], x["area"])):
        steps = [say(f"action_{e['mode']}") for e in run["events"] if e["bundle"] == b["key"]]
        deps = ", ".join(by_id[d] for d in b["deps"])
        bundles.append(
            f"<li><b>L{b['layer']} · {esc(b['area'])}</b> · {' / '.join(steps) or say('reused')}"
            f"<code>{esc(', '.join(b['files']))}</code>{esc(' → ' + deps) if deps else ''}</li>"
        )
    notes = "".join(f"<li>{esc(line)}</li>" for line in gap_lines(run))
    tools = "".join(
        f"<li>{esc(t['root'])} · <b>{esc(t['command'])}</b> · {esc(t['status'])}"
        + (f"<pre>{esc(t['detail'])}</pre>" if t["status"] != "passed" and not summary else "")
        + "</li>"
        for t in run["tools"]
    )
    skipped = sum(t["status"] != "passed" for t in run["tools"])
    caveat = len(run["unreviewed"]) + len(run["notes"]) + len(run["unverified"]) + skipped
    progress = say("in_progress" if data["incomplete"] else "reviewed_state")
    if caveat:
        progress += " · " + say("caveats", count=caveat)
    scope = esc(data["scope"] or say("summary_scope" if summary else "whole_repository"))
    script = (ASSETS / "report.js").read_text(encoding="utf-8")
    script_hash = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    total = sum(counts.values())
    return f'''<!doctype html>
<html lang="{messages.LANGUAGE}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'sha256-{script_hash}'; base-uri 'none'; form-action 'none'">
<title>{esc(run["project"])} · Health Keeper</title><style>{(ASSETS / "report.css").read_text()}</style></head>
<body class="{"compact" if summary else ""}">
<header><div><svg viewBox="0 0 36 36" width="32" height="32" aria-hidden="true">
<rect width="36" height="36" rx="11" fill="#087663"/><path d="M6 19h6l4-9 5 16 3-7h6" fill="none" stroke="#fff" stroke-width="2.5" stroke-linejoin="round"/></svg>
Health Keeper</div><time>{esc(run["finished"][:16].replace("T", " "))}</time>
<button id="theme" aria-label="{say("theme_label")}">◐ {say("theme")}</button><button id="print">{say("print")}</button></header>
<main><div class="intro"><div><p class="eyebrow">{say("eyebrow")}  /  {scope}</p><h1>{esc(run["project"])}</h1>
<p>{data["coverage"]}</p></div><a href="#coverage" class="state">{progress} ↘</a></div>
<section class="hero"><div><p>{say("selected_findings" if data["selected"] else "remaining_findings")}</p>
<strong>{total}</strong> {say("unit")}</div>{changes}<div class="stats">{stats}</div></section>
{highlights}<section class="areas"><h2>{say("areas_heading")}</h2><div class="bars">{"".join(rows) or say("no_remaining")}</div></section>
<section id="issues"><h2>{say("results_heading")} <small id="shown" data-count="{say("count_items", n="{n}")}">{say("count_items", n=len(items))}</small></h2>
<div class="filters"><nav><button data-view="all" class="active">{say("all")} {len(items)}</button>{tabs}</nav>
<div class="inputs"><select id="level" aria-label="{say("severity")}"><option value="">{say("all_severities")}</option>
{"".join(f'<option value="{s}">{severity_name(s)}</option>' for s in SEVERITIES)}</select>
<select id="area" aria-label="{say("area")}"><option value="">{say("all_areas")}</option>{options}</select>
<input type="search" id="query" placeholder="{say("search_placeholder")}" aria-label="{say("search_label")}"></div></div>
<div class="cards">{cards}<p id="empty" {"hidden" if cards else ""}>{say("no_findings")}</p></div></section>
<details id="coverage" {"open" if printing else ""}><summary>{say("coverage_heading")} <small>{progress}</small></summary>
<p>{say("run_counts", review=data["events"]["review"], connect=data["events"]["connect"], rejected=run["rejected"], unverified=len(run["unverified"]))}</p>
<p>{esc(allocation_summary(run))}</p>
<h3>{say("unverified_heading")}</h3><ul>{notes}{tools or "<li>" + say("no_tools") + "</li>"}</ul>
<h3>{say("bundles_heading")}</h3><ul>{"".join(bundles)}</ul>
<h3>{say("excluded_heading")}</h3><ul>{"".join(f"<li>{esc(k)} · {esc(v)}</li>" for k, v in run["excluded"].items()) or "<li>" + say("no_excluded") + "</li>"}</ul></details>
<footer>{say("footer")}<code>{esc(run["id"])}</code></footer>
</main><script>{script}</script></body></html>'''


def browser():
    """The local Chrome or Chromium that prints the PDF, or None."""
    return next(
        (
            p
            for p in [
                shutil.which("chromium"),
                shutil.which("google-chrome"),
                shutil.which("chromium-browser"),
                "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                "/Applications/Chromium.app/Contents/MacOS/Chromium",
            ]
            if p and Path(p).is_file()
        ),
        None,
    )


def pdf(document, target):
    """Print `document` to the file `target`, which is replaced only by a complete PDF."""
    local("work").mkdir(mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=local("work")) as folder:
        base = Path(folder).absolute()
        temp = base / "print.html"
        printed = base / "out.pdf"
        temp.write_text(document, encoding="utf-8")
        env = {
            "HOME": str(base),
            "TMPDIR": str(base),
            "XDG_CACHE_HOME": str(base),
            "XDG_CONFIG_HOME": str(base),
            "PATH": "/usr/local/bin:/usr/bin:/bin:/opt/homebrew/bin",
            "LANG": "en_US.UTF-8",
        }
        result = subprocess.run(
            [
                browser(),
                "--headless",
                "--disable-gpu",
                "--disable-background-networking",
                "--disable-sync",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-component-update",
                "--disable-extensions",
                "--disable-breakpad",
                "--disable-crash-reporter",
                "--host-resolver-rules=MAP * ~NOTFOUND",
                f"--user-data-dir={base / 'profile'}",
                "--no-pdf-header-footer",
                f"--print-to-pdf={printed}",
                temp.as_uri(),
            ],
            cwd=base,
            env=env,
            capture_output=True,
            timeout=90,
        )
        content = printed.read_bytes() if printed.is_file() else b""
        # Chrome can time out *during teardown* after flushing a complete PDF.
        ended = result.returncode == 0 or b"Teardown watchdog expired" in result.stderr
        require(
            ended and content.startswith(b"%PDF-") and content.rstrip().endswith(b"%%EOF"),
            say("pdf_failed", code=result.returncode, error=result.stderr.decode(errors="replace")[-850:]),
        )
        os.replace(printed, target)


def report(state, fmt="html", severity=None, status=None, area=None, summary=False):
    data = view(state, severity, status, area)
    if fmt == "cli":
        return cli(data, summary)
    if fmt == "pdf":
        require(browser(), say("pdf_needs_browser"))
    custom = any([severity, status, area, summary])
    name = ("selection" if custom else "report") + "." + ("md" if fmt == "markdown" else fmt)
    if fmt == "pdf":
        target = local(name)
        pdf(page(data, summary, True), target)
        path = str(target.absolute())
    else:
        path = write(name, markdown(data, summary) if fmt == "markdown" else page(data, summary))
    return {**output_info(data), "path": path, "matched": len(data["items"])}
