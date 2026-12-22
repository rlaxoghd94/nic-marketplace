// the-factory dashboard UI. Vanilla JS, no build. Renders /api/state and
// /api/topics/<t>/attempts/<n>; ?mock=1 reads ui/mock/*.json instead.
// The dashboard never decides: buttons copy text and focus a rex pane, the human sends.
'use strict';

const MOCK = new URLSearchParams(location.search).has('mock');

let S = null;              // last /api/state
let mockOffset = 0;        // mock mode: shift "now" so elapsed times match the sample story
let offline = false;
const reports = new Map(); // "topic/n" -> report JSON | {error}
const attemptSig = new Map(); // "topic/n" -> JSON of the state's attempts[] entry, to refetch on change
const openDetails = new Map(); // details key -> open?
const compareOn = new Set(); // "topic/n" with the comparison shown
const drafts = new Map();  // topic -> feedback draft

// ---------- helpers ----------
const $ = (sel, root = document) => root.querySelector(sel);
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const dash = (v) => (v === null || v === undefined || v === '' ? '–' : esc(v));
// Report text is Markdown from the verifier: show `code` spans as code instead of raw backticks.
const md = (v) => dash(v).replace(/`([^`]+)`/g, '<code>$1</code>');
const store = {
  get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* private mode: not remembered */ } },
};
// Time and money of agent runs (usage.jsonl): `~` marks an estimate, `≥` one that left some replies unpriced.
const money = (v) => (v == null ? '–' : v >= 0.995 || v === 0 ? `$${v.toFixed(2)}` : `$${v.toFixed(3)}`);
const costOf = (b) => (b && b.cost_usd != null ? `${b.unpriced_replies ? '≥ ' : '~'}${money(b.cost_usd)}` : '–');
const tokSum = (t) => (t ? (t.input || 0) + (t.cache_write || 0) + (t.cache_read || 0) + (t.output || 0) : 0);
const tok = (n) => (n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e3 ? `${(n / 1e3).toFixed(1)}k` : String(n || 0));
function dur(s) {
  s = Math.round(s || 0);
  const pad = (n) => String(n).padStart(2, '0');
  if (s >= 3600) return `${Math.floor(s / 3600)}h ${pad(Math.floor((s % 3600) / 60))}m`;
  return s >= 60 ? `${Math.floor(s / 60)}m ${pad(s % 60)}s` : `${s}s`;
}
function hhmm(iso) {
  const d = new Date(iso);
  return isNaN(d) ? '–' : d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false });
}
function elapsed(iso) {
  const t = Date.parse(iso);
  if (isNaN(t)) return '–';
  const m = Math.max(0, Math.floor((Date.now() - mockOffset - t) / 60000));
  return m < 60 ? `${m}m` : `${Math.floor(m / 60)}h ${m % 60}m`;
}
const shortId = (id) => String(id || '').replace(/^block:/, '').slice(-8);
let toastTimer;
// A failure stays until it is dismissed (click, Escape) or replaced; a confirmation fades.
function toast(msg, isError = false) {
  const el = $('#toast');
  el.textContent = isError ? `${msg} (click to dismiss)` : msg;
  el.classList.toggle('err', isError);
  el.classList.add('show');
  clearTimeout(toastTimer);
  if (!isError) toastTimer = setTimeout(() => el.classList.remove('show'), 3500);
}
function hideToast() { clearTimeout(toastTimer); $('#toast').classList.remove('show', 'err'); }

// ---------- data ----------
async function getJSON(url) {
  const r = await fetch(url, { cache: 'no-store' });
  let j = null;
  try { j = await r.json(); } catch (e) { /* non-JSON body */ }
  if (!r.ok) throw new Error((j && j.error) || `HTTP ${r.status}`);
  return j;
}
const api = {
  state: () => getJSON(MOCK ? '/ui/mock/state.json' : '/api/state'),
  attempt: (t, n) => getJSON(MOCK ? `/ui/mock/attempt-${encodeURIComponent(t)}-${n}.json`
    : `/api/topics/${encodeURIComponent(t)}/attempts/${n}`),
  async focus(id) {
    if (MOCK) return { ok: true, mock: true };
    const r = await fetch('/api/focus', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ pane_id: id }) });
    try { return await r.json(); } catch (e) { return { ok: false, error: `HTTP ${r.status}` }; }
  },
};

async function focusPane(id, name) {
  try {
    const r = await api.focus(id);
    if (r.mock) toast(`Mock mode: would focus ${name || id}.`);
    else if (r.ok) toast(`Focused ${name || shortId(id)} in rex.`);
    else toast(`Could not focus the pane: ${r.error || 'unknown error'}`, true);
    return !!r.ok;
  } catch (e) {
    toast('Could not reach the dashboard server.', true);
    return false;
  }
}

// ---------- routing ----------
function route() {
  const parts = location.hash.replace(/^#\/?/, '').split('/').filter(Boolean).map(decodeURIComponent);
  if (parts[0] === 'topic' && parts[1]) {
    if (parts[2] === 'attempt' && /^\d+$/.test(parts[3] || '')) return { view: 'report', topic: parts[1], n: +parts[3] };
    return { view: 'dash', topic: parts[1] };
  }
  return { view: 'dash', topic: null };
}
const topicHref = (t) => `#/topic/${encodeURIComponent(t)}`;
const reportHref = (t, n) => `#/topic/${encodeURIComponent(t)}/attempt/${n}`;
const findTopic = (name) => (S && S.topics || []).find((t) => t.name === name) || null;
function defaultTopic() {
  if (!S || !S.topics || !S.topics.length) return null;
  const w = (S.waiting || []).find((x) => findTopic(x.topic));
  return w ? w.topic : S.topics[0].name;
}
const rexOn = () => !!(S && S.rex && S.rex.available);

// ---------- icons ----------
const ICON = {
  logo: '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M3 21V9l6 4V9l6 4V5h6v16z"/></svg>',
  sun: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>',
  moon: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></svg>',
  chev: '<svg class="chev" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M9 6l6 6-6 6"/></svg>',
};

// ---------- theme ----------
const dark = () => document.documentElement.classList.contains('frappe');
function themeButton() {
  const d = dark();
  return `<button type="button" class="btn theme" data-act="theme" data-k="theme">${d ? ICON.sun : ICON.moon}<span>${d ? 'Light' : 'Dark'} theme</span></button>`;
}
function toggleTheme() {
  const t = dark() ? 'latte' : 'frappe';
  document.documentElement.className = t;
  store.set('factory.theme', t);
  render();
}

// ---------- pieces ----------
// The six steps a person follows. STATE.md has ten phases; `stage` (from the server) folds them into these.
const STAGES = ['spec', 'plan', 'build', 'verify', 'report', 'ship'];
const STAGE_NOTE = {
  spec: 'The spec is being written', interview: 'The spec interview is open', plan: 'The planner is splitting the spec into tasks',
  build: 'Tasks are being built', simplify: 'The simplifier is reducing the merged change', verify: 'The verifier is running every acceptance criterion',
  report: 'The report is being written', 'awaiting-human': 'The report is ready for your decision',
  approved: 'Approved, waiting to be shipped', shipped: 'Shipped',
};
const waitingOf = (t) => (t && t.waiting) || (S.waiting || []).filter((w) => w.topic === t.name);
const taskName = (t) => t.title || t.summary || (t.reqs ? `Covers ${t.reqs}` : t.id || 'Task');
const pct = (n, d) => (d ? Math.round((n / d) * 100) : 0);

// One bar for a topic's tasks: done, running and blocked shares of the plan.
function taskBar(p, cls = '') {
  if (!p || !p.total) return '';
  const seg = (n, c) => (n ? `<i class="${c}" style="flex-grow:${n}"></i>` : '');
  return `<span class="bar-seg ${cls}" role="img" aria-label="${p.done} of ${p.total} tasks done">${seg(p.done, 'g')}${seg(p.running, 'b')}${seg(p.blocked, 'r')}${seg(p.total - p.done - p.running - p.blocked, '')}</span>`;
}
function progressText(t) {
  const p = t.progress;
  if (p && p.total && ['build', 'verify', 'report', 'ship'].includes(t.stage)) return `${p.done}/${p.total} tasks`;
  return '';
}

function sidebar(current) {
  const topics = S.topics || [];
  const repos = (S.repos || []).length;
  const links = topics.map((t) => {
    const cur = t.name === current;
    const wait = waitingOf(t).length;
    const spent = t.usage && t.usage.total && t.usage.total.cost_usd != null ? costOf(t.usage.total) : null;
    const where = [t.stage || t.phase, progressText(t), spent].filter(Boolean).map(esc).join(' · ');
    return `<a class="topic${t.phase === 'shipped' ? ' done' : ''}" href="${topicHref(t.name)}" data-k="nav-${esc(t.name)}"${cur ? ' aria-current="page"' : ''}>
      <span class="tp-top"><span class="tp-name">${esc(t.name)}</span>${wait ? '<span class="needs"><span class="dot s" style="background:var(--peach)"></span>needs you</span>' : ''}</span>
      ${t.goal_line ? `<span class="tp-goal">${esc(t.goal_line)}</span>` : ''}
      <span class="tp-prog">${progressText(t) ? taskBar(t.progress) : ''}<span class="meta">${where || '–'}</span></span></a>`;
  }).join('');
  return `<nav class="side" aria-label="Factory home and topics">
    <div class="brand">${ICON.logo}<span>the-factory</span></div>
    <div class="topics"><div class="label">Topics</div>${links || '<div class="desc">No topics yet.</div>'}</div>
    <div class="side-foot desc">
      <div class="mono wrap">${S.home ? esc(S.home).replace(/\//g, '/<wbr>') : '–'}${S.mode ? ` (${esc(S.mode)})` : ''}</div>
      <div>${repos} repo${repos === 1 ? '' : 's'} · panes: ${dash(S.panes_mode)} · ${rexOn() ? 'rex' : 'no rex'}</div>
      <div>Read-only. Decisions are typed by you in the orchestrator session.</div>${MOCK ? '<div>Mock data (?mock=1)</div>' : ''}</div>
  </nav>`;
}

// 1. Is anything waiting on me, and what do I do about it?
function needCard(topic) {
  const items = waitingOf(topic);
  const others = [...new Set((S.waiting || []).map((w) => w.topic).filter((n) => n !== topic.name))];
  const elsewhere = others.length ? `<span class="desc">Also waiting: ${others.map((n) => `<a href="${topicHref(n)}">${esc(n)}</a>`).join(', ')}</span>` : '';
  if (!items.length) {
    return `<section class="calm" aria-label="Waiting on you"><span class="dot" style="background:var(--green)"></span><span>Nothing here is waiting on you</span>${elsewhere}</section>`;
  }
  const rows = items.map((w, i) => {
    const btn = [];
    if (w.kind === 'decision') {
      btn.push(`<a class="btn primary" href="${reportHref(w.topic, w.attempt)}" data-k="w${i}-open">Open report</a>`,
        `<button type="button" class="btn" data-act="approve" data-topic="${esc(w.topic)}" data-n="${esc(w.attempt)}" data-k="w${i}-ap">Approve</button>`,
        `<button type="button" class="btn" data-act="feedback" data-topic="${esc(w.topic)}" data-n="${esc(w.attempt)}" data-k="w${i}-fb">Give feedback</button>`);
    }
    if (w.pane_id && rexOn()) btn.push(`<button type="button" class="btn primary" data-act="focus" data-id="${esc(w.pane_id)}" data-name="${esc(w.title)}" data-k="w${i}-jump">Jump to pane</button>`);
    if (w.kind === 'spec') btn.push(`<button type="button" class="btn" data-act="spec" data-topic="${esc(w.topic)}" data-k="w${i}-spec">Go to the spec session</button>`);
    const since = w.kind === 'stalled' && w.since ? ` for <span data-started="${esc(w.since)}">${elapsed(w.since)}</span>` : '';
    const title = String(w.title || w.kind).replace(new RegExp(`^${topic.name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}:\\s*`), '');
    return `<div class="need-row"><div class="need-text">
        <div class="need-title">${esc(/^[a-z]+\s/.test(title) ? title.charAt(0).toUpperCase() + title.slice(1) : title)}${since}</div>
        ${w.detail ? `<div class="wrap${w.pane_id ? ' mono' : ''}">${esc(w.detail)}</div>` : ''}
        ${w.check_failed ? `<div class="field-err">The report check failed (${esc(w.check_failed)}). Open the report before you decide.</div>` : ''}
        ${w.action ? `<div class="need-do wrap">${esc(w.action)}</div>` : ''}
        ${w.command ? `<div class="copyline cmd"><code>${esc(w.command)}</code><button type="button" class="btn small" data-act="copy-cmd" data-cmd="${esc(w.command)}" data-k="w${i}-cmd">Copy</button></div>` : ''}
      </div>${btn.length ? `<div class="actions">${btn.join('')}</div>` : ''}</div>`;
  }).join('');
  return `<section class="card need" aria-labelledby="need-h">
    <div class="need-h"><h2 id="need-h"><span class="dot" style="background:var(--peach)"></span>Waiting on you${items.length > 1 ? ` · ${items.length}` : ''}</h2>${elsewhere}</div>${rows}</section>`;
}

// 2. What does this topic make?
function goalCard(topic) {
  const out = topic.non_goals || [];
  const k = `${topic.name}/nongoals`;
  return `<section class="card pad goal" aria-labelledby="goal-h"><h2 id="goal-h">What this makes</h2>
    ${topic.goal ? `<p class="lead wrap">${md(topic.goal)}</p>` : '<p class="desc">The spec has no goal yet.</p>'}
    ${out.length ? `<details class="fold" data-k="${esc(k)}"${openDetails.get(k) ? ' open' : ''}><summary>${ICON.chev}<span>Not part of it · ${out.length}</span></summary>
      <ul class="list">${out.map((x) => `<li class="wrap">${md(x)}</li>`).join('')}</ul></details>` : ''}</section>`;
}

// 3. Where is it in the whole flow?
function whereCard(topic) {
  const i = STAGES.indexOf(topic.stage);
  const finished = topic.phase === 'shipped';
  const steps = STAGES.map((s, j) => {
    const cls = finished || (i >= 0 && j < i) ? 'past' : j === i ? 'now' : '';
    return `<li class="${cls}"${j === i && !finished ? ' aria-current="step"' : ''}><span class="fl-dot"></span><span class="fl-name">${s}</span></li>`;
  }).join('');
  const p = topic.progress || {};
  const left = [p.running ? `${p.running} running` : null, p.blocked ? `${p.blocked} blocked` : null, p.todo ? `${p.todo} to go` : null].filter(Boolean).join(' · ');
  const v = topic.verify && topic.verify.total ? topic.verify : null;
  const judged = v ? v.total - v.not_reached : 0;
  const facts = [topic.attempt != null ? `attempt ${topic.attempt}${topic.max_attempts ? ` of ${topic.max_attempts}` : ''}` : null,
    topic.fix_round ? `fix round ${topic.fix_round}${topic.max_fix_rounds ? ` of ${topic.max_fix_rounds}` : ''}` : null].filter(Boolean).join(' · ');
  return `<section class="card pad where" aria-labelledby="where-h"><h2 id="where-h">Where it is <span class="desc h-note">${esc(STAGE_NOTE[topic.phase] || topic.phase || 'unknown phase')}</span></h2>
    <ol class="flow" aria-label="Steps">${steps}</ol>
    ${p.total ? `<div class="count"><strong>${p.done} of ${p.total}</strong> tasks done${left ? ` <span class="desc">· ${esc(left)}</span>` : ''}</div>${taskBar(p, 'big')}`
      : '<div class="desc">No tasks yet. The planner writes them in the plan step.</div>'}
    ${v ? `<div class="count"><strong>${judged} of ${v.total}</strong> criteria judged <span class="desc">· ${v.pass} pass${v.fail ? ` · ${v.fail} fail` : ''}${v.unverified ? ` · ${v.unverified} not verified` : ''}</span></div>
      <progress class="bar" max="${esc(v.total)}" value="${esc(judged)}" aria-label="Criteria judged">${judged} of ${v.total}</progress>` : ''}
    ${facts ? `<div class="desc">${esc(facts)}</div>` : ''}</section>`;
}

// What a task serves: the requirements it covers, by title when the spec has one.
function servesLine(t) {
  const reqs = (t.requirements || []).map((r) => `<span class="req"><span class="mono">${esc(r.id)}</span>${r.title ? ` ${esc(r.title)}` : ''}</span>`);
  return reqs.length ? reqs.join('') : (t.reqs ? `<span class="req mono">${esc(t.reqs)}</span>` : '');
}
const taskMeta = (t) => [t.id, t.agent, t.model || t.effort ? `${t.model || '–'}/${t.effort || '–'}` : null].filter(Boolean).map(esc).join(' · ');
function paneLink(t) {
  if (!t.pane) return '';
  const name = esc(t.pane.name || shortId(t.pane.id));
  if (!rexOn() || t.pane.state === 'gone') return ` · ${name}${t.pane.state === 'gone' ? ' (pane gone)' : ''}`;
  return ` · <button type="button" class="linkbtn inline" data-act="focus" data-id="${esc(t.pane.id)}" data-name="${esc(t.pane.name)}" data-k="now-${esc(t.id)}" aria-label="Jump to pane ${name}">pane ${name}</button>`;
}
const fixTag = (t) => (t.is_fix ? `<span class="pill sev">fix${t.fix_for ? ` for ${esc(t.fix_for)}` : ''}</span> ` : '');

// 4. What is being done right now, in words?
function nowCard(topic) {
  const running = (topic.tasks || []).filter((t) => t.status === 'running');
  const rows = running.map((t) => {
    const state = t.pane && t.pane.state === 'permission' ? '<span class="pill peach">waiting on you</span>'
      : t.pane && t.pane.state === 'quiet' ? '<span class="pill peach">no new output</span>' : '';
    return `<li class="work"><span class="dot run" aria-hidden="true"></span><div class="work-text">
      <div class="work-title wrap">${fixTag(t)}${esc(taskName(t))} ${state}</div>
      ${t.title && t.summary && t.summary !== t.title ? `<div class="wrap">${esc(t.summary)}</div>` : ''}
      ${servesLine(t) ? `<div class="serves">${servesLine(t)}</div>` : ''}
      <div class="desc meta-line">${taskMeta(t)}${t.started_at ? ` · running for <span data-started="${esc(t.started_at)}">${elapsed(t.started_at)}</span>` : ''}${paneLink(t)}</div></div></li>`;
  });
  if (!rows.length) {
    // No task is running: say what the phase itself is doing, when it is doing something.
    if (!['spec', 'plan', 'simplify', 'verify', 'report'].includes(topic.phase)) return '';
    const helpers = (topic.panes || []).filter((p) => p.state !== 'gone').map((p) => esc(p.name || shortId(p.id))).join(', ');
    rows.push(`<li class="work"><span class="dot run" aria-hidden="true"></span><div class="work-text">
      <div class="work-title">${esc(STAGE_NOTE[topic.phase])}</div>${helpers ? `<div class="desc meta-line">${helpers}</div>` : ''}</div></li>`);
  }
  return `<section class="card pad" aria-labelledby="now-h"><h2 id="now-h">Happening now${running.length > 1 ? ` <span class="desc h-note">${running.length} tasks side by side</span>` : ''}</h2>
    <ul class="works">${rows.join('')}</ul></section>`;
}

// 5. What is left, in which order? Tasks of one step wait for nothing in that step.
function planCard(topic) {
  const tasks = (topic.tasks || []).filter((t) => t.status !== 'retired');
  if (!tasks.length) return '';
  const byId = new Map(tasks.map((t) => [t.id, t]));
  const levels = [...new Set(tasks.map((t) => t.level || 0))].sort((a, b) => a - b);
  const mark = { done: 'g', running: 'b', blocked: 'r' };
  const line = (t) => {
    const waits = (t.deps || []).map((d) => byId.get(d)).filter((d) => d && d.status !== 'done');
    const note = t.status === 'done' ? (t.usage ? `${dur(t.usage.seconds)} · ${costOf(t.usage)}` : '') : t.status === 'running' ? 'running' : t.status === 'blocked' ? 'blocked'
      : waits.length ? `waits for ${waits.map((d) => `${esc(d.id)}${d.status === 'running' ? ' (running)' : ''}`).join(', ')}` : 'ready to start';
    return `<li class="pl-task ${t.status === 'done' ? 'is-done' : ''}"><span class="dot ${mark[t.status] || ''}" aria-hidden="true"></span>
      <span class="pl-name wrap">${fixTag(t)}${esc(taskName(t))}</span>
      <span class="desc pl-meta"><span class="mono">${esc(t.id)}</span>${note ? ` · ${note}` : ''}</span></li>`;
  };
  const open = [], closed = [];
  levels.forEach((lv, n) => {
    const group = tasks.filter((t) => (t.level || 0) === lv);
    const rest = group.filter((t) => t.status !== 'done');
    const html = `<li class="step${rest.length ? '' : ' is-done'}"><div class="step-h"><span class="step-n">Step ${n + 1}</span>
        <span class="desc">${group.length > 1 ? `${group.length} tasks side by side` : 'one task'}${rest.length && rest.length < group.length ? ` · ${group.length - rest.length} done` : ''}</span></div>
      <ul class="pl-tasks">${group.map(line).join('')}</ul></li>`;
    (rest.length ? open : closed).push(html);
  });
  const p = topic.progress || {};
  const k = `${topic.name}/plan-done`;
  const doneFold = closed.length ? `<details class="fold" data-k="${esc(k)}"${openDetails.get(k) ? ' open' : ''}>
      <summary>${ICON.chev}<span>${open.length ? `Finished steps · ${closed.length}` : `All ${p.total} tasks are done · ${closed.length} step${closed.length === 1 ? '' : 's'}`}</span></summary>
      <ol class="steps">${closed.join('')}</ol></details>` : '';
  return `<section class="card pad" aria-labelledby="plan-h"><h2 id="plan-h">${open.length ? 'What is left' : 'The plan'} <span class="desc h-note">${open.length ? `${p.total - p.done} of ${p.total} tasks · ${open.length} step${open.length === 1 ? '' : 's'} to go` : `${levels.length} step${levels.length === 1 ? '' : 's'}`}</span></h2>
    ${open.length ? `<ol class="steps">${open.join('')}</ol>` : ''}${doneFold}</section>`;
}

// 8. What did it take? Time and the estimated price of every agent run, from usage.jsonl.
function usageCard(topic) {
  const u = topic.usage;
  if (!u || !u.total || !u.total.runs) return '';
  const t = u.total;
  const stat = (n, label) => `<div class="stat"><span class="stat-n">${n}</span><span class="stat-l">${label}</span></div>`;
  const roles = Object.entries(u.roles || {}).sort((a, b) => (b[1].cost_usd || 0) - (a[1].cost_usd || 0) || b[1].seconds - a[1].seconds);
  const rows = roles.map(([r, b]) => `<tr><th scope="row">${esc(r)}</th><td>${b.runs}</td><td>${dur(b.seconds)}</td><td>${tok(tokSum(b.tokens))}</td>
    <td>${costOf(b)}</td><td class="grow"><span class="ubar" style="width:${pct(b.cost_usd || 0, t.cost_usd || 0)}%" title="${pct(b.cost_usd || 0, t.cost_usd || 0)}% of the cost"></span></td></tr>`).join('');
  const models = Object.entries(u.models || {}).sort((a, b) => b[1] - a[1]).map(([m, n]) => `${esc(m.replace(/^claude-/, ''))} ${n}`).join(' · ');
  const exact = (u.sources || []).includes('claude-code');
  const running = (u.running || []).map((r) => `${esc(r.task)} ${esc(r.role)}`).join(', ');
  const k = `${topic.name}/usage-roles`;
  return `<section class="card pad" aria-labelledby="use-h"><h2 id="use-h">Time and cost <span class="desc h-note">${t.runs} recorded run${t.runs === 1 ? '' : 's'}</span></h2>
    <div class="stats">${stat(costOf(t), 'estimated cost')}${stat(dur(t.seconds), 'agent time')}${u.wall ? stat(dur(u.wall.seconds), 'first run to last') : ''}${stat(tok(tokSum(t.tokens)), 'tokens')}</div>
    <details class="fold" data-k="${esc(k)}"${openDetails.get(k) === false ? '' : ' open'}><summary>${ICON.chev}<span>By role · ${roles.length}</span></summary>
      <div class="tbl-wrap" tabindex="0" role="region" aria-label="Cost by role"><table class="t fit">
      <thead><tr><th scope="col">Role</th><th scope="col">Runs</th><th scope="col">Time</th><th scope="col">Tokens</th><th scope="col">Cost</th><th scope="col" class="grow"><span>Share</span></th></tr></thead>
      <tbody>${rows}</tbody></table></div></details>
    ${models ? `<div class="desc">Replies by model: ${models}</div>` : ''}
    ${running ? `<div class="desc">Still running, not counted yet: ${running}</div>` : ''}
    <div class="desc">Cost is ${exact ? 'Claude Code\'s own total for a finished pane session, else ' : ''}an estimate from list prices checked ${dash(u.prices_checked)}${(u.fetched_prices || []).length ? ` (${esc(u.fetched_prices.join(', '))} looked up on the pricing page)` : ''}, not a bill. Agent time adds up runs that ran side by side, so it can be longer than the time from the first run to the last.${t.unpriced_replies ? ` ${t.unpriced_replies} replies used a model with no known price and add no cost.` : ''}</div></section>`;
}

function decisionPill(a) {
  const d = a.decision;
  const color = d === 'approved' ? 'green' : d === 'rejected' ? 'red' : 'peach';
  return `<span class="pill ${color}"><span class="dot s" style="background:var(--${color})"></span>${esc(d || 'no decision')}</span>`;
}

// 7. How did it turn out? The newest report in numbers, and where to start reading.
function resultCard(topic) {
  const atts = topic.attempts || [];
  if (!atts.length) return '';
  const a = atts[0];
  const r = a.risks || {};
  const stat = (n, label, color) => `<div class="stat${n && color ? ` ${color}` : ''}"><span class="stat-n">${n ?? '–'}</span><span class="stat-l">${label}</span></div>`;
  const risks = [['high', 'red'], ['medium', 'peach'], ['low', ''], ['other', '']].filter(([s]) => r[s])
    .map(([s, c]) => `<span class="pill ${c} sev">${r[s]} ${s === 'other' ? 'unrated' : s}</span>`).join(' ');
  const look = (a.look_first || []).map((x) => `<li class="wrap"><span class="mono">${dash(x.location)}</span>${x.why ? `<br><span class="desc">${md(x.why)}</span>` : ''}</li>`).join('');
  const older = atts.slice(1).map((x) => `<a class="chip" href="${reportHref(topic.name, x.n)}" data-k="old-${x.n}"><span class="dot s" style="background:var(--${x.decision === 'approved' ? 'green' : x.decision === 'rejected' ? 'red' : 'peach'})"></span>#${esc(x.n)} ${esc(x.decision || 'pending')}${x.ac_total != null ? ` · ${esc(x.ac_pass ?? '–')}/${esc(x.ac_total)}` : ''}</a>`).join('');
  const stale = topic.attempt != null && a.n !== topic.attempt;
  return `<section class="card pad" aria-labelledby="res-h"><h2 id="res-h">Result of attempt ${esc(a.n)} ${decisionPill(a)}${stale ? `<span class="desc h-note">attempt ${esc(topic.attempt)} is still being built</span>` : ''}</h2>
    <div class="stats">${stat(a.ac_pass, 'pass', 'green')}${stat(a.ac_fail, 'fail', 'red')}${stat(a.ac_unverified, 'not verified', 'peach')}<div class="stat of"><span class="stat-l">of ${a.ac_total ?? '–'} criteria</span>${risks ? `<span class="risk-line"><span class="stat-l">Risks</span> ${risks}</span>` : '<span class="stat-l">No risks reported</span>'}</div></div>
    ${a.summary ? `<p class="wrap">${md(a.summary)}</p>` : ''}
    ${(a.not_verified || []).length ? `<div><h3>Not verified</h3><ul class="list">${a.not_verified.map((x) => `<li class="wrap">${md(x)}</li>`).join('')}</ul></div>` : ''}
    ${a.feedback ? `<div><div class="desc">Your feedback</div><div class="quote">${esc(a.feedback)}</div></div>` : ''}
    ${look ? `<div><h3>Look here first</h3><ol class="list look">${look}</ol></div>` : ''}
    <div class="actions"><a class="btn${a.decision === 'pending' || !a.decision ? ' primary' : ''}" href="${reportHref(topic.name, a.n)}" data-k="res-open">Open the full report</a>${older}</div></section>`;
}

// 6. What happened so far, as events and not as log lines.
const KIND = { you: ['You', 'mauve'], fix: ['Fix', 'peach'], issue: ['Problem', 'red'], result: ['Result', 'green'], report: ['Report', 'green'], note: ['', ''], progress: ['', ''] };
function eventText(e) {
  if (e.kind !== 'progress') return md(e.text);
  const list = (xs) => (xs.length > 6 ? `${xs.slice(0, 6).map(esc).join(', ')} and ${xs.length - 6} more` : xs.map(esc).join(', '));
  const parts = [];
  if (e.started.length) parts.push(`started ${list(e.started)}`);
  if (e.done.length) parts.push(`finished ${list(e.done)}`);
  const merged = e.merged.filter((x) => !e.done.includes(x));
  if (merged.length) parts.push(`merged ${list(merged)}`);
  const s = parts.join(' · ');
  return s.charAt(0).toUpperCase() + s.slice(1);
}
function timelineCard(topic) {
  const evs = topic.timeline || [];
  let day = null;
  const item = (e) => {
    const d = new Date(e.time);
    const dayKey = isNaN(d) ? '' : d.toLocaleDateString([], { month: 'short', day: 'numeric' });
    const head = dayKey && dayKey !== day ? `<li class="tl-day">${esc(dayKey)}</li>` : '';
    day = dayKey || day;
    const [label, color] = KIND[e.kind] || KIND.note;
    return `${head}<li class="tl tl-${e.kind}"><span class="tl-time">${hhmm(e.time)}</span><span class="dot${color ? '' : ' s'}" style="background:var(--${color || 's1'})" aria-hidden="true"></span>
      <div class="tl-text wrap">${label ? `<span class="tl-kind ${color}">${label}</span> ` : ''}${eventText(e)}</div></li>`;
  };
  const first = evs.slice(0, 14).map(item).join('');
  const rest = evs.slice(14).map(item).join('');
  const k = `${topic.name}/timeline-more`;
  return `<section class="card pad" aria-labelledby="tl-h"><h2 id="tl-h">What happened <span class="desc h-note">newest first</span></h2>
    ${evs.length ? `<ol class="timeline">${first}</ol>${rest ? `<details class="fold" data-k="${esc(k)}"${openDetails.get(k) ? ' open' : ''}><summary>${ICON.chev}<span>Earlier · ${evs.length - 14}</span></summary><ol class="timeline">${rest}</ol></details>` : ''}`
      : '<p class="desc">Nothing is logged yet.</p>'}</section>`;
}

function taskStatus(t) {
  if (t.pane && t.pane.state === 'permission') return '<span class="pill peach">waiting on you</span>';
  if (t.pane && t.pane.state === 'quiet') return '<span class="pill peach">no new output</span>';
  switch (t.status) {
    case 'running': return '<span class="pill blue">running</span>';
    case 'done': return `<span class="pill green">done${t.merged === 'yes' ? ' · merged' : ''}</span>`;
    case 'blocked': return '<span class="pill red">blocked</span>';
    case 'todo': return `<span class="pill">todo${t.after && t.after !== '-' ? ` · after ${esc(t.after)}` : ''}</span>`;
    default: return `<span class="pill">${dash(t.status)}</span>`;
  }
}
function workDir(topic, t) {
  const r = (topic.repos || []).find((x) => x.repo === t.repo);
  const repo = t.repo ? `${esc(t.repo)}/` : '–';
  const started = t.status !== 'todo';
  // A parallel task works in its own worktree, on the branch <topic branch>--<id>. Show the whole name.
  if (t.parallel === 'yes' && started) return `${repo} · wt/${esc(t.id)}${r && r.branch ? ` · ${esc(r.branch)}--${esc(t.id)}` : ''}`;
  return `${repo}${r && r.branch && started ? ` · ${esc(r.branch)}` : ''}`;
}
function paneCell(t) {
  if (!t.pane) return `<td class="sub">${t.status === 'done' ? 'closed' : '–'}</td>`;
  if (!rexOn() || t.pane.state === 'gone') return `<td class="sub mono">${esc(t.pane.name || shortId(t.pane.id))}${t.pane.state === 'gone' ? ' (gone)' : ''}</td>`;
  return `<td class="pane-cell"><button type="button" class="linkbtn" data-act="focus" data-id="${esc(t.pane.id)}" data-name="${esc(t.pane.name)}" data-k="tp-${esc(t.id)}" aria-label="Jump to pane ${esc(t.pane.name)}">${esc(t.pane.name || shortId(t.pane.id))}</button></td>`;
}
// What a task is: one line under its row, and the brief, requirements, files and result when opened.
function taskAbout(topic, t) {
  const reqs = t.requirements || [];
  const line = t.title || t.summary || (t.reqs ? `Covers ${t.reqs}` : '');
  const parts = [];
  if (t.brief) {
    parts.push(`<div class="td-sec"><h4>Brief <span class="desc">${t.brief_source === 'planner' ? 'from the planner' : 'as given to the agent'}</span></h4>
      <div class="td-pre">${esc(t.brief)}</div></div>`);
  }
  if (reqs.length) {
    parts.push(`<div class="td-sec"><h4>Requirements</h4>${reqs.map((r) => `<div class="td-req">
      <div><span class="mono">${esc(r.id)}</span>${r.title ? ` ${esc(r.title)}` : ''}</div>
      ${r.acs.length ? `<ul>${r.acs.map((a) => `<li><span class="mono sub">${esc(a.id)}</span>${a.text ? ` ${esc(a.text)}` : ''}</li>`).join('')}</ul>` : ''}</div>`).join('')}</div>`);
  }
  const facts = [['Owns', t.owns], ['After', t.after], ['Repository', t.repo]].filter(([, v]) => v);
  if (facts.length) {
    parts.push(`<div class="td-sec"><h4>Scope</h4><dl class="td-facts">${facts.map(([k, v]) => `<dt>${k}</dt><dd class="mono">${esc(v)}</dd>`).join('')}</dl></div>`);
  }
  const res = t.result;
  if (res && (res.status || res.per_ac.length || res.root_cause || res.not_done)) {
    parts.push(`<div class="td-sec"><h4>Result <span class="desc">${res.status ? `work file says ${esc(res.status)}` : 'work file has no STATUS yet'}</span></h4>
      ${res.root_cause ? `<div class="td-pre">Root cause: ${esc(res.root_cause)}</div>` : ''}
      ${res.per_ac.length ? `<ul class="td-lines">${res.per_ac.map((l) => `<li>${esc(l)}</li>`).join('')}</ul>` : ''}
      ${res.not_done ? `<div class="td-pre">Not done: ${esc(res.not_done)}</div>` : ''}</div>`);
  }
  if (!line && !parts.length) return '';
  const k = `${topic.name}/task-${t.id}`;
  const isOpen = openDetails.has(k) ? openDetails.get(k) : false;
  return `<tr class="task-about"><td colspan="8"><details data-k="${esc(k)}"${isOpen ? ' open' : ''}>
    <summary>${ICON.chev}<span class="task-line">${esc(line || 'Details')}</span></summary>
    <div class="task-detail">${parts.join('') || '<p class="desc">Nothing more is written down for this task.</p>'}</div></details></td></tr>`;
}
function taskTable(topic) {
  const tasks = topic.tasks || [];
  if (!tasks.length) return '<p class="desc">No tasks yet. The planner writes the task table in the plan phase.</p>';
  const rows = tasks.map((t) => { const about = taskAbout(topic, t); return `<tr${about ? ' class="has-about"' : ''}>
    <th scope="row" class="mono">${esc(t.id)}</th>
    <td>${dash(t.agent)}</td>
    <td class="mono">${t.model || t.effort ? `${dash(t.model)} / ${dash(t.effort)}` : '–'}</td>
    <td>${taskStatus(t)}</td>
    <td class="mono sub grow">${workDir(topic, t)}</td>
    <td>${t.status === 'running' && t.started_at ? `<span data-started="${esc(t.started_at)}">${elapsed(t.started_at)}</span>` : '–'}</td>
    <td class="nowrap">${t.usage ? `${dur(t.usage.seconds)} · ${costOf(t.usage)}${t.usage.runs > 1 ? ` <span class="sub">· ${t.usage.runs} runs</span>` : ''}` : '–'}</td>
    ${paneCell(t)}</tr>${about}`; }).join('');
  return `<div class="tbl-wrap" tabindex="0" role="region" aria-label="Tasks, scrolls sideways"><table class="t fit" style="min-width:780px">
    <thead><tr><th scope="col">Task</th><th scope="col">Agent</th><th scope="col">Model / effort</th>
    <th scope="col">Status</th><th scope="col" class="grow"><span>Working dir · branch</span></th><th scope="col">Elapsed</th><th scope="col">Time · cost</th><th scope="col">Pane</th></tr></thead>
    <tbody>${rows}</tbody></table></div>`;
}

function panesList(topic) {
  const panes = topic.panes || [];
  const dotColor = { working: 'var(--blue)', permission: 'var(--peach)', quiet: 'var(--peach)', gone: 'var(--s1)', unknown: 'var(--s1)' };
  const label = { working: 'working', permission: 'permission prompt', quiet: 'no new output', gone: 'gone', unknown: 'unknown' };
  const items = panes.map((p, i) => `<div class="pane">
    <div class="pane-top"><span class="dot" style="background:${dotColor[p.state] || 'var(--s1)'}"></span>
      ${rexOn() && p.state !== 'gone' ? `<button type="button" class="linkbtn mono" data-act="focus" data-id="${esc(p.id)}" data-name="${esc(p.name)}" data-k="pane-${i}" aria-label="Jump to pane ${esc(p.name)}">${esc(p.name || shortId(p.id))}</button>`
        : `<span class="mono" style="min-height:44px;display:inline-flex;align-items:center">${esc(p.name || shortId(p.id))}</span>`}
      <span class="desc push">${esc(label[p.state] || p.state || 'unknown')}${p.state === 'quiet' && p.quiet_since ? ` for <span data-started="${esc(p.quiet_since)}">${elapsed(p.quiet_since)}</span>` : ''}</span></div>
    ${p.last_line ? `<div class="mono last">› ${esc(p.last_line)}</div>` : ''}</div>`).join('');
  return `${rexOn() ? '' : '<p class="desc">rex is not available here, so pane state is unknown and pane actions are hidden.</p>'}
    ${items ? `<div class="panes">${items}</div>` : '<p class="desc">This topic has no open panes.</p>'}`;
}

// Everything the orchestrator needs and a person rarely does: IDs, agents, models, branches, panes, raw log.
function detailsCard(topic) {
  const fold = (id, title, note, body) => {
    const k = `${topic.name}/more-${id}`;
    return `<details data-k="${esc(k)}"${openDetails.get(k) ? ' open' : ''}><summary>${ICON.chev}<span class="fold-t">${title}</span><span class="desc">${note}</span></summary><div class="more-body">${body}</div></details>`;
  };
  const tasks = topic.tasks || [];
  const live = (topic.panes || []).filter((p) => ['working', 'permission', 'quiet'].includes(p.state)).length;
  const repos = (topic.repos || []).map((r) => `<dt>${dash(r.repo)}</dt><dd class="mono">${dash(r.branch)}${r.base ? ` · from ${esc(r.base)}` : ''}${r.approved_tree ? ` · approved tree ${esc(r.approved_tree)}` : ''}</dd>`).join('');
  const facts = `<dl class="td-facts">
    <dt>Phase</dt><dd class="mono">${dash(topic.phase)}</dd><dt>Scale</dt><dd class="mono">${dash(topic.scale)}</dd>
    <dt>Attempt</dt><dd class="mono">${dash(topic.attempt)} / ${dash(topic.max_attempts)}</dd><dt>Fix round</dt><dd class="mono">${dash(topic.fix_round)} / ${dash(topic.max_fix_rounds)}</dd>
    <dt>Spec</dt><dd class="mono">${dash(topic.spec_status)}</dd><dt>Next (STATE.md)</dt><dd>${dash(topic.next)}</dd>
    <dt>Updated</dt><dd class="mono">${dash(topic.updated)}</dd>${repos}</dl>`;
  const log = (topic.log || []);
  return `<section class="card more" aria-labelledby="more-h"><div class="card-h"><h2 id="more-h">For the orchestrator</h2><span class="desc">IDs, agents, models, branches, panes, the raw log</span></div>
    ${fold('tasks', 'Task table', `${tasks.length} task${tasks.length === 1 ? '' : 's'} · brief, requirements, files and result per task`, taskTable(topic))}
    ${fold('panes', 'Open panes', rexOn() ? `${live} live` : 'rex is not available', panesList(topic))}
    ${fold('state', 'Run state', [topic.phase, topic.scale && topic.scale !== '-' ? `scale ${topic.scale}` : null, headerBranch(topic)].filter(Boolean).map(esc).join(' · '), facts)}
    ${fold('log', 'Raw log', `LOG.md, newest ${log.length} lines`, log.length ? `<div class="mono log">${log.map((l) => `<div class="wrap"><span>${hhmm(l.time)}</span> ${esc(l.phase)} ${esc(l.event)}</div>`).join('')}</div>` : '<p class="desc">LOG.md is empty.</p>')}
  </section>`;
}

// The report gate of scripts/check.py: does the report still match the verifier's result and the code?
function checkNotice(topic) {
  const c = topic && topic.check;
  if (!c || c.ok) return '';
  return `<section class="card pad errors" aria-labelledby="chk-h"><h2 id="chk-h">This report does not pass the report check</h2>
    <p class="wrap">It no longer matches the verifier's result or the current code. Have the orchestrator verify again before you approve.</p>
    <ul class="list">${c.problems.map((e) => `<li class="mono wrap">${esc(e)}</li>`).join('')}</ul></section>`;
}

function errorsCard(topic) {
  if (!topic.errors || !topic.errors.length) return '';
  return `<section class="card pad errors" aria-labelledby="err-h"><h2 id="err-h">Some files could not be read</h2>
    <ul class="list">${topic.errors.map((e) => `<li class="mono wrap">${esc(e)}</li>`).join('')}</ul></section>`;
}

function headerBranch(topic) {
  const b = [...new Set((topic.repos || []).map((r) => r.branch).filter(Boolean))];
  return b.join(', ');
}

// ---------- views ----------
// A topic, in the order a person asks: is anything waiting on me, what is this, where is it, what is being done,
// what is left, what happened, how did it turn out. What only the orchestrator needs is folded at the end.
function dashboardView(name) {
  const topic = findTopic(name);
  if (!topic) {
    const none = !(S.topics || []).length;
    return `<main class="main" id="main">
      <header class="head"><div class="head-l"><h1>${none ? 'No topics yet' : 'Topic not found'}</h1>
        <div class="desc">${none ? 'Start one in a Claude session with <span class="mono">/the-factory:spec &lt;topic&gt;</span>. It shows up here as soon as its STATE.md exists.'
          : `There is no topic named <span class="mono">${esc(name)}</span> in this home.`}</div></div>${themeButton()}</header>
    </main>`;
  }
  // The newest report leads when it is about the attempt in hand; while a later attempt is being built, the plan does.
  const current = (topic.attempts || []).length && topic.attempts[0].n === topic.attempt;
  // Before there is a plan or a report the events are all there is, so they take the whole width.
  const body = nowCard(topic) + (current ? resultCard(topic) + planCard(topic) : planCard(topic) + resultCard(topic)) + usageCard(topic);
  return `<main class="main" id="main">
    <header class="head"><div class="head-l"><h1>${esc(topic.name)}</h1></div>${themeButton()}</header>
    ${errorsCard(topic)}${needCard(topic)}
    <div class="overview">${goalCard(topic)}${whereCard(topic)}</div>
    ${body ? `<div class="cols">
      <div class="col-main">${body}</div>
      <aside class="col-side" aria-label="What happened">${timelineCard(topic)}</aside>
    </div>` : timelineCard(topic)}
    ${detailsCard(topic)}
    <footer class="desc">Reads .the-factory/*/spec.md, STATE.md, LOG.md, usage.jsonl, attempts/*.md, work/ and rex. Writes nothing: approve and feedback are copied for you to send in the orchestrator session.</footer>
  </main>`;
}

const verdictPill = (v) => {
  const u = String(v || '').toUpperCase();
  const c = u === 'PASS' ? 'green' : u === 'FAIL' ? 'red' : 'peach';
  return `<span class="pill ${c}">${dash(v)}</span>`;
};
const normVerdict = (v) => String(v || '').toUpperCase().replace(/[\s_-]+/g, ' ').trim();

function compareCell(ac, prev) {
  if (!prev || prev.error) return '<td class="sub">–</td>';
  const p = (prev.acs || []).find((x) => x.id === ac.id);
  if (!p) return '<td class="was">new</td>';
  if (normVerdict(p.verdict) === normVerdict(ac.verdict)) return '<td class="sub">same</td>';
  const now = normVerdict(ac.verdict);
  return `<td class="was ${now === 'PASS' ? 'up' : now === 'FAIL' ? 'down' : ''}">was ${esc(normVerdict(p.verdict) === 'NOT VERIFIED' ? 'UNVERIFIED' : normVerdict(p.verdict))}</td>`;
}
function compareNote(r, prev, topic) {
  if (!prev) return '<div class="note">Loading attempt ' + (r.n - 1) + '…</div>';
  if (prev.error) return `<div class="note">Could not load attempt ${r.n - 1}: ${esc(prev.error)}</div>`;
  const changed = [];
  const added = [];
  (r.acs || []).forEach((ac) => {
    const p = (prev.acs || []).find((x) => x.id === ac.id);
    if (!p) added.push(ac.id);
    else if (normVerdict(p.verdict) !== normVerdict(ac.verdict)) changed.push(`${ac.id} ${normVerdict(p.verdict)} → ${normVerdict(ac.verdict)}`);
  });
  const prevAtt = (topic && topic.attempts || []).find((a) => a.n === r.n - 1);
  const parts = [`Since #${r.n - 1}: ${changed.length ? changed.map(esc).join(', ') : 'no verdict changed'}.`];
  if (added.length) parts.push(`New criteria: ${added.map(esc).join(', ')}.`);
  const fb = (prevAtt && prevAtt.feedback) || prev.feedback;
  if (fb) parts.push(`Feedback on #${r.n - 1}: “${esc(fb)}”`);
  return `<div class="note wrap">${parts.join(' ')}</div>`;
}

const SEVERITY = { high: 0, 높음: 0, medium: 1, 중간: 1, low: 2, 낮음: 2 };
function splitRisk(x) {
  const m = /^\s*(high|medium|low|높음|중간|낮음)\b[\s:·-]*/i.exec(String(x)) || /^\s*(높음|중간|낮음)[\s:·-]*/.exec(String(x));
  return m ? { rank: SEVERITY[m[1].toLowerCase()], sev: m[1], text: String(x).slice(m[0].length) } : { rank: 3, sev: null, text: String(x) };
}
function riskItems(items) {
  return (items || []).map(splitRisk).sort((a, b) => a.rank - b.rank);
}
const riskRender = (r) => `${r.sev ? `<span class="pill ${['red', 'peach', ''][r.rank]} sev">${esc(r.sev)}</span> ` : ''}${md(r.text)}`;

// Review notes: what the verifier saw by reading. `Consider:` first; none of them is a verdict.
const NOTE_RANK = { consider: 0, nit: 1, fyi: 2 };
function noteItems(items) {
  return (items || []).map((x) => {
    const m = /^\s*(consider|nit|fyi)\s*:\s*/i.exec(String(x));
    return m ? { rank: NOTE_RANK[m[1].toLowerCase()], label: m[1], text: String(x).slice(m[0].length) } : { rank: 3, label: null, text: String(x) };
  }).filter((x) => x.label || !/^(none|없음)\.?$/i.test(x.text.trim())).sort((a, b) => a.rank - b.rank);
}
const noteRender = (x) => `${x.label ? `<span class="pill ${x.rank === 0 ? 'peach' : ''} sev">${esc(x.label)}</span> ` : ''}${md(x.text)}`;

function listSection(id, title, items, empty, render = (x) => md(x)) {
  return `<section class="card pad" aria-labelledby="${id}"><h2 id="${id}">${title}</h2>
    ${items && items.length ? `<ul class="list">${items.map((x) => `<li class="wrap">${render(x)}</li>`).join('')}</ul>` : `<p class="desc">${empty}</p>`}</section>`;
}

function reportView(name, n) {
  const topic = findTopic(name);
  const key = `${name}/${n}`;
  const r = reports.get(key);
  const crumbs = `<div class="head"><nav aria-label="Breadcrumb" class="crumbs"><a href="${topicHref(name)}">Dashboard</a><span aria-hidden="true">/</span><span>${esc(name)}</span><span aria-hidden="true">/</span><span aria-current="page">Attempt ${esc(n)}</span></nav>${themeButton()}</div>`;
  if (!r || r.error) {
    return `<main class="main" id="main">${crumbs}<section class="card pad"><h1 style="font-size:20px">${r ? 'Report not available' : 'Loading report…'}</h1>
      ${r ? `<p class="desc">${esc(r.error)}</p><p><a href="${topicHref(name)}">Back to ${esc(name)}</a></p>` : ''}</section></main>`;
  }
  const pending = !r.decision || r.decision === 'pending';
  const notes = noteItems(r.review_notes);
  // The check describes the topic's current attempt only; an older report is history.
  const check = pending && topic && String(topic.attempt) === String(r.n) ? topic.check : null;
  const atts = (topic && topic.attempts || []).slice().sort((a, b) => a.n - b.n);
  const chips = atts.map((a) => {
    const color = a.decision === 'approved' ? 'green' : a.decision === 'rejected' ? 'red' : 'peach';
    const cur = a.n === r.n;
    return `<a class="chip" href="${reportHref(name, a.n)}"${cur ? ' aria-current="page"' : ''} data-k="chip-${a.n}">${cur ? '' : `<span class="dot s" style="background:var(--${color})"></span>`}#${esc(a.n)} ${esc(a.decision || 'pending')}${a.ac_total != null ? ` · ${esc(a.ac_pass ?? '–')}/${esc(a.ac_total)}` : ''}</a>`;
  }).join('');
  const cmp = compareOn.has(key);
  const prev = r.n > 1 ? reports.get(`${name}/${r.n - 1}`) : null;
  const repoNames = (r.repos || []).map((x) => x.repo).filter(Boolean);
  const acRows = (r.acs || []).map((ac) => `<tr><th scope="row" class="mono">${esc(ac.id)}</th><td>${dash(ac.repo)}</td><td>${verdictPill(ac.verdict)}</td>
    <td class="mono sub grow">${md(ac.evidence)}</td>${cmp ? compareCell(ac, prev) : ''}</tr>`).join('');
  const prevN = r.n - 1;

  // Pending: the decision is the last card of the side column, so it is the last thing on the page at every
  // width (the side column goes under the main one when the window is narrow). Deciding ends the reading.
  // Decided: the decision and its feedback lead the page instead.
  const decisionCard = pending
    ? `<section class="card pad decision" aria-labelledby="dc-h"><h2 id="dc-h">Decision</h2>
        ${check ? `<p class="${check.ok ? 'desc' : 'field-err'} wrap">${check.ok ? 'Report check passed: the table matches the verifier\'s result and the header matches the current code.' : 'Report check failed. See the top of this page.'}</p>` : ''}
        <div class="actions">
          <button type="button" class="btn" data-act="feedback" data-topic="${esc(name)}" data-n="${esc(r.n)}" data-k="bar-fb">Give feedback</button>
          <button type="button" class="btn primary" data-act="approve" data-topic="${esc(name)}" data-n="${esc(r.n)}" data-k="bar-ap">Approve</button></div></section>`
    : '';
  const decided = pending ? '' : `<div class="decided wrap"><div><strong>Decision recorded: ${esc(r.decision)}</strong>${r.approved_trees ? ` · trees <span class="mono">${esc(r.approved_trees)}</span>` : ''}</div>
      ${r.feedback ? `<div class="quote">“${esc(r.feedback)}”</div>` : ''}</div>`;

  return `<main class="main report" id="main">
    ${crumbs}
    <header class="head-l" style="gap:10px">
      <h1>${esc(name)} · Attempt ${esc(r.n)}</h1>
      <div class="desc" style="display:flex;flex-wrap:wrap;align-items:center;gap:6px 10px">
        <span class="pill ${pending ? 'peach' : r.decision === 'approved' ? 'green' : 'red'}"><span class="dot s" style="background:var(--${pending ? 'peach' : r.decision === 'approved' ? 'green' : 'red'})"></span>decision ${esc(r.decision || 'pending')}</span>
        <span>${[r.scale && r.scale !== '-' ? `scale ${esc(r.scale)}` : null, repoNames.map(esc).join(', ') || null, [...new Set((r.repos || []).map((x) => x.branch).filter(Boolean))].map(esc).join(', ') || null, r.change ? esc(r.change) : null].filter(Boolean).join(' · ')}</span></div>
      <div class="chips">${chips}${r.n > 1 ? `<button type="button" class="btn small" data-act="compare" data-k="cmp" aria-pressed="${cmp}">Compare with #${prevN}</button>` : ''}</div>
      ${decided}
      ${cmp ? compareNote(r, prev, topic) : ''}
    </header>
    ${check ? checkNotice(topic) : ''}
    <div class="cols">
      <div class="col-main">
        <section class="card pad" aria-labelledby="sum-h"><h2 id="sum-h">Summary</h2><p class="wrap" style="line-height:1.6">${md(r.summary)}</p></section>
        <section class="card" aria-labelledby="ac-h"><div class="card-h"><h2 id="ac-h">Acceptance criteria</h2><span class="desc">copied from the verifier, unedited</span></div>
          ${acRows ? `<div class="tbl-wrap" tabindex="0" role="region" aria-label="Acceptance criteria, scrolls sideways"><table class="t fit" style="min-width:520px"><thead><tr><th scope="col">AC</th><th scope="col">Repo</th><th scope="col">Verdict</th><th scope="col" class="grow"><span>Evidence</span></th>${cmp ? `<th scope="col">vs #${prevN}</th>` : ''}</tr></thead><tbody>${acRows}</tbody></table></div>`
            : '<p class="empty desc">The report has no acceptance criteria table.</p>'}</section>
        ${listSection('nv-h', 'Not verified', r.not_verified, 'Everything was verified.')}
        ${listSection('as-h', 'Assumptions and deviations', r.assumptions, 'None reported.')}
        ${notes.length ? listSection('rn-h', 'Review notes <span class="desc h-note">seen by reading, not verdicts</span>', notes, '', noteRender) : ''}
      </div>
      <aside class="col-side" aria-label="Checks, risks and where to look">
        ${listSection('ck-h', 'Checks only you can do', r.human_checks, 'None listed.')}
        ${listSection('rk-h', 'Risks', riskItems(r.risks), 'No risks reported.', riskRender)}
        ${listSection('lf-h', 'Where to look first', r.look_first, 'Nothing listed.', (x) => `<span class="mono">${dash(x.location)}</span><br><span class="desc">${md(x.why || '')}</span>`)}
        <section class="card pad" aria-labelledby="sm-h"><h2 id="sm-h">Simplification</h2><div class="wrap">${md(r.simplification)}</div></section>
        ${decisionCard}
      </aside>
    </div>
  </main>`;
}

// ---------- render ----------
function render() {
  const app = $('#app');
  if (!S) { app.innerHTML = `<main class="main"><p class="desc">${offline ? 'Waiting for the dashboard server…' : 'Loading…'}</p></main>`; return; }
  const rt = route();
  const name = rt.topic || defaultTopic();
  // Keep the reader where they were: scroll, focus and horizontal table scroll survive a re-render.
  const y = window.scrollY;
  const focusK = document.activeElement && document.activeElement.closest && document.activeElement.closest('[data-k]');
  const fk = focusK && app.contains(focusK) ? focusK.dataset.k : null;
  const xs = [...app.querySelectorAll('.tbl-wrap')].map((el) => el.scrollLeft);
  app.innerHTML = sidebar(name) + (rt.view === 'report' ? reportView(rt.topic, rt.n) : dashboardView(name));
  [...app.querySelectorAll('.tbl-wrap')].forEach((el, i) => { if (xs[i]) el.scrollLeft = xs[i]; });
  if (fk) { const el = app.querySelector(`[data-k="${CSS.escape(fk)}"]`); if (el) el.focus({ preventScroll: true }); }
  window.scrollTo(0, y);
  document.title = rt.view === 'report' ? `Attempt ${rt.n} report · ${rt.topic}` : `${name || 'the-factory'} · the-factory dashboard`;
}

function tick() {
  document.querySelectorAll('[data-started]').forEach((el) => { el.textContent = elapsed(el.dataset.started); });
}

async function loadReport(topic, n, force) {
  const key = `${topic}/${n}`;
  if (reports.has(key) && !force) return;
  try { reports.set(key, await api.attempt(topic, n)); } catch (e) { reports.set(key, { error: e.message }); }
  render();
}

function applyState(s) {
  S = s;
  if (MOCK && s.generated_at) mockOffset = Date.now() - Date.parse(s.generated_at);
  // A report that changed on disk (decision recorded, re-verified) is fetched again.
  (s.topics || []).forEach((t) => (t.attempts || []).forEach((a) => {
    const k = `${t.name}/${a.n}`;
    const sig = JSON.stringify(a);
    if (attemptSig.has(k) && attemptSig.get(k) !== sig && reports.has(k)) reports.delete(k);
    attemptSig.set(k, sig);
  }));
  render();
  const rt = route();
  if (rt.view === 'report') {
    loadReport(rt.topic, rt.n);
    if (compareOn.has(`${rt.topic}/${rt.n}`)) loadReport(rt.topic, rt.n - 1);
  }
}

function setOffline(on) {
  offline = on;
  const b = $('#banner');
  b.hidden = !on;
  b.textContent = on ? 'The dashboard server is unreachable. Retrying… What you see may be out of date.' : '';
  if (!S) render();
}

function connect() {
  if (MOCK) {
    api.state().then(applyState, (e) => { setOffline(true); $('#banner').textContent = `Mock data could not be loaded: ${e.message}`; });
    return;
  }
  const es = new EventSource('/api/events');
  es.addEventListener('state', (ev) => {
    setOffline(false);
    try { applyState(JSON.parse(ev.data)); } catch (e) { toast('Received state that could not be read.', true); }
  });
  es.onopen = () => setOffline(false);
  es.onerror = () => {
    setOffline(true);
    // The browser retries on its own unless the connection was refused outright.
    if (es.readyState === EventSource.CLOSED) { es.close(); setTimeout(connect, 3000); }
  };
}

// ---------- modals ----------
let modalOpener = null;
function openModal(html) {
  modalOpener = document.activeElement;
  const root = $('#modal-root');
  root.innerHTML = `<div class="scrim" data-act="scrim">${html}</div>`;
  const dlg = $('[role="dialog"]', root);
  const first = dlg.querySelector('textarea, select, button.primary, button');
  (first || dlg).focus();
}
function closeModal() {
  $('#modal-root').innerHTML = '';
  if (modalOpener && document.contains(modalOpener)) modalOpener.focus();
  else {
    const k = modalOpener && modalOpener.dataset && modalOpener.dataset.k;
    const el = k && document.querySelector(`[data-k="${CSS.escape(k)}"]`);
    if (el) el.focus();
  }
  modalOpener = null;
}
function modalStatus(msg) { const el = $('#m-status'); if (el) el.textContent = msg; }

function panePicker(topic) {
  if (!rexOn()) return '<p class="desc notice">rex is not available, so the dashboard cannot focus a pane. Switch to the orchestrator session yourself.</p>';
  const blocks = S.rex.blocks || [];
  if (!blocks.length) return '<p class="desc notice">rex lists no panes. Switch to the orchestrator session yourself.</p>';
  const saved = store.get(`factory.orch.${topic}`);
  const sel = blocks.some((b) => b.id === saved) ? saved : blocks[0].id;
  return `<div class="field"><label for="orch" class="desc">Orchestrator pane (remembered for ${esc(topic)})</label>
    <select id="orch" data-topic="${esc(topic)}">${blocks.map((b) => `<option value="${esc(b.id)}"${b.id === sel ? ' selected' : ''}>${esc(b.label || 'pane')} · ${esc(shortId(b.id))}</option>`).join('')}</select></div>`;
}
function chosenPane() {
  const s = $('#orch');
  if (!s) return null;
  return { id: s.value, name: s.options[s.selectedIndex].text };
}

function approveModal(topic, n) {
  const t = findTopic(topic);
  const a = (t && t.attempts || []).find((x) => String(x.n) === String(n));
  const rep = reports.get(`${topic}/${n}`);
  const facts = [];
  if (a && a.ac_total != null) facts.push(`${a.ac_pass ?? '–'} of ${a.ac_total} criteria pass${a.ac_fail ? `, ${a.ac_fail} fail` : ''}${a.ac_unverified ? `, ${a.ac_unverified} not verified` : ''}`);
  const trees = ((rep && rep.repos) || []).filter((x) => x.tree).map((x) => `<span class="mono">${esc(String(x.tree).slice(0, 7))}</span> (${esc(x.repo)})`);
  if (trees.length) facts.push(`records trees ${trees.join(' and ')}`);
  const canGo = rexOn() && (S.rex.blocks || []).length;
  openModal(`<div class="dialog" role="dialog" aria-modal="true" aria-labelledby="m-h" aria-describedby="m-d">
    <h2 id="m-h">Approve attempt ${esc(n)} · ${esc(topic)}</h2>
    <p id="m-d" class="desc">Type this line in the orchestrator session for ${esc(topic)} and send it. The dashboard does not send anything: you paste and send. Approval counts only when you type it there.</p>
    ${facts.length ? `<p class="facts wrap">You are approving: ${facts.join(' · ')}.</p>` : ''}
    <div class="copyline"><code id="m-line">approve</code><button type="button" class="btn${canGo ? '' : ' primary'}" data-act="copy-line">Copy</button></div>
    ${panePicker(topic)}
    <p id="m-status" class="desc" role="status" aria-live="polite"></p>
    <div class="foot"><button type="button" class="btn" data-act="close">Close</button>
      ${canGo ? '<button type="button" class="btn primary" data-act="go-orch">Go to orchestrator pane</button>' : ''}</div></div>`);
}
function feedbackModal(topic, n) {
  const canFocus = rexOn() && (S.rex.blocks || []).length;
  openModal(`<div class="dialog" role="dialog" aria-modal="true" aria-labelledby="m-h" aria-describedby="m-d">
    <h2 id="m-h">Feedback on attempt ${esc(n)} · ${esc(topic)}</h2>
    <p id="m-d" class="desc notice">The dashboard does not send anything. ${canFocus ? 'The button copies your feedback and focuses the orchestrator pane;' : 'The button copies your feedback;'} you paste it there and send it.</p>
    <div class="field"><label for="fb">Your feedback</label>
      <textarea id="fb" rows="5" data-topic="${esc(topic)}" aria-describedby="fb-hint fb-err">${esc(drafts.get(topic) || '')}</textarea>
      <p id="fb-err" class="field-err" hidden></p>
      <p id="fb-hint" class="desc">The orchestrator decides whether this is a spec change (back to /the-factory:spec) or an implementation defect (next attempt).</p></div>
    ${panePicker(topic)}
    <p id="m-status" class="desc" role="status" aria-live="polite"></p>
    <div class="foot"><button type="button" class="btn" data-act="close">Cancel</button>
      <button type="button" class="btn primary" data-act="send-fb">${canFocus ? 'Copy and go to pane' : 'Copy feedback'}</button></div></div>`);
}
function specModal(topic) {
  openModal(`<div class="dialog" role="dialog" aria-modal="true" aria-labelledby="m-h" aria-describedby="m-d">
    <h2 id="m-h">Answer the interview · ${esc(topic)}</h2>
    <p id="m-d" class="desc">The questions are asked in the session running <span class="mono">/the-factory:spec ${esc(topic)}</span>. Answer them there; the dashboard does not send anything.</p>
    ${panePicker(topic)}
    <p id="m-status" class="desc" role="status" aria-live="polite"></p>
    <div class="foot"><button type="button" class="btn" data-act="close">Close</button>
      ${rexOn() && (S.rex.blocks || []).length ? '<button type="button" class="btn primary" data-act="go-orch">Go to that pane</button>' : ''}</div></div>`);
}

async function copy(text) {
  try { await navigator.clipboard.writeText(text); return true; } catch (e) { return false; }
}

// ---------- events ----------
document.addEventListener('click', async (ev) => {
  const el = ev.target.closest('[data-act]');
  if (!el) return;
  const act = el.dataset.act;
  if (act === 'scrim') { if (ev.target === el) closeModal(); return; }
  if (act === 'skip') return focusHeading();
  if (act === 'theme') return toggleTheme();
  if (act === 'focus') return focusPane(el.dataset.id, el.dataset.name);
  if (act === 'approve') return approveModal(el.dataset.topic, el.dataset.n);
  if (act === 'feedback') return feedbackModal(el.dataset.topic, el.dataset.n);
  if (act === 'spec') return specModal(el.dataset.topic);
  if (act === 'copy-cmd') {
    const ok = await copy(el.dataset.cmd);
    return toast(ok ? `Copied ${el.dataset.cmd}. Send it in a Claude session in this home.` : `Copy failed: type ${el.dataset.cmd} yourself.`, !ok);
  }
  if (act === 'close') return closeModal();
  if (act === 'compare') {
    const rt = route();
    const key = `${rt.topic}/${rt.n}`;
    if (compareOn.has(key)) compareOn.delete(key); else { compareOn.add(key); loadReport(rt.topic, rt.n - 1); }
    return render();
  }
  if (act === 'copy-line') {
    modalStatus(await copy($('#m-line').textContent) ? 'Copied. Paste it in the orchestrator session and send it.' : 'Copy failed: select the line and copy it yourself.');
    return;
  }
  if (act === 'go-orch') {
    const p = chosenPane();
    if (p && await focusPane(p.id, p.name)) modalStatus(`Focused ${p.name}.`);
    return;
  }
  if (act === 'send-fb') {
    const ta = $('#fb');
    const text = ta.value.trim();
    const err = $('#fb-err');
    if (!text) { ta.setAttribute('aria-invalid', 'true'); err.textContent = 'Write your feedback first.'; err.hidden = false; ta.focus(); return; }
    ta.removeAttribute('aria-invalid'); err.hidden = true;
    if (!(await copy(text))) { modalStatus('Copy failed: select the text and copy it yourself.'); return; }
    const p = chosenPane();
    if (p) await focusPane(p.id, p.name);
    modalStatus(p ? `Copied. Paste it in ${p.name} and send it.` : 'Copied. Paste it in the orchestrator session and send it.');
  }
});

document.addEventListener('change', (ev) => {
  if (ev.target.id === 'orch') store.set(`factory.orch.${ev.target.dataset.topic}`, ev.target.value);
});
document.addEventListener('input', (ev) => {
  if (ev.target.id === 'fb') drafts.set(ev.target.dataset.topic, ev.target.value);
});
// details open/closed survives re-renders.
document.addEventListener('toggle', (ev) => {
  const d = ev.target;
  if (d.tagName === 'DETAILS' && d.dataset.k) openDetails.set(d.dataset.k, d.open);
}, true);

document.addEventListener('keydown', (ev) => {
  const dlg = $('#modal-root [role="dialog"]');
  if (!dlg) { if (ev.key === 'Escape') hideToast(); return; }
  if (ev.key === 'Escape') { ev.preventDefault(); closeModal(); return; }
  if (ev.key !== 'Tab') return;
  const f = [...dlg.querySelectorAll('button, [href], select, textarea, input, [tabindex]:not([tabindex="-1"])')].filter((x) => !x.disabled && x.offsetParent !== null);
  if (!f.length) return;
  const first = f[0], last = f[f.length - 1];
  if (!dlg.contains(document.activeElement)) { ev.preventDefault(); first.focus(); }
  else if (ev.shiftKey && document.activeElement === first) { ev.preventDefault(); last.focus(); }
  else if (!ev.shiftKey && document.activeElement === last) { ev.preventDefault(); first.focus(); }
});

// A new page starts at its heading, for keyboard and screen-reader users as well as for the eye.
function focusHeading() {
  const h = $('#main h1');
  if (!h) return;
  h.tabIndex = -1;
  h.focus({ preventScroll: true });
}
$('#toast').addEventListener('click', hideToast);

window.addEventListener('hashchange', () => {
  if ($('#modal-root').innerHTML) closeModal();
  window.scrollTo(0, 0);
  render();
  focusHeading();
  const rt = route();
  if (rt.view === 'report' && S) {
    loadReport(rt.topic, rt.n);
    if (compareOn.has(`${rt.topic}/${rt.n}`)) loadReport(rt.topic, rt.n - 1);
  }
});
matchMedia('(prefers-color-scheme: dark)').addEventListener('change', (e) => {
  if (store.get('factory.theme')) return; // the user chose explicitly
  document.documentElement.className = e.matches ? 'frappe' : 'latte';
  render();
});

setInterval(tick, 60000);
connect();
