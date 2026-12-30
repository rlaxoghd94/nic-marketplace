// the-factory dashboard UI. Vanilla JS, no build. Renders /api/state, /api/topics/<t>/attempts/<n> and the
// topic's changes (/api/topics/<t>/changes, /diff); ?mock=1 reads ui/mock/*.json instead.
// The dashboard never decides: buttons copy text and focus a rex pane, the human sends.
//
// Each screen counts one kind of thing, because tasks run side by side and one topic holds several states at once:
//   sidebar: topics (the most urgent state wins) · inbox: things that need your answer · topic: tasks ·
//   review: changed files of one attempt · health: open items of /the-factory:check-health · cost: topics.
'use strict';

const MOCK = new URLSearchParams(location.search).has('mock');

let S = null;              // last /api/state
let mockOffset = 0;        // mock mode: shift "now" so elapsed times match the sample story
let offline = false;
const reports = new Map(); // "topic/n" -> report JSON | {error} | null while it loads
const attemptSig = new Map(); // "topic/n" -> JSON of the state's attempts[] entry, to refetch on change
const changes = new Map(); // "topic/n" or "topic/live" -> the changed files | {error} | 'loading'
const liveSig = new Map(); // topic -> what its live changes were read for; a new value reads them again
const diffs = new Map();   // "topic/tag/repo@sha\tpath" -> {diff, cut} | {error} | 'loading'
const openDetails = new Map(); // details key -> open?
const compareOn = new Set(); // "topic/n" with the comparison shown
const drafts = new Map();  // topic -> feedback draft
// What the reader chose on each screen. Kept across re-renders, gone on reload.
const ui = {
  pick: null,              // inbox: key of the chosen item
  task: new Map(),         // topic -> id of the task shown in the side panel
  sideTab: new Map(),      // topic -> task | activity | spec | reports | details
  revTab: new Map(),       // review key -> summary | criteria | risks | screens | checks
  file: new Map(),         // review key -> "repo\tpath" of the open file
  filter: new Map(),       // review key -> task id whose files are listed, '' for all
  shut: new Set(),         // "review key/group" file groups that are folded
  noteAt: null,            // {vk, repo, path, line}: the line whose note is being written
  costOpen: new Set(),     // topics whose cost row is expanded
};
let waitingSeen = null;    // keys of what was waiting at the last state, to notify only about new ones

// ---------- helpers ----------
const $ = (sel, root = document) => root.querySelector(sel);
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const dash = (v) => (v === null || v === undefined || v === '' ? '–' : esc(v));
// Report text is Markdown from the verifier: show `code` spans as code instead of raw backticks.
const md = (v) => dash(v).replace(/`([^`]+)`/g, '<code>$1</code>');
const store = {
  get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* private mode: not remembered */ } },
  json(k, fallback) { try { return JSON.parse(localStorage.getItem(k)) ?? fallback; } catch (e) { return fallback; } },
};
// Time and money of agent runs (usage.jsonl): `~` marks an estimate, `≥` one that left some replies unpriced.
const money = (v) => (v == null ? '–' : v >= 0.995 || v === 0 ? `$${v.toFixed(2)}` : `$${v.toFixed(3)}`);
const costOf = (b) => (b && b.cost_usd != null ? `${b.unpriced_replies ? '≥ ' : '~'}${money(b.cost_usd)}` : '–');
const tokSum = (t) => (t ? (t.input || 0) + (t.cache_write || 0) + (t.cache_read || 0) + (t.output || 0) : 0);
const tok = (n) => (n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e3 ? `${(n / 1e3).toFixed(1)}k` : String(n || 0));
const pct = (n, d) => (d ? Math.round((n / d) * 100) : 0);
const plural = (n, one, many) => `${n} ${n === 1 ? one : many || `${one}s`}`;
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
const nowMs = () => Date.now() - mockOffset;
function elapsed(iso) {
  const t = Date.parse(iso);
  if (isNaN(t)) return '–';
  const m = Math.max(0, Math.floor((nowMs() - t) / 60000));
  if (m < 60) return `${m}m`;
  return m < 1440 ? `${Math.floor(m / 60)}h ${m % 60}m` : `${Math.floor(m / 1440)}d`;
}
const since = (iso) => (iso ? `<span data-started="${esc(iso)}">${elapsed(iso)}</span>` : '');
// The health ledger has dates without a time: count calendar days, so that a check made today is not "14h ago".
function daysAgo(date) {
  const now = new Date(nowMs());
  const n = Math.round((Date.UTC(now.getFullYear(), now.getMonth(), now.getDate()) - Date.parse(date)) / 86400000);
  return isNaN(n) ? '–' : `${Math.max(0, n)}d`;
}
const checkedAgo = (date) => ({ '0d': 'checked today', '–': 'checked' }[daysAgo(date)] || `checked ${daysAgo(date)} ago`);
const sinceDay = (date) => (date ? `<span data-day="${esc(date)}">${daysAgo(date)}</span>` : '');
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
const tagOf = (n) => (n == null ? 'live' : String(n));
const mockDiffs = new Map(); // "topic/tag" -> promise of the sample's {"repo\tpath": {diff, cut}}
const api = {
  state: () => getJSON(MOCK ? '/ui/mock/state.json' : '/api/state'),
  attempt: (t, n) => getJSON(MOCK ? `/ui/mock/attempt-${encodeURIComponent(t)}-${n}.json`
    : `/api/topics/${encodeURIComponent(t)}/attempts/${n}`),
  changes: (t, n) => getJSON(MOCK ? `/ui/mock/changes-${encodeURIComponent(t)}-${tagOf(n)}.json`
    : `/api/topics/${encodeURIComponent(t)}/changes${n == null ? '' : `?attempt=${n}`}`),
  async diff(t, n, repo, path) {
    if (!MOCK) {
      const q = new URLSearchParams({ repo, path });
      if (n != null) q.set('attempt', n);
      return getJSON(`/api/topics/${encodeURIComponent(t)}/diff?${q}`);
    }
    const k = `${t}/${tagOf(n)}`;
    if (!mockDiffs.has(k)) mockDiffs.set(k, getJSON(`/ui/mock/diff-${encodeURIComponent(t)}-${tagOf(n)}.json`));
    const found = (await mockDiffs.get(k))[`${repo}\t${path}`];
    if (!found) throw new Error('the sample has no diff for this file');
    return found;
  },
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
  if (parts[0] === 'cost') return { view: 'cost' };
  if (parts[0] === 'health') return { view: 'health', repo: parts[1] || '', id: parts[2] || '' };
  if (parts[0] === 'topic' && parts[1]) {
    if (parts[2] === 'attempt' && /^\d+$/.test(parts[3] || '')) return { view: 'review', topic: parts[1], n: +parts[3] };
    if (parts[2] === 'cost') return { view: 'tcost', topic: parts[1] };
    if (parts[2] === 'changes') return { view: 'review', topic: parts[1], n: null, task: parts[3] || '' };
    return { view: 'topic', topic: parts[1] };
  }
  return { view: 'inbox' };
}
const topicHref = (t) => `#/topic/${encodeURIComponent(t)}`;
const reportHref = (t, n) => `#/topic/${encodeURIComponent(t)}/attempt/${n}`;
const liveHref = (t, task) => `#/topic/${encodeURIComponent(t)}/changes${task ? `/${encodeURIComponent(task)}` : ''}`;
const topicCostHref = (t) => `#/topic/${encodeURIComponent(t)}/cost`;
const healthHref = (repo, id) => `#/health/${encodeURIComponent(repo)}/${encodeURIComponent(id)}`;
const findTopic = (name) => (S && S.topics || []).find((t) => t.name === name) || null;
const rexOn = () => !!(S && S.rex && S.rex.available);

// ---------- icons ----------
const ICON = {
  sun: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>',
  moon: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></svg>',
  bell: '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0"/></svg>',
  bellOff: '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M8.7 3A6 6 0 0 1 18 8a21.3 21.3 0 0 0 .6 5"/><path d="M17 17H3s3-2 3-9a4.67 4.67 0 0 1 .3-1.7"/><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0"/><path d="M2 2l20 20"/></svg>',
  chev: '<svg class="chev" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M9 6l6 6-6 6"/></svg>',
};

// ---------- theme ----------
const dark = () => document.documentElement.classList.contains('frappe');
function themeButton() {
  const d = dark();
  return `<button type="button" class="btn quiet theme" data-act="theme" data-k="theme">${d ? ICON.sun : ICON.moon}<span>${d ? 'Light' : 'Dark'} theme</span></button>`;
}
function toggleTheme() {
  const t = dark() ? 'latte' : 'frappe';
  document.documentElement.className = t;
  store.set('factory.theme', t);
  render();
}

// ---------- states ----------
const STAGES = ['spec', 'plan', 'build', 'verify', 'report', 'ship'];
const STAGE_NOTE = {
  spec: 'The spec is being written', interview: 'Waiting for your answers on the spec', plan: 'The planner is splitting the work into tasks',
  build: 'Tasks are being built', simplify: 'The change is being simplified', verify: 'The verifier is judging the change',
  report: 'The report is being written', 'awaiting-human': 'The report is waiting for your decision',
  approved: 'Approved, ready to ship', shipped: 'Shipped', dropped: 'Dropped',
};
const KINDS = { permission: 'Permission', decision: 'Decision', blocked: 'Blocked', spec: 'Spec', ship: 'Ship', stalled: 'Stalled' };
const waitingOf = (t) => (t && t.waiting) || (S.waiting || []).filter((w) => w.topic === t.name);
const waitKey = (w) => [w.kind, w.topic, w.pane_id || w.task || w.attempt || ''].join('|');
const taskName = (t) => t.title || t.summary || (t.reqs ? `Covers ${t.reqs}` : t.id || 'Task');
const taskOf = (topic, id) => (topic && topic.tasks || []).find((t) => t.id === id) || null;
// A task's state on the topic screen. Waiting on you wins over what its row in STATE.md says.
function taskState(t) {
  if (t.status === 'blocked' || (t.pane && t.pane.state === 'permission')) return 'waiting';
  return { running: 'working', done: 'done', todo: 'next' }[t.status] || 'next';
}
// A topic belongs to one sidebar group: the most urgent state among everything in it.
function bucketOf(t) {
  if (t.phase === 'dropped') return 'dropped';
  if (waitingOf(t).length) return 'waiting';
  return t.phase === 'shipped' ? 'shipped' : 'working';
}
function oldestWait(t) {
  const times = waitingOf(t).map((w) => w.since).filter(Boolean).sort();
  return times[0] || null;
}
// What is mixed inside a topic, in numbers: "1 waiting · 2 working · 2/6 done".
function topicLine(t) {
  if (t.phase === 'shipped') {
    const a = (t.attempts || [])[0];
    return a ? `attempt ${a.n} ${a.decision || 'shipped'}` : 'shipped';
  }
  const p = t.progress || {};
  if (t.phase === 'dropped') return p.total ? `dropped · ${p.done}/${p.total} done` : 'dropped';
  const wait = waitingOf(t).length;
  const working = (t.tasks || []).filter((k) => taskState(k) === 'working').length;
  const parts = [];
  if (wait) parts.push(`${wait} waiting`);
  if (working) parts.push(`${working} working`);
  parts.push(p.total ? `${p.done}/${p.total} done` : (t.stage ? `${t.stage}, no tasks yet` : 'no tasks yet'));
  return parts.join(' · ');
}
const DOT = { waiting: 'w', working: 'r', done: 'k', next: '', shipped: 'k', dropped: 'x' };
const dot = (state) => `<span class="g ${DOT[state] ?? ''}" aria-hidden="true"></span>`;

// Attempts as bars: red rejected, green approved, blue the one in hand, grey the ones still allowed.
function pips(t, withRoom) {
  const atts = (t.attempts || []).slice().sort((a, b) => a.n - b.n);
  const out = atts.map((a) => (a.decision === 'approved' ? 'ap' : a.decision === 'rejected' ? 'rj' : 'cu'));
  const last = atts.length ? atts[atts.length - 1].n : 0;
  if (t.attempt != null && t.attempt > last) out.push('cu');
  const room = withRoom && t.max_attempts ? Math.max(0, t.max_attempts - out.length) : 0;
  const label = `${atts.filter((a) => a.decision === 'rejected').length} rejected, ${atts.filter((a) => a.decision === 'approved').length} approved`;
  return `<span class="pips" role="img" aria-label="${label}">${out.map((c) => `<i class="${c}"></i>`).join('')}${'<i></i>'.repeat(room)}</span>`;
}
function budget(t) {
  const cost = t.usage && t.usage.total ? t.usage.total.cost_usd : null;
  if (cost == null) return '';
  if (!t.budget_usd) return `<span>Cost <b>${money(cost)}</b></span>`;
  const share = cost / t.budget_usd;
  const state = share >= 1 ? ' over' : share >= 0.8 ? ' near' : '';
  return `<span>Budget <span class="mt${state}" role="img" aria-label="${pct(cost, t.budget_usd)}% of the topic budget"><i style="width:${Math.min(100, share * 100)}%"></i></span> <b>${money(cost)}</b> of ${money(t.budget_usd)}${share >= 1 ? ' <span class="bad">· over</span>' : share >= 0.8 ? ' <span class="wa">· near the limit</span>' : ''}</span>`;
}

// ---------- sidebar: one line per topic ----------
function sidebar(rt) {
  const topics = S.topics || [];
  const groups = [['waiting', 'Waiting on you'], ['working', 'Working'], ['shipped', 'Shipped'], ['dropped', 'Dropped']];
  const waitingCount = (S.waiting || []).length;
  const hot = healthHot();
  const link = (t) => {
    const b = bucketOf(t);
    const cur = rt.topic === t.name;
    const when = b === 'waiting' ? oldestWait(t) : t.updated;
    return `<a class="tp" href="${topicHref(t.name)}" data-k="nav-${esc(t.name)}"${cur ? ' aria-current="page"' : ''}>
      ${dot(b)}<b>${esc(t.name)}</b><span class="d nm">${since(when)}</span><span class="d tpl">${esc(topicLine(t))}</span></a>`;
  };
  const lists = groups.map(([key, label]) => {
    const mine = topics.filter((t) => bucketOf(t) === key);
    // What waits longest on you comes first; the other groups keep the order of the home.
    if (key === 'waiting') mine.sort((a, b) => String(oldestWait(a) || '').localeCompare(String(oldestWait(b) || '')));
    if (key === 'dropped' && !mine.length) return '';
    return `<div class="gl">${label} <span>${mine.length}</span></div>${mine.map(link).join('')}`;
  }).join('');
  const repos = (S.repos || []).length;
  return `<nav class="rail" aria-label="Factory home and topics">
    <a class="brand" href="#/" aria-label="the-factory, to the inbox" data-k="brand"><img class="lk" src="/ui/logo/lockup-${dark() ? 'dark' : 'light'}.svg" alt="" width="151" height="28"><img class="ic" src="/ui/logo/icon-${dark() ? 'dark' : 'light'}.svg" alt="" width="28" height="28"></a>
    <a class="nv" href="#/" data-k="nav-inbox"${rt.view === 'inbox' ? ' aria-current="page"' : ''}>Inbox${waitingCount ? `<i>${waitingCount}<span class="vh"> waiting on you</span></i>` : ''}</a>
    <a class="nv" href="#/health" data-k="nav-health"${rt.view === 'health' ? ' aria-current="page"' : ''}>Health${hot ? `<i class="q">${hot}<span class="vh"> P0 or P1 open</span></i>` : ''}</a>
    <a class="nv" href="#/cost" data-k="nav-cost"${rt.view === 'cost' ? ' aria-current="page"' : ''}>Cost and history</a>
    <div class="gl top">Topics</div>${topics.length ? lists : '<div class="d gl">No topics yet.</div>'}
    <div class="ft">
      <div class="mono wrap">${S.home ? esc(S.home).replace(/\//g, '/<wbr>') : '–'}${S.mode ? ` (${esc(S.mode)})` : ''}</div>
      <div>${plural(repos, 'repo')} · panes: ${dash(S.panes_mode)} · ${rexOn() ? 'rex' : 'no rex'}</div>
      <div>Read-only. Decisions are typed by you in the orchestrator session.</div>${MOCK ? '<div>Mock data (?mock=1)</div>' : ''}
      ${themeButton()}</div>
  </nav>`;
}

// ---------- inbox: what needs your answer, across every topic ----------
function inboxRow(w, picked) {
  const topic = findTopic(w.topic);
  const task = w.task && taskOf(topic, w.task);
  const who = w.kind === 'decision' ? `${w.topic} · attempt ${w.attempt}` : w.task ? `${w.topic} · ${w.task}` : w.topic;
  const what = w.kind === 'permission' ? (task ? taskName(task) : w.detail)
    : w.kind === 'decision' ? `${w.detail || ''}${w.check_failed ? ', report check failed' : ''}`
      : w.kind === 'blocked' ? (task ? taskName(task) : w.detail)
        : w.kind === 'ship' ? 'approved, not shipped yet' : w.kind === 'stalled' ? w.title : w.detail;
  const key = waitKey(w);
  return `<button type="button" class="it${picked ? ' on' : ''}" data-act="pick" data-key="${esc(key)}" data-k="it-${esc(key)}"${picked ? ' aria-current="true"' : ''}>
    ${dot('waiting')}<b>${esc(who)}</b><span class="d">${since(w.since)}</span>
    <span class="x wrap"><span class="kd">${KINDS[w.kind] || esc(w.kind)}</span>${what ? ` · ${esc(what)}` : ''}</span></button>`;
}
const jumpBtn = (id, name, k, primary) => (id && rexOn()
  ? `<button type="button" class="btn${primary ? ' primary' : ''}" data-act="focus" data-id="${esc(id)}" data-name="${esc(name || '')}" data-k="${k}">Jump to pane</button>` : '');
const cmdLine = (cmd, k) => (cmd ? `<div class="copyline"><code>${esc(cmd)}</code><button type="button" class="btn" data-act="copy-cmd" data-cmd="${esc(cmd)}" data-k="${k}">Copy</button></div>` : '');
const kvRows = (rows, cls = '') => {
  const shown = rows.filter(([, v]) => v);
  return shown.length ? `<dl class="kv${cls}">${shown.map(([k, v]) => `<dt>${k}</dt><dd class="wrap">${v}</dd>`).join('')}</dl>` : '';
};
function screenBlock(lines, ask) {
  if (!lines || !lines.length) return '';
  return `<pre class="term" aria-label="What the pane shows">${lines.map((l) => (ask && l.trim() === ask.trim() ? `<u>${esc(l)}</u>` : esc(l))).join('\n')}</pre>`;
}
function inboxDetail(w) {
  const topic = findTopic(w.topic) || { tasks: [], panes: [], attempts: [] };
  const head = (title, sub) => `<span class="kd">${KINDS[w.kind] || esc(w.kind)}</span><h2 class="dt-h">${esc(title)}</h2>${sub ? `<div class="d wrap">${sub}</div>` : ''}`;
  const open = `<a class="btn" href="${topicHref(w.topic)}" data-k="d-open">Open topic</a>`;
  if (w.kind === 'permission') {
    const t = w.task && taskOf(topic, w.task);
    const pane = (topic.panes || []).find((p) => p.id === w.pane_id) || {};
    const held = t ? (topic.tasks || []).filter((k) => (k.deps || []).includes(t.id) && k.status !== 'done') : [];
    const others = (topic.tasks || []).filter((k) => taskState(k) === 'working');
    const sub = [esc(w.topic), t ? esc(taskName(t)) : null, t ? esc([t.agent, [t.model, t.effort].filter(Boolean).join('/')].filter(Boolean).join(', ')) : null].filter(Boolean).join(' · ');
    return `${head(w.title, sub)}
      ${screenBlock(w.tail || pane.tail, w.detail) || (w.detail ? `<pre class="term">${esc(w.detail)}</pre>` : '')}
      <div class="row">${jumpBtn(w.pane_id, pane.name, 'd-jump', true)}${open}<span class="d">You answer in the pane, not here.</span></div>
      ${kvRows([['Serves', t && (t.requirements || []).map((r) => `${esc(r.id)}${r.title ? ` ${esc(r.title)}` : ''}`).join(', ')],
    ['Holding up', held.map((k) => `${esc(k.id)} ${esc(taskName(k))}`).join(', ')],
    ['Meanwhile', others.length ? `${others.map((k) => esc(k.id)).join(', ')} ${others.length === 1 ? 'keeps' : 'keep'} working` : '']])}`;
  }
  if (w.kind === 'decision') {
    const a = (topic.attempts || []).find((x) => x.n === w.attempt) || {};
    const prev = (topic.attempts || []).find((x) => x.n === w.attempt - 1);
    const risks = a.risks || {};
    const item = (mark, title, sub) => `<li><span class="${mark === '✓' ? 'ok' : mark === '✕' ? 'bad' : 'wa'}" aria-hidden="true">${mark}</span><span><b>${title}</b>${sub ? `<br><span class="d wrap">${sub}</span>` : ''}</span></li>`;
    const items = [];
    if (a.ac_total != null) items.push(item(a.ac_fail ? '✕' : '✓', `${a.ac_pass} of ${a.ac_total} criteria pass${a.ac_fail ? `, ${a.ac_fail} fail` : ''}`, prev && prev.ac_total != null ? `${prev.ac_pass} of ${prev.ac_total} in attempt ${prev.n}` : ''));
    if (w.check_failed) items.push(item('✕', 'The report no longer matches the verifier or the code', `${plural(w.check_failed, 'difference')}. Have the orchestrator verify again before you approve.`));
    if (a.ac_unverified) items.push(item('!', `${plural(a.ac_unverified, 'criterion', 'criteria')} could not be verified`, md((a.not_verified || [])[0] || '')));
    const risky = (risks.high || 0) + (risks.medium || 0);
    if (risky) items.push(item(risks.high ? '✕' : '!', `${[risks.high ? `${risks.high} high` : null, risks.medium ? `${risks.medium} medium` : null].filter(Boolean).join(', ')} ${risky === 1 ? 'risk' : 'risks'}`, 'Listed in the review, under Risks.'));
    if (a.ui_total) items.push(item(a.ui_fail ? '✕' : a.ui_unverified ? '!' : '✓', a.ui_fail ? `${plural(a.ui_fail, 'screen check')} failed` : a.ui_unverified ? `${plural(a.ui_unverified, 'screen check')} could not be run` : `All ${a.ui_total} screen checks pass`, `${a.ui_looks ? `${plural(a.ui_looks, 'thing')} the reviewer noticed. ` : ''}Listed in the review, under Screens.`));
    if (a.human_checks) items.push(item('!', `${plural(a.human_checks, 'check')} only you can do`, 'Listed in the review, under Checks.'));
    return `${head(w.check_failed ? `Attempt ${w.attempt} is ready to read, not to approve` : `Attempt ${w.attempt} is ready for your decision`, [esc(w.topic), w.change ? esc(w.change) : null].filter(Boolean).join(' · '))}
      <ul class="ck">${items.join('')}</ul>
      <div class="row"><a class="btn primary" href="${reportHref(w.topic, w.attempt)}" data-k="d-review">Review changes</a>
        <button type="button" class="btn" data-act="approve" data-topic="${esc(w.topic)}" data-n="${esc(w.attempt)}" data-k="d-ap">Approve</button>
        <button type="button" class="btn" data-act="feedback" data-topic="${esc(w.topic)}" data-n="${esc(w.attempt)}" data-k="d-fb">Give feedback</button></div>
      <p class="d">Approve and feedback are copied for you to send in the orchestrator session.</p>`;
  }
  const t = w.task && taskOf(topic, w.task);
  const title = w.kind === 'spec' ? 'The spec interview is waiting for your answers'
    : w.kind === 'ship' ? 'Approved, not shipped yet' : w.kind === 'blocked' ? `${w.task} is blocked${t ? `: ${taskName(t)}` : ''}`
      : String(w.title || '').replace(new RegExp(`^${w.topic.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}:\\s*`), '');
  return `${head(title.charAt(0).toUpperCase() + title.slice(1), esc(w.topic))}
    ${w.detail ? `<p class="wrap">${esc(w.detail)}</p>` : ''}
    ${w.action ? `<p class="d wrap">${esc(w.action)}</p>` : ''}
    ${cmdLine(w.command, 'd-cmd')}
    <div class="row">${jumpBtn(w.pane_id, null, 'd-jump', true)}
      ${w.kind === 'spec' ? `<button type="button" class="btn" data-act="spec" data-topic="${esc(w.topic)}" data-k="d-spec">Go to the spec session</button>` : ''}${open}</div>
    ${kvRows([['Work file', w.work ? `<span class="mono">${esc(w.work)}</span>` : '']])}`;
}
function workingSummary() {
  const busy = (S.topics || []).map((t) => [t, (t.tasks || []).filter((k) => taskState(k) === 'working').length]).filter(([, n]) => n);
  const agents = busy.reduce((s, [, n]) => s + n, 0);
  if (!agents) return '';
  return `${plural(agents, 'agent is', 'agents are')} working in ${busy.map(([t]) => `<a href="${topicHref(t.name)}">${esc(t.name)}</a>`).join(', ')}.`;
}
const canNotify = () => 'Notification' in window;
const notifyOn = () => canNotify() && Notification.permission === 'granted' && store.get('factory.notify') === '1';
function inboxView() {
  const items = S.waiting || [];
  const picked = items.find((w) => waitKey(w) === ui.pick) || items[0] || null;
  const bell = canNotify() ? `<button type="button" class="btn icb sp" data-act="notify" data-k="notify" aria-pressed="${notifyOn()}" aria-label="Notify me when something waits" title="${notifyOn() ? 'Notifications are on. Click to turn them off.' : 'Notifications are off. Click to be notified when something waits.'}">${notifyOn() ? ICON.bell : ICON.bellOff}</button>` : '';
  const head = `<header class="hd"><h1>Inbox</h1><span class="d">${items.length ? `${plural(items.length, 'thing needs', 'things need')} your answer` : 'Nothing needs your answer'}</span>${bell}</header>`;
  const rest = workingSummary();
  if (!items.length) {
    const none = !(S.topics || []).length;
    return `<main class="main" id="main">${head}<div class="sc" data-s="inbox"><div class="empty">
      <h2>${none ? 'No topics yet' : 'Nothing is waiting on you'}</h2>
      <p class="d">${none ? 'Start one in a Claude session with <span class="mono">/the-factory:spec &lt;topic&gt;</span>. It shows up here as soon as its STATE.md exists.' : (rest || 'No agent is working either.')}</p></div></div></main>`;
  }
  return `<main class="main" id="main">${head}<div class="ib">
    <div class="l" data-s="inbox-list"><div class="gh">Waiting on you <span>${items.length}</span></div>
      ${items.map((w) => inboxRow(w, w === picked)).join('')}
      <div class="rest">Nothing else needs you.${rest ? ` ${rest}` : ''}</div></div>
    <section class="dt" data-s="inbox-detail" aria-label="The chosen item">${inboxDetail(picked)}</section></div></main>`;
}

// ---------- topic: its tasks, each in one state ----------
function taskRow(topic, t, state) {
  const picked = ui.task.get(topic.name) === t.id;
  const p = t.pane || {};
  const time = state === 'done' ? (t.usage ? dur(t.usage.seconds) : '') : state === 'next' ? '' : since(t.started_at);
  const cost = state === 'done' && t.usage ? costOf(t.usage) : '';
  const waits = (t.deps || []).map((d) => taskOf(topic, d)).filter((d) => d && d.status !== 'done');
  const live = state === 'waiting' ? (t.status === 'blocked' ? 'Blocked' : p.prompt || p.activity)
    : state === 'working' ? (p.state === 'quiet' ? 'No new output' : p.state === 'gone' ? '' : p.activity)
      : state === 'next' && topic.phase === 'dropped' ? (t.status === 'todo' ? 'Not started' : `Stopped while ${t.status}`)
      : state === 'next' ? (waits.length ? `Waits for ${waits.map((d) => d.id).join(', ')}` : 'Ready to start') : '';
  const fix = t.is_fix ? `<span class="pill sev">fix${t.fix_for ? ` for ${esc(t.fix_for)}` : ''}</span> ` : '';
  return `<button type="button" class="tk${state === 'waiting' ? ' hot' : ''}${picked ? ' on' : ''}" data-act="task" data-id="${esc(t.id)}" data-k="tk-${esc(t.id)}"${picked ? ' aria-current="true"' : ''}>
      ${dot(state)}<span class="mono">${esc(t.id)}</span><b class="wrap">${fix}${esc(taskName(t))}</b>
      <span class="d ag">${esc([t.agent, t.model].filter(Boolean).join(' · '))}</span><span class="d n">${time}</span><span class="d n co">${cost}</span>
      ${live ? `<span class="lv${state === 'next' ? ' plain' : ''}">${state === 'next' ? '' : '› '}${esc(live)}</span>` : ''}</button>`;
}

// ---------- the chosen task, in the side panel ----------
const STATE_WORD = { waiting: 'Waiting on you', working: 'Working', next: 'Not started', done: 'Done' };
// A brief is plain text whose own headings are "Goal: ...", "Files:", "Notes:" at the start of a line.
function briefParts(text) {
  const parts = [];
  String(text || '').split('\n').forEach((line) => {
    const m = /^([A-Z][A-Za-z ]{1,24})(?: \([^)]*\))?:\s*(.*)$/.exec(line);
    if (m) parts.push({ head: m[1], lines: m[2] ? [m[2]] : [] });
    else if (parts.length) parts[parts.length - 1].lines.push(line);
    else parts.push({ head: '', lines: [line] });
  });
  return parts.map((x) => ({ head: x.head, text: x.lines.join('\n').trim() })).filter((x) => x.text);
}
function briefBody(text) {
  const out = [];
  let list = [];
  const flush = () => { if (list.length) out.push(`<ul>${list.map((l) => `<li class="wrap">${md(l)}</li>`).join('')}</ul>`); list = []; };
  text.split('\n').forEach((l) => {
    if (/^- /.test(l)) return list.push(l.slice(2));
    flush();
    if (l.trim()) out.push(`<p class="wrap">${md(l)}</p>`);
  });
  flush();
  return out.join('');
}
// One folding row of a card: a requirement with its criteria, what else was reported, the brief.
function fold(k, head, count, body, openByDefault, countCls = '') {
  const open = openDetails.has(k) ? openDetails.get(k) : openByDefault;
  return `<details class="rq" data-k="${esc(k)}"${open ? ' open' : ''}><summary>${ICON.chev}${head}<span class="rn${countCls}">${count}</span></summary>${body}</details>`;
}
function taskPanel(topic, t, state) {
  const p = t.pane || {};
  const res = t.result || {};
  const key = `tp-${topic.name}-${t.id}`;
  // The work file answers per criterion: "R1-AC1: done — web/orders.js (content)".
  const said = new Map();
  const loose = [];
  (res.per_ac || []).forEach((l) => {
    const m = /^(R\d+-AC\d+)\s*:\s*([^\s—-]+)\s*(?:[—-]\s*(.*))?$/.exec(l);
    if (m) said.set(m[1], { word: m[2], where: m[3] || '' }); else loose.push(l);
  });
  const mark = (x) => `<span class="am ${x ? (x.word === 'done' ? 'ok' : 'wa') : 'd'}">${x ? (x.word === 'done' ? '✓' : esc(x.word)) : '–'}</span>`;
  const isDone = (a) => (said.get(a.id) || {}).word === 'done';
  const acs = (t.requirements || []).flatMap((r) => r.acs);
  const mine = new Set(acs.map((a) => a.id));
  const answered = acs.filter((a) => said.has(a.id)).length;
  const doneN = acs.filter(isDone).length;
  const parts = briefParts(t.brief);
  const goal = (parts.find((x) => x.head === 'Goal') || {}).text || t.summary || '';
  const rest = parts.filter((x) => x.head !== 'Goal');

  const facts = [
    ['Agent', esc([t.agent, [t.model, t.effort].filter(Boolean).join('/')].filter(Boolean).join(' · '))],
    ['Repository', esc(t.repo || '')],
    ['After', (t.deps || []).map((id) => { const x = taskOf(topic, id); return `<button type="button" class="dep mono" data-act="task" data-id="${esc(id)}" data-k="tp-dep-${esc(id)}">${esc(id)}</button>${x && x.status !== 'done' ? ` <span class="d">${esc(x.status)}</span>` : ''}`; }).join(', ')],
    ['Started', t.started_at ? `${hhmm(t.started_at)} · ${since(t.started_at)} ago` : ''],
    ['Time and cost', t.usage ? `${dur(t.usage.seconds)} · ${costOf(t.usage)} · ${plural(t.usage.runs, 'run')}` : ''],
  ].filter(([, v]) => v);
  const buttons = [
    t.pane && p.state !== 'gone' ? jumpBtn(p.id, p.name, 'tp-jump', state === 'waiting') : '',
    t.status === 'done' ? `<a class="btn primary" href="${liveHref(topic.name, t.id)}" data-k="tp-ch">View changes</a>` : '',
  ].join('');
  const paneNow = state === 'working' || state === 'waiting'
    ? (p.state === 'gone' ? '<p class="d">The pane is closed, so there is no live output.</p>'
      : p.state === 'unknown' || !t.pane ? '' : `${p.state === 'quiet' ? `<p class="d">No new output for ${since(p.quiet_since)}.</p>` : ''}${screenBlock(p.tail, p.prompt)}`) : '';

  const cell = (label, body, cls = '') => (body ? `<div class="cr"><div class="lb${cls}">${label}</div>${body}</div>` : '');
  const verdict = res.status ? `<div class="cr vd"><span class="pill st ${res.status === 'DONE' ? 'k' : 'w'}">${esc(res.status)}</span>
      <span class="d">${res.status === 'DONE' ? 'The work file reports the task finished.' : 'The work file does not report the task finished.'}${said.size && acs.length ? ` It answers ${answered} of ${acs.length} criteria below.` : ''}</span></div>` : '';
  const resultRows = verdict + cell('Root cause', res.root_cause ? `<div class="pre">${md(res.root_cause)}</div>` : '')
    + cell('Not done', res.not_done ? `<div class="pre">${md(res.not_done)}</div>` : '', ' wa')
    + cell('Notes', loose.length ? `<ul class="list">${loose.map((l) => `<li class="wrap">${md(l)}</li>`).join('')}</ul>` : '');

  const reqs = (t.requirements || []).map((r) => {
    const n = r.acs.filter(isDone).length;
    const all = said.size > 0 && n === r.acs.length;
    const rows = r.acs.map((a) => {
      const x = said.get(a.id);
      const under = x && x.where ? `<div class="aw mono">${md(x.where)}</div>` : said.size && !x ? '<div class="aw">The work file does not mention this criterion.</div>' : '';
      return `<li>${mark(x)}<span class="mono d">${esc(a.id.replace(`${r.id}-`, ''))}</span><div class="wrap">${md(a.text || '')}${under}</div></li>`;
    }).join('');
    return fold(`${key}-${r.id}`, `<span class="mono">${esc(r.id)}</span><span class="wrap">${esc(r.title || '')}</span>`,
      said.size ? `${n} of ${r.acs.length} done` : plural(r.acs.length, 'criterion', 'criteria'), `<ul class="acl">${rows}</ul>`, said.size > 0 && !all, all ? ' ok' : '');
  }).join('');
  const other = [...said].filter(([id]) => !mine.has(id));
  const also = other.length ? fold(`${key}-also`, '<span>Also reported, outside this task\'s criteria</span>', other.length,
    `<ul class="acl wide">${other.map(([id, x]) => `<li>${mark(x)}<span class="mono d">${esc(id)}</span><div class="wrap aw mono">${md(x.where)}</div></li>`).join('')}</ul>`, false) : '';
  const owns = (t.owns || '').split(',').map((x) => x.trim()).filter(Boolean);

  const sec = (title, note, body) => (body ? `<section class="ts"><h3>${title}${note ? ` <span class="d">${note}</span>` : ''}</h3>${body}</section>` : '');
  return `<div class="tp2">
    <header class="th"><div class="row"><span class="pill st ${DOT[state] || 'n'}">${dot(state)}${STATE_WORD[state]}</span><span class="mono d">${esc(t.id)}</span>${t.is_fix ? `<span class="pill sev">fix${t.fix_for ? ` for ${esc(t.fix_for)}` : ''}</span>` : ''}</div>
      <h2 class="dt-h">${esc(taskName(t))}</h2>
      ${goal && goal !== taskName(t) ? `<p class="lead wrap">${md(goal)}</p>` : ''}
      ${buttons ? `<div class="row">${buttons}</div>` : ''}</header>
    ${facts.length ? `<dl class="fx">${facts.map(([k, v]) => `<div><dt>${k}</dt><dd>${v}</dd></div>`).join('')}</dl>` : ''}
    ${sec('Pane now', '', paneNow)}
    ${sec('Result', '', resultRows ? `<div class="card">${resultRows}</div>` : '')}
    ${sec('Acceptance criteria', acs.length ? (said.size ? `${doneN} of ${acs.length} reported done` : `${acs.length} to serve`) : '',
      acs.length || also ? `${said.size && acs.length ? `<div class="pb" role="img" aria-label="${doneN} of ${acs.length} reported done"><i style="width:${Math.round((doneN / acs.length) * 100)}%"></i></div>` : ''}<div class="card acc">${reqs}${also}</div>` : '')}
    ${sec('Files it owns', owns.length ? String(owns.length) : '', owns.length ? `<ul class="chips">${owns.map((o) => `<li class="mono">${esc(o)}</li>`).join('')}</ul>` : '')}
    ${rest.length ? `<section class="ts"><div class="card acc">${fold(`${key}-brief`, '<span>Full brief</span>', rest.some((x) => x.head) ? plural(rest.filter((x) => x.head).length, 'section') : '',
      `<div class="bf">${rest.map((x) => `${x.head ? `<h4>${esc(x.head)}</h4>` : ''}${briefBody(x.text)}`).join('')}</div>`, false)}</div></section>` : ''}
  </div>`;
}
// When each agent ran and when the topic waited on you, on one time axis.
function lanesCard(topic) {
  const L = topic.lanes;
  if (!L || !L.runs.length) return '';
  const ids = new Set((topic.tasks || []).map((t) => t.id));
  const end = (v) => (v ? Date.parse(v) : nowMs());
  const all = [...L.runs.map((r) => [Date.parse(r.start), end(r.end)]), ...L.waits.map((w) => [Date.parse(w.start), end(w.end)])];
  const min = Math.min(...all.map((a) => a[0]));
  const max = Math.max(...all.map((a) => a[1]));
  const span = Math.max(1, max - min);
  const bar = (a, b, cls) => `<i class="${cls}" style="left:${((a - min) / span) * 100}%;width:${Math.max(0.4, ((b - a) / span) * 100)}%"></i>`;
  const rows = new Map();
  L.runs.forEach((r) => {
    const isTask = ids.has(r.task);
    const name = isTask ? r.task : r.role;
    const cls = isTask ? 'tb' : r.role === 'verifier' || r.role === 'risk-reviewer' ? 'vf' : 'o';
    if (!rows.has(name)) rows.set(name, { task: isTask, html: '' });
    rows.get(name).html += bar(Date.parse(r.start), end(r.end), cls);
  });
  const order = [...rows].sort((a, b) => a[1].task - b[1].task);
  const waited = L.waits.reduce((s, w) => s + (end(w.end) - Date.parse(w.start)), 0) / 1000;
  const lane = (name, html) => `<div class="r"><span class="wrap">${esc(name)}</span><div class="trk">${html}</div></div>`;
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => `<span>${hhmm(new Date(min + span * f).toISOString())}</span>`).join('');
  return `<div class="gh">Where the time went <span>${dur(span / 1000)} from the first run to the last${waited ? `, ${dur(waited)} of it waiting on you` : ''}</span></div>
    <div class="lanes"><div class="ax" aria-hidden="true">${ticks}</div>${order.map(([name, r]) => lane(name, r.html)).join('')}
      ${L.waits.length ? lane('you', L.waits.map((w) => bar(Date.parse(w.start), end(w.end), 'y')).join('')) : ''}
      <div class="d key"><span><i class="o"></i>other agents</span><span><i class="tb"></i>tasks</span><span><i class="vf"></i>verifier</span>${L.waits.length ? '<span><i class="y"></i>waiting on your decision</span>' : ''}</div></div>`;
}

// What happened so far, as events and not as log lines.
const KIND = { you: ['You', 'you'], fix: ['Fix', 'wa'], issue: ['Problem', 'bad'], result: ['Result', 'ok'], report: ['Report', 'ok'], note: ['', ''], progress: ['', ''] };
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
function activityTab(topic) {
  const evs = topic.timeline || [];
  let day = null;
  const item = (e) => {
    const d = new Date(e.time);
    const dayKey = isNaN(d) ? '' : d.toLocaleDateString([], { month: 'short', day: 'numeric' });
    const head = dayKey && dayKey !== day ? `<li class="ev-day">${esc(dayKey)}</li>` : '';
    day = dayKey || day;
    const [label, cls] = KIND[e.kind] || KIND.note;
    return `${head}<li class="ev"><time>${hhmm(e.time)}</time><span class="wrap">${label ? `<span class="${cls}">${label}</span> ` : ''}${eventText(e)}</span></li>`;
  };
  return evs.length ? `<ol class="evs">${evs.map(item).join('')}</ol>` : '<p class="d pad">Nothing is logged yet.</p>';
}
function specTab(topic) {
  const out = topic.non_goals || [];
  const reqs = topic.requirements || [];
  return `<div class="pad stack">
    ${topic.goal ? `<p class="wrap">${md(topic.goal)}</p>` : '<p class="d">The spec has no goal yet.</p>'}
    ${reqs.length ? `<div><h3>Requirements</h3><ul class="plain">${reqs.map((r) => `<li class="wrap"><span class="mono">${esc(r.id)}</span> ${esc(r.title || '')} <span class="d">· ${plural(r.acs, 'criterion', 'criteria')}</span></li>`).join('')}</ul></div>` : ''}
    ${out.length ? `<div><h3>Not part of it</h3><ul class="list">${out.map((x) => `<li class="wrap">${md(x)}</li>`).join('')}</ul></div>` : ''}
    <p class="d">Spec status: ${dash(topic.spec_status)}</p></div>`;
}
const decisionWord = (a) => `<span class="${a.decision === 'approved' ? 'ok' : a.decision === 'rejected' ? 'bad' : 'wa'}">${esc(a.decision || 'pending')}</span>`;
function reportsTab(topic) {
  const atts = topic.attempts || [];
  const building = topic.attempt != null && topic.phase !== 'shipped' && (!atts.length || atts[0].n !== topic.attempt);
  const merged = (topic.tasks || []).some((t) => t.status === 'done');
  const one = (a) => {
    const r = a.risks || {};
    const risks = ['high', 'medium', 'low'].filter((s) => r[s]).map((s) => `${r[s]} ${s}`).join(', ');
    return `<li><a href="${reportHref(topic.name, a.n)}" data-k="rep-${a.n}"><b>Attempt ${esc(a.n)}</b></a> ${decisionWord(a)}
      <div class="d">${a.ac_total != null ? `${a.ac_pass} of ${a.ac_total} criteria pass` : 'no criteria table'}${risks ? ` · risks: ${risks}` : ''}</div>
      ${a.feedback ? `<div class="quote">${esc(a.feedback)}</div>` : ''}</li>`;
  };
  return `<div class="pad stack">
    ${building ? `<div><b>Attempt ${esc(topic.attempt)}</b> <span class="d">is still being built.</span>${merged ? ` <a href="${liveHref(topic.name)}" data-k="rep-live">See the changes so far</a>` : ''}</div>` : ''}
    ${atts.length ? `<ul class="plain stack">${atts.map(one).join('')}</ul>` : (building ? '' : '<p class="d">No report yet.</p>')}</div>`;
}
function detailsTab(topic) {
  const repos = (topic.repos || []).map((r) => `<dt>${dash(r.repo)}</dt><dd class="mono wrap">${dash(r.branch)}${r.base ? ` · from ${esc(r.base)}` : ''}${r.approved_tree ? ` · approved tree ${esc(r.approved_tree)}` : ''}</dd>`).join('');
  const label = { working: 'working', permission: 'permission prompt', quiet: 'no new output', gone: 'gone', unknown: 'unknown' };
  const panes = (topic.panes || []).map((p, i) => `<li>${dot(p.state === 'permission' || p.state === 'quiet' ? 'waiting' : p.state === 'working' ? 'working' : 'next')}
    ${rexOn() && p.state !== 'gone' ? `<button type="button" class="linkbtn mono" data-act="focus" data-id="${esc(p.id)}" data-name="${esc(p.name)}" data-k="pane-${i}">${esc(p.name || shortId(p.id))}</button>` : `<span class="mono">${esc(p.name || shortId(p.id))}</span>`}
    <span class="d">${esc(label[p.state] || p.state || 'unknown')}</span></li>`).join('');
  const log = topic.log || [];
  const k = `${topic.name}/rawlog`;
  return `<div class="pad stack">
    <dl class="kv tight"><dt>Phase</dt><dd class="mono">${dash(topic.phase)}</dd><dt>Scale</dt><dd class="mono">${dash(topic.scale)}</dd>
      <dt>Attempt</dt><dd class="mono">${dash(topic.attempt)} / ${dash(topic.max_attempts)}</dd><dt>Fix round</dt><dd class="mono">${dash(topic.fix_round)} / ${dash(topic.max_fix_rounds)}</dd>
      <dt>Next</dt><dd class="wrap">${dash(topic.next)}</dd><dt>Updated</dt><dd class="mono">${dash(topic.updated)}</dd>${repos}</dl>
    <div><h3>Open panes</h3>${rexOn() ? '' : '<p class="d">rex is not available here, so pane state is unknown.</p>'}${panes ? `<ul class="plain panes">${panes}</ul>` : '<p class="d">This topic has no open panes.</p>'}</div>
    <details data-k="${esc(k)}"${openDetails.get(k) ? ' open' : ''}><summary>${ICON.chev}<span>Raw log · newest ${log.length} lines</span></summary>
      ${log.length ? `<div class="mono log">${log.map((l) => `<div class="wrap"><span>${hhmm(l.time)}</span> ${esc(l.phase)} ${esc(l.event)}</div>`).join('')}</div>` : '<p class="d">LOG.md is empty.</p>'}</details></div>`;
}
// A tab bar scrolls sideways when its tabs do not fit. An arrow at an edge says there are more that way; it is a
// pointer shortcut only (a keyboard reaches every tab with Tab, which scrolls it into view), so it is hidden from
// assistive technology.
const tabMore = (dir) => `<button type="button" class="tabmore ${dir < 0 ? 'l' : 'r'}" data-act="tab-more" data-dir="${dir}" tabindex="-1" aria-hidden="true"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" aria-hidden="true"><path d="${dir < 0 ? 'M15 6l-6 6 6 6' : 'M9 6l6 6-6 6'}"/></svg></button>`;
const tabBar = (tabs, cur, act, label) => `<div class="tabwrap">${tabMore(-1)}<div class="tabs" data-sx="${act}" role="tablist" aria-label="${label}">${tabs.map(([id, text]) => `<button type="button" role="tab" aria-selected="${cur === id}" data-act="${act}" data-tab="${id}" data-k="${act}-${id}">${text}</button>`).join('')}</div>${tabMore(1)}</div>`;

// Which edges of a tab bar hide tabs. Set before the first paint after a render, so nothing animates then;
// while the reader scrolls, the arrows fade in and out.
function syncTabs(el) {
  const wrap = el.parentElement;
  if (!wrap || !wrap.classList.contains('tabwrap')) return;
  wrap.classList.toggle('more-l', el.scrollLeft > 2);
  wrap.classList.toggle('more-r', el.scrollLeft + el.clientWidth < el.scrollWidth - 2);
}
function checkNotice(topic) {
  const c = topic && topic.check;
  if (!c || c.ok) return '';
  return `<div class="alert" role="status"><b>This report does not pass the report check.</b> It no longer matches the verifier's result or the current code. Have the orchestrator verify again before you approve.
    <ul class="list">${c.problems.map((e) => `<li class="mono wrap">${esc(e)}</li>`).join('')}</ul></div>`;
}
// The head every screen of a topic shares: its name, its steps, then the tabs. A tab changes what is below, not the head.
function topicHead(topic, tab) {
  const name = topic.name;
  const i = STAGES.indexOf(topic.stage);
  const finished = topic.phase === 'shipped';
  const steps = STAGES.map((s, j) => `<li class="${finished || (i >= 0 && j < i) ? 'f' : j === i ? 'n' : ''}"${j === i && !finished ? ' aria-current="step"' : ''}>${s}</li>`).join('');
  const p = topic.progress || {};
  const v = topic.verify && topic.verify.total ? topic.verify : null;
  const started = topic.lanes && topic.lanes.runs.length ? topic.lanes.runs[0].start : null;
  const facts = [
    topic.attempt != null ? `<span>Attempt ${esc(topic.attempt)}${topic.max_attempts ? ` of ${esc(topic.max_attempts)}` : ''} ${pips(topic, true)}</span>` : '',
    budget(topic),
    `<span class="d">${[p.total ? `${p.done} of ${p.total} tasks done` : 'No tasks yet', topic.fix_round ? `fix round ${topic.fix_round}${topic.max_fix_rounds ? ` of ${topic.max_fix_rounds}` : ''}` : null,
      v ? `${v.total - v.not_reached} of ${v.total} criteria judged` : null, started ? `started ${hhmm(started)}` : null].filter(Boolean).map(esc).join(' · ')}</span>`,
  ].join('');
  const last = (topic.attempts || [])[0];
  const tabs = [['topic', 'Tasks', topicHref(name)], ['review', 'Review', last ? reportHref(name, last.n) : liveHref(name)], ['tcost', 'Cost and history', topicCostHref(name)]];
  return `<header class="hd"><h1>${esc(name)}</h1><ol class="stp sp" aria-label="Steps">${steps}</ol></header>
    <div class="tt"><nav class="ttabs" aria-label="Screens of this topic">${tabs.map(([id, label, href]) => `<a href="${href}" data-k="tt-${id}"${tab === id ? ' aria-current="page"' : ''}>${label}</a>`).join('')}</nav><div class="facts">${facts}</div></div>
    ${topic.phase === 'dropped' ? `<div class="alert quiet" role="status"><b>This topic was dropped.</b> ${topic.next ? `${esc(topic.next.replace(/[.\s]+$/, ''))}. ` : ''}Nothing here waits on you. <span class="mono">/the-factory:spec ${esc(name)}</span> takes it up again.</div>` : ''}`;
}
function topicCostView(name) {
  const topic = findTopic(name);
  if (!topic) return topicView(name);
  const u = topic.usage && topic.usage.total && topic.usage.total.runs ? topic.usage : null;
  return `<main class="main" id="main">${topicHead(topic, 'tcost')}
    <div class="sc" data-s="tcost-${esc(name)}">
      <div class="gh">Attempts</div>${reportsTab(topic)}
      <div class="gh">Cost by role${u ? ` <span>${costOf(u.total)} · ${dur(u.total.seconds)} of agent time${u.wall ? ` · ${dur(u.wall.seconds)} from the first run to the last` : ''}</span>` : ''}</div>
      ${u ? `<div class="pad">${usageDetail(topic)}</div>` : '<p class="d pad">No runs are recorded for this topic. It was run before time and cost were recorded, or nothing has run yet.</p>'}
      ${lanesCard(topic)}</div></main>`;
}
function topicView(name) {
  const topic = findTopic(name);
  if (!topic) {
    return `<main class="main" id="main"><header class="hd"><h1>Topic not found</h1></header>
      <div class="sc"><div class="empty"><p class="d">There is no topic named <span class="mono">${esc(name)}</span> in this home.</p><p><a href="#/">Back to the inbox</a></p></div></div></main>`;
  }
  const groups = { waiting: [], working: [], next: [], done: [] };
  const dropped = topic.phase === 'dropped';
  // A dropped topic has nothing waiting and nothing working, whatever its last task table says.
  (topic.tasks || []).filter((t) => t.status !== 'retired').forEach((t) => groups[dropped && t.status !== 'done' ? 'next' : taskState(t)].push(t));
  const group = (label, rows, n) => (rows ? `<div class="gh">${label} <span>${n}</span></div>${rows}` : '');
  const idle = !groups.working.length && STAGE_NOTE[topic.phase] && ['spec', 'plan', 'simplify', 'verify', 'report'].includes(topic.phase)
    ? `<div class="wr">${dot('working')}<div><b>${esc(STAGE_NOTE[topic.phase])}</b></div></div>` : '';
  // What waits on you without being a task (a report, the spec interview, a ship) is in the sidebar and the inbox, not here.
  const picked = taskOf(topic, ui.task.get(name));
  const wanted = ui.sideTab.get(name) || 'activity';
  const tab = wanted === 'task' && !picked ? 'activity' : wanted;
  const tabs = { task: () => taskPanel(topic, picked, dropped && picked.status !== 'done' ? 'next' : taskState(picked)), activity: activityTab, spec: specTab, reports: reportsTab, details: detailsTab };
  return `<main class="main" id="main">${topicHead(topic, 'topic')}
    ${(topic.errors || []).length ? `<div class="alert"><b>Some files could not be read.</b><ul class="list">${topic.errors.map((e) => `<li class="mono wrap">${esc(e)}</li>`).join('')}</ul></div>` : ''}
    <div class="tw"><div class="tl" data-s="topic-${esc(name)}">
      ${group('Waiting on you', groups.waiting.map((t) => taskRow(topic, t, 'waiting')).join(''), groups.waiting.length)}
      ${group('Working', groups.working.map((t) => taskRow(topic, t, 'working')).join('') + idle, groups.working.length)}
      ${group(dropped ? 'Not finished' : 'Next', groups.next.map((t) => taskRow(topic, t, 'next')).join(''), groups.next.length)}
      ${group('Done', groups.done.map((t) => taskRow(topic, t, 'done')).join(''), groups.done.length)}
      ${!(topic.tasks || []).length && !idle ? '<p class="d pad">No tasks yet. The planner writes them in the plan step.</p>' : ''}
      ${lanesCard(topic)}</div>
    <aside class="sd" aria-label="About this topic"><div class="rz" role="separator" aria-orientation="vertical" tabindex="0" aria-label="Width of the side panel. Drag to resize, press twice to reset. Arrow keys resize it; Home resets it." data-k="rz"></div>${tabBar([...(picked ? [['task', `Task ${picked.id}`]] : []), ['activity', 'Activity'], ['spec', 'Spec'], ['reports', `Reports${(topic.attempts || []).length ? ` ${topic.attempts.length}` : ''}`], ['details', 'Details']], tab, 'side-tab', 'About this topic')}
      <div class="sdb" data-s="side-${esc(name)}-${tab}${tab === 'task' ? `-${esc(picked.id)}` : ''}" role="tabpanel">${(tabs[tab] || activityTab)(topic)}</div></aside></div></main>`;
}

// ---------- review: the changed files of an attempt, read from git each time ----------
const READ_KEY = 'factory.read';
const readMarks = () => store.json(READ_KEY, {});
const markKey = (topic, repo, f) => `${topic}|${repo.repo}@${repo.sha}|${f.path}`;
function setRead(key, on) {
  const m = readMarks();
  if (on) m[key] = 1; else delete m[key];
  const keys = Object.keys(m);
  if (keys.length > 4000) keys.slice(0, keys.length - 4000).forEach((k) => delete m[k]); // old attempts fall out
  store.set(READ_KEY, JSON.stringify(m));
}
const notesKey = (vk) => `factory.notes.${vk}`;
const notesOf = (vk) => store.json(notesKey(vk), []);
const saveNotes = (vk, list) => store.set(notesKey(vk), JSON.stringify(list));
const fileKey = (repo, f) => `${repo.repo}\t${f.path}`;
const lineCount = (f) => (f.added || 0) + (f.deleted || 0);
// Every changed file with the repository it is in, in the order the page lists them: by task, then by path.
function filesOf(c) {
  const order = new Map((c.tasks || []).map((t, i) => [t.id, i]));
  const out = [];
  (c.repos || []).forEach((repo) => repo.files.forEach((f) => out.push({ repo, f })));
  return out.sort((a, b) => (order.get(a.f.task) ?? 1e9) - (order.get(b.f.task) ?? 1e9) || a.repo.repo.localeCompare(b.repo.repo) || a.f.path.localeCompare(b.f.path));
}
const filterOf = (vk, routeTask) => (ui.filter.has(vk) ? ui.filter.get(vk) : (routeTask || ''));
const shownFiles = (c, filter) => filesOf(c).filter((x) => !filter || (filter === '-' ? !x.f.task : x.f.task === filter));
// The open file: the one the reader chose, else the first the report says to look at, else the first not read.
function currentFile(vk, topic, shown) {
  const want = ui.file.get(vk);
  const marks = readMarks();
  const unread = (x) => !marks[markKey(topic, x.repo, x.f)];
  return shown.find((x) => fileKey(x.repo, x.f) === want) || shown.find((x) => x.f.look && unread(x)) || shown.find(unread) || shown[0] || null;
}
function parseDiff(text) {
  const out = { binary: /^Binary files |^GIT binary patch/m.test(text), hunks: [] };
  let h = null, o = 0, n = 0;
  text.split('\n').forEach((line) => {
    const m = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@ ?(.*)$/.exec(line);
    if (m) { o = +m[1]; n = +m[2]; h = { head: m[3], from: n, rows: [] }; out.hunks.push(h); return; }
    if (!h || line.startsWith('\\')) return;
    const t = line[0];
    if (t === '+') h.rows.push({ t, n: n++, s: line.slice(1) });
    else if (t === '-') h.rows.push({ t, o: o++, s: line.slice(1) });
    else if (t === ' ') h.rows.push({ t, o: o++, n: n++, s: line.slice(1) });
  });
  return out;
}
const SEVERITY = { high: 0, 높음: 0, medium: 1, 중간: 1, low: 2, 낮음: 2 };
function splitRisk(x) {
  const m = /^\s*(high|medium|low|높음|중간|낮음)\b[\s:·-]*/i.exec(String(x)) || /^\s*(높음|중간|낮음)[\s:·-]*/.exec(String(x));
  return m ? { rank: SEVERITY[m[1].toLowerCase()], sev: m[1], text: String(x).slice(m[0].length) } : { rank: 3, sev: null, text: String(x) };
}
const riskItems = (items) => (items || []).map(splitRisk).sort((a, b) => a.rank - b.rank);
const riskRender = (r) => `${r.sev ? `<span class="pill ${['red', 'peach', ''][r.rank] || ''} sev">${esc(r.sev)}</span> ` : ''}${md(r.text)}`;
// Review notes: what the verifier saw by reading. `Consider:` first; none of them is a verdict.
const NOTE_RANK = { consider: 0, nit: 1, fyi: 2 };
function noteItems(items) {
  return (items || []).map((x) => {
    const m = /^\s*(consider|nit|fyi)\s*:\s*/i.exec(String(x));
    return m ? { rank: NOTE_RANK[m[1].toLowerCase()], label: m[1], text: String(x).slice(m[0].length) } : { rank: 3, label: null, text: String(x) };
  }).filter((x) => x.label || !/^(none|없음)\.?$/i.test(x.text.trim())).sort((a, b) => a.rank - b.rank);
}
const noteRender = (x) => `${x.label ? `<span class="pill ${x.rank === 0 ? 'peach' : ''} sev">${esc(x.label)}</span> ` : ''}${md(x.text)}`;
// What the report says about a line of this file: risks, review notes and where to look first.
function reportMarks(r, repo, f) {
  if (!r || r.error) return [];
  const at = (text) => {
    const m = /^`?([^\s:`]+):(\d+)`?\s*(?:[—–-]\s*)?([\s\S]*)$/.exec(String(text).trim());
    if (!m) return null;
    const hit = m[1] === f.path || m[1] === `${repo.repo}/${f.path}` || f.path.endsWith(`/${m[1]}`);
    return hit ? { line: +m[2], text: m[3] } : null;
  };
  const out = [];
  riskItems(r.risks).forEach((x) => { const a = at(x.text); if (a) out.push({ ...a, who: 'risk reviewer', label: x.sev ? `${x.sev.charAt(0).toUpperCase()}${x.sev.slice(1)} risk` : 'Risk', cls: x.rank === 0 ? 'bad' : 'wa' }); });
  noteItems(r.review_notes).forEach((x) => { const a = at(x.text); if (a) out.push({ ...a, who: 'verifier, by reading', label: x.label || 'Note', cls: x.rank === 0 ? 'wa' : '' }); });
  (r.look_first || []).forEach((x) => { const a = at(`${x.location} — ${x.why || ''}`); if (a) out.push({ ...a, who: 'report', label: 'Look first', cls: 'wa' }); });
  return out;
}
const ROW_LIMIT = 4000; // rows of one file drawn at once; a longer diff says how much is left out
function diffView(vk, d, repo, f, marks, notes, canNote) {
  if (d.binary) return '<p class="d pad">A binary file. There is no text to show.</p>';
  if (!d.hunks.length) return '<p class="d pad">No text changed in this file (a rename or a mode change).</p>';
  let drawn = 0, cutRows = 0;
  const mine = notes.filter((x) => x.repo === repo.repo && x.path === f.path);
  const seen = new Set();
  const after = (n) => {
    seen.add(n);
    const boxes = marks.filter((m) => m.line === n).map((m) => `<div class="nt"><b class="${m.cls}">${esc(m.label)}</b> <span class="d">· ${esc(m.who)}</span><div class="wrap">${md(m.text)}</div></div>`);
    mine.filter((x) => x.line === n).forEach((x) => boxes.push(`<div class="nt me"><b>Your note</b> <span class="d">· line ${n}</span>
      <button type="button" class="linkbtn" data-act="note-del" data-id="${esc(x.id)}" data-k="nd-${esc(x.id)}">Remove</button><div class="wrap pre">${esc(x.text)}</div></div>`));
    const w = ui.noteAt;
    if (w && w.vk === vk && w.repo === repo.repo && w.path === f.path && w.line === n) {
      boxes.push(`<div class="nt me edit"><label for="note-ta"><b>Your note on line ${n}</b></label>
        <textarea id="note-ta" rows="3" data-k="note-ta"></textarea>
        <div class="row"><button type="button" class="btn primary" data-act="note-save" data-k="note-save">Save note</button><button type="button" class="btn" data-act="note-cancel" data-k="note-cancel">Cancel</button>
          <span class="d">Notes stay in this browser until you copy them as feedback.</span></div></div>`);
    }
    return boxes.join('');
  };
  const html = d.hunks.map((h) => {
    const rows = h.rows.map((r) => {
      if (drawn >= ROW_LIMIT) { cutRows += 1; return ''; }
      drawn += 1;
      const num = r.n != null && canNote
        ? `<button type="button" class="ln" data-act="note" data-line="${r.n}" data-k="ln-${r.n}" aria-label="Add a note on line ${r.n}" title="Add a note on line ${r.n}">${r.n}</button>` : `<span class="ln">${r.n ?? ''}</span>`;
      return `<div class="dr ${r.t === '+' ? 'a' : r.t === '-' ? 'z' : ''}"><span class="lo">${r.o ?? ''}</span>${num}<span class="sg" aria-hidden="true">${r.t === ' ' ? '' : r.t === '-' ? '−' : '+'}</span><code>${esc(r.s) || ' '}</code></div>${r.n != null ? after(r.n) : ''}`;
    }).join('');
    return `<div class="dh">${h.head ? esc(h.head) : `From line ${h.from}`}</div>${rows}`;
  }).join('');
  // What the report says about a line this diff does not show still belongs to the file: list it under the diff.
  const off = marks.filter((m) => !seen.has(m.line)).map((m) => `<div class="nt"><b class="${m.cls}">${esc(m.label)}</b> <span class="d">· ${esc(m.who)} · line ${m.line}, outside the changed lines</span><div class="wrap">${md(m.text)}</div></div>`).join('');
  return `<div class="df">${html}</div>${off}${cutRows ? `<p class="d pad">${cutRows} more lines of this file are not drawn. Open the file in your editor to read them.</p>` : ''}`;
}
const verdictMark = (v) => { const u = String(v || '').toUpperCase(); return u === 'PASS' ? '<span class="ok">✓</span>' : u === 'FAIL' ? '<span class="bad">✕</span>' : '<span class="wa">!</span>'; };
const normVerdict = (v) => String(v || '').toUpperCase().replace(/[\s_-]+/g, ' ').trim();
function compareNote(r, prev, topic) {
  if (!prev) return `<p class="d">Loading attempt ${r.n - 1}…</p>`;
  if (prev.error) return `<p class="d">Could not load attempt ${r.n - 1}: ${esc(prev.error)}</p>`;
  const changed = [], added = [];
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
  return `<p class="note wrap">${parts.join(' ')}</p>`;
}
const listOr = (items, empty, render = (x) => md(x)) => (items && items.length ? `<ul class="list">${items.map((x) => `<li class="wrap">${render(x)}</li>`).join('')}</ul>` : `<p class="d">${empty}</p>`);
function reviewAside(vk, name, topic, r, check) {
  if (!r) return '<p class="d pad">Loading the report…</p>';
  if (r.error) return `<div class="pad"><p class="bad">The report is not available.</p><p class="d wrap">${esc(r.error)}</p></div>`;
  const pending = !r.decision || r.decision === 'pending';
  const tab = ui.revTab.get(vk) || 'summary';
  const pass = (r.acs || []).filter((a) => normVerdict(a.verdict) === 'PASS').length;
  const cmp = compareOn.has(vk);
  const prev = r.n > 1 ? reports.get(`${name}/${r.n - 1}`) : null;
  const notes = noteItems(r.review_notes);
  const scr = { checks: [], findings: [], looks: [], ...(r.ui || {}) };
  const was = (ac) => {
    if (!cmp || !prev || prev.error) return '';
    const p = (prev.acs || []).find((x) => x.id === ac.id);
    if (!p) return '<span class="was">new</span>';
    return normVerdict(p.verdict) === normVerdict(ac.verdict) ? '' : `<span class="was">was ${esc(normVerdict(p.verdict))}</span>`;
  };
  const body = {
    summary: () => `<div class="pad stack">
      ${pending ? '' : `<div class="note"><b>Decision recorded: ${esc(r.decision)}</b>${r.approved_trees ? ` <span class="d">trees <span class="mono">${esc(r.approved_trees)}</span></span>` : ''}${r.feedback ? `<div class="quote">${esc(r.feedback)}</div>` : ''}</div>`}
      <p class="wrap">${md(r.summary)}</p>
      ${r.change ? `<p class="d wrap">Change, as the report counts it: ${esc(r.change)}</p>` : ''}
      ${r.n > 1 ? `<div class="stack"><div><button type="button" class="btn" data-act="compare" data-k="cmp" aria-pressed="${cmp}">Compare with #${r.n - 1}</button></div>${cmp ? compareNote(r, prev, topic) : ''}</div>` : ''}
      <div><h3>Not verified</h3>${listOr(r.not_verified, 'Everything was verified.')}</div>
      <div><h3>Assumptions and deviations</h3>${listOr(r.assumptions, 'None reported.')}</div>
      ${notes.length ? `<div><h3>Review notes <span class="d">seen by reading, not verdicts</span></h3>${listOr(notes, '', noteRender)}</div>` : ''}
      <div><h3>Simplification</h3><p class="wrap">${md(r.simplification)}</p></div></div>`,
    criteria: () => `${check && !check.ok ? checkNotice(topic) : ''}${(r.acs || []).length ? (r.acs || []).map((ac) => `<div class="ac">${verdictMark(ac.verdict)}<span class="mono">${esc(ac.id)}</span><span class="wrap">${md(ac.evidence)} ${was(ac)}<span class="d"> · ${dash(ac.repo)}${normVerdict(ac.verdict) === 'PASS' ? '' : ` · ${esc(ac.verdict || 'no verdict')}`}</span></span></div>`).join('')
      : '<p class="d pad">The report has no acceptance criteria table.</p>'}<p class="d pad">Copied from the verifier, unedited.</p>`,
    risks: () => `<div class="pad stack"><div><h3>Risks</h3>${listOr(riskItems(r.risks), 'No risks reported.', riskRender)}</div>
      <div><h3>Where to look first</h3>${listOr(r.look_first, 'Nothing listed.', (x) => `<span class="mono">${dash(x.location)}</span><br><span class="d">${md(x.why || '')}</span>`)}</div></div>`,
    checks: () => `<div class="pad stack"><div><h3>Checks only you can do</h3>${listOr(r.human_checks, 'None listed.')}</div></div>`,
    screens: () => `${scr.checks.map((c) => `<div class="ac">${/^N\/A/i.test(normVerdict(c.verdict)) ? '<span class="d">–</span>' : verdictMark(c.verdict)}<span class="mono">${esc(c.id)}</span><span class="wrap"><b>${esc(c.name || '')}</b> ${md(c.evidence)}${/^PASS/i.test(normVerdict(c.verdict)) ? '' : `<span class="d"> · ${/^N\/A/i.test(normVerdict(c.verdict)) ? 'does not apply' : esc(c.verdict || 'no verdict')}</span>`}</span></div>`).join('')}
      <p class="d pad">Copied from the ui-reviewer, unedited. It opened the app in a browser at each width.</p>
      <div class="pad stack"><div><h3>Findings</h3>${listOr(scr.findings, 'Nothing new was found.')}</div>
      <div><h3>Noticed <span class="d">not verdicts</span></h3>${listOr(scr.looks, 'Nothing noted.')}</div>
      <div><h3>Screenshots</h3>${(r.shots || []).length ? `<div class="shots">${r.shots.map((f) => `<a href="/api/topics/${encodeURIComponent(name)}/shots/${encodeURIComponent(f)}" target="_blank" rel="noopener"><img loading="lazy" alt="${esc(f)}" src="/api/topics/${encodeURIComponent(name)}/shots/${encodeURIComponent(f)}"><span class="d mono">${esc(f)}</span></a>`).join('')}</div>` : '<p class="d">None on disk. They are kept in work/ui/ until the decision is recorded.</p>'}</div></div>`,
  };
  return `${tabBar([['summary', 'Summary'], ['criteria', `Criteria ${pass}/${(r.acs || []).length}`], ['risks', `Risks ${(r.risks || []).length}`], ...(scr.checks.length ? [['screens', `Screens ${scr.checks.filter((c) => /^(PASS|N\/A)/i.test(normVerdict(c.verdict))).length}/${scr.checks.length}`]] : []), ['checks', `Checks ${(r.human_checks || []).length}`]], tab, 'rev-tab', 'The report')}
    <div class="sdb" data-s="rev-${esc(vk)}-${tab}" role="tabpanel">${(body[tab] || body.summary)()}</div>`;
}
function liveAside(topic, cur) {
  const t = cur && cur.f.task && taskOf(topic, cur.f.task);
  const res = t && t.result;
  return `<div class="pad stack">
    ${t ? `<div><h3>${esc(t.id)} ${esc(taskName(t))}</h3><p class="d">${esc(t.status)}${t.usage ? ` · ${dur(t.usage.seconds)} · ${costOf(t.usage)}` : ''}</p>
      ${res && res.per_ac.length ? `<ul class="list">${res.per_ac.map((l) => `<li class="wrap">${esc(l)}</li>`).join('')}</ul>` : ''}</div>` : ''}
    <div><h3>Criteria, risks and approval</h3><p class="d">They appear when the verifier has judged the whole attempt. This page shows what is merged into the topic branch so far.</p></div></div>`;
}
function reviewView(name, n, routeTask) {
  const topic = findTopic(name);
  if (!topic) return topicView(name);
  const vk = `${name}/${tagOf(n)}`;
  const live = n == null;
  const c = changes.get(vk);
  const r = live ? null : reports.get(vk);
  const atts = (topic.attempts || []).slice().sort((a, b) => a.n - b.n);
  const pending = !!r && !r.error && (!r.decision || r.decision === 'pending');
  const check = pending && String(topic.attempt) === String(n) ? topic.check : null;
  const seg = atts.map((a) => `<a href="${reportHref(name, a.n)}" data-k="seg-${a.n}"${a.n === n ? ' aria-current="page"' : ''}>#${esc(a.n)} ${esc(a.decision || 'pending')}${a.ac_total != null ? ` ${esc(a.ac_pass ?? '–')}/${esc(a.ac_total)}` : ''}</a>`).join('');
  const branches = [...new Set((topic.repos || []).map((x) => x.branch).filter(Boolean))];
  const status = live ? '<span class="sp d">No verdict yet</span>'
    : !r || r.error ? '' : !pending ? `<span class="sp ${r.decision === 'approved' ? 'ok' : 'bad'}">${esc(r.decision)}</span>`
      : check && !check.ok ? '<span class="sp bad">Not ready to approve</span>' : '<span class="sp wa">Waiting for your decision</span>';
  const building = topic.attempt != null && !['shipped', 'dropped'].includes(topic.phase) && !atts.some((x) => String(x.n) === String(topic.attempt));
  const nowLink = live || building ? `<a href="${liveHref(name)}" data-k="seg-live"${live ? ' aria-current="page"' : ''}>#${dash(topic.attempt)} in progress</a>` : '';
  const head = `${topicHead(topic, 'review')}<div class="rb">${seg || nowLink ? `<nav class="seg" aria-label="Attempts">${seg}${nowLink}</nav>` : ''}
    ${live ? '<span class="d">merged work only</span>' : ''}
    <span class="d wrap">${esc([(topic.repos || []).map((x) => x.repo).filter(Boolean).join(', '), branches.join(', ')].filter(Boolean).join(' · '))}</span>${status}</div>`;
  let left, center = '', cur = null;
  if (!c || c === 'loading') {
    left = '<p class="d pad">Reading the changes from git…</p>';
  } else if (c.error) {
    left = `<div class="pad"><p class="bad">The changes could not be read.</p><p class="d wrap">${esc(c.error)}</p></div>`;
  } else {
    const all = filesOf(c);
    const filter = filterOf(vk, routeTask);
    const shown = shownFiles(c, filter);
    const marks = readMarks();
    const isRead = (x) => !!marks[markKey(name, x.repo, x.f)];
    cur = currentFile(vk, name, shown);
    const total = shown.reduce((s, x) => s + lineCount(x.f), 0);
    const left0 = shown.filter((x) => !isRead(x)).reduce((s, x) => s + lineCount(x.f), 0);
    const groupIds = [...new Set(all.map((x) => x.f.task || '-'))];
    const chips = groupIds.length > 1 ? `<div class="fc" role="group" aria-label="Show the files of">${[['', 'All'], ...groupIds.map((g) => [g, g === '-' ? 'No task' : g])].map(([g, label]) => `<button type="button" data-act="flt" data-flt="${esc(g)}" data-k="flt-${esc(g)}" aria-pressed="${filter === g}">${esc(label)}</button>`).join('')}</div>` : '';
    const many = (c.repos || []).length > 1;
    const groups = [...new Set(shown.map((x) => x.f.task || '-'))].map((g) => {
      const t = (c.tasks || []).find((x) => x.id === g);
      const mine = shown.filter((x) => (x.f.task || '-') === g);
      const shut = ui.shut.has(`${vk}/${g}`);
      const reqs = t ? (t.requirements || []).map((q) => `${q.id}${q.title ? ` ${q.title}` : ''}`).join(', ') || t.reqs || '' : 'Owned by no task in the plan';
      return `<button type="button" class="tg" data-act="shut" data-g="${esc(g)}" data-k="tg-${esc(g)}" aria-expanded="${!shut}"><span class="cv${shut ? '' : ' dn'}" aria-hidden="true"></span><span><b>${t ? `${esc(t.id)} ${esc(t.title || '')}` : 'No task'}</b>
          <span class="d">${esc(reqs)} · ${plural(mine.length, 'file')}</span></span></button>
        ${shut ? '' : mine.map((x) => {
    const k = fileKey(x.repo, x.f);
    const on = cur && fileKey(cur.repo, cur.f) === k;
    return `<button type="button" class="fl${isRead(x) ? ' rd' : ''}${on ? ' on' : ''}" data-act="file" data-file="${esc(k)}" data-k="fl-${esc(k)}" title="${esc(x.f.path)}"${on ? ' aria-current="true"' : ''}>
          <span class="c" aria-hidden="true">${isRead(x) ? '✓' : ''}</span><span class="mono nmf">${esc(x.f.path.split('/').pop())}${many ? ` <span class="d">${esc(x.repo.repo)}</span>` : ''}${isRead(x) ? '<span class="vh"> read</span>' : ''}</span>
          <span class="nm">${x.f.added == null ? 'binary' : `<span class="pl">+${x.f.added}</span> <span class="mi">−${x.f.deleted}</span>`}</span>
          ${x.f.look ? `<em>Look first${x.f.look === true ? '' : ` · line ${x.f.look}`}</em>` : ''}</button>`;
  }).join('')}`;
    }).join('');
    const more = (c.repos || []).reduce((s, x) => s + (x.more || 0), 0);
    left = `${(c.problems || []).length ? `<div class="alert small"><b>Some changes could not be read.</b><ul class="list">${c.problems.map((p) => `<li class="wrap">${esc(p)}</li>`).join('')}</ul></div>` : ''}
      ${all.length ? `<div class="lf"><b>${plural(left0, 'line')} left</b> <span class="d">· ${shown.filter(isRead).length} of ${plural(shown.length, 'file')} read</span>
        <div class="pb" role="img" aria-label="${pct(total - left0, total)}% of the changed lines read"><i style="width:${pct(total - left0, total)}%"></i></div></div>${chips}${groups}
        ${more ? `<p class="d pad">${more} more files are not listed.</p>` : ''}`
      : ((c.problems || []).length ? '' : '<p class="d pad">Nothing is changed on the topic branch yet.</p>')}
      <p class="d pad">Read from git when you open this page. Nothing is stored but your read marks and notes, in this browser.</p>`;
    if (cur) {
      const d = diffs.get(`${vk}/${cur.repo.repo}@${cur.repo.sha}\t${cur.f.path}`);
      const t = (c.tasks || []).find((x) => x.id === cur.f.task);
      const read = isRead(cur);
      center = `<div class="fh"><b class="mono wrap">${esc(cur.f.path)}</b><span class="d">${esc([cur.repo.repo, t ? `${t.id} ${t.title || ''}`.trim() : 'no task', `${cur.repo.base}…${cur.repo.sha || cur.repo.head}`].join(' · '))}</span>
          <button type="button" class="btn sp" data-act="read" data-k="read" aria-pressed="${read}">${read ? 'Mark as unread' : 'Mark as read'} <kbd>V</kbd></button></div>
        ${!d || d === 'loading' ? '<p class="d pad">Reading the diff…</p>' : d.error ? `<p class="bad pad">The diff could not be read: ${esc(d.error)}</p>`
    : `${d.cut ? '<p class="d pad">This diff is long and was cut. Open the file in your editor for the rest.</p>' : ''}${diffView(vk, parseDiff(d.diff), cur.repo, cur.f, live ? [] : reportMarks(r, cur.repo, cur.f), live ? [] : notesOf(vk), !live && pending)}`}`;
    }
  }
  const notes = live ? [] : notesOf(vk);
  const bar = live || !r || r.error ? '' : pending
    ? `<div class="db">${check ? (check.ok ? '<span><b class="ok">✓ Report check passed</b> <span class="d">the table matches the verifier and the header matches the code</span></span>'
      : `<span class="wrap"><b class="bad">✕ Report check failed</b> <span class="d">${esc((check.problems || [])[0] || '')}${(check.problems || []).length > 1 ? ` and ${check.problems.length - 1} more` : ''}</span></span>`) : '<span class="d">The decision is typed by you in the orchestrator session.</span>'}
        <span class="sp"></span>
        <button type="button" class="btn" data-act="feedback" data-topic="${esc(name)}" data-n="${esc(n)}" data-k="bar-fb">Give feedback${notes.length ? ` · ${plural(notes.length, 'note')}` : ''}</button>
        <button type="button" class="btn${check && !check.ok ? '' : ' primary'}" data-act="approve" data-topic="${esc(name)}" data-n="${esc(n)}" data-k="bar-ap">Approve</button></div>`
    : `<div class="db"><span><b class="${r.decision === 'approved' ? 'ok' : 'bad'}">Decision recorded: ${esc(r.decision)}</b></span></div>`;
  return `<main class="main" id="main">${head}
    <div class="rp"><div class="rl" data-s="rl-${esc(vk)}">${left}</div>
      <div class="rc" data-s="rc-${esc(vk)}-${cur ? esc(fileKey(cur.repo, cur.f)) : ''}">${center}</div>
      <aside class="ra" aria-label="${live ? 'The task of this file' : 'The report'}"><div class="rz" role="separator" aria-orientation="vertical" tabindex="0" aria-label="Width of the side panel. Drag to resize, press twice to reset. Arrow keys resize it; Home resets it." data-k="rz"></div>${live ? `<div class="sdb">${liveAside(topic, cur)}</div>` : reviewAside(vk, name, topic, r, check)}</aside></div>${bar}</main>`;
}

// ---------- health: the open items of the last check, by repository ----------
const SEVS = ['P0', 'P1', 'P2'];
const FOUND_BY = {
  review: 'Agent review', lint: 'Linter',
  cycle: 'Import analysis by the script', complexity: 'Line and branch count by the script',
};
// A confirmed finding always has evidence; an item that 1.6.0 wrote has none until a check confirms it again.
const foundBy = (i) => (i.source === 'review' && i.evidence.length ? 'Agent review, confirmed by a second agent' : FOUND_BY[i.source] || esc(i.source));
const healthRepos = () => (S.health && S.health.repos) || [];
const healthHot = () => healthRepos().reduce((n, r) => n + r.items.filter((i) => i.sev === 'P0' || i.sev === 'P1').length, 0);
const bySeverity = (items) => [...items].sort((a, b) => SEVS.indexOf(a.sev) - SEVS.indexOf(b.sev));
const sevPill = (sev) => `<span class="pill sev${{ P0: ' red', P1: ' peach' }[sev] || ''}">${esc(sev)}</span>`;
const plain = (title) => esc(title).replace(/`/g, ''); // a title is set in bold: no code marks inside it
const healthPlace = (i) => (i.path === '-' ? i.function : [i.path, i.function].filter((x) => x && x !== '-').join(' '));
const copyLink = (text, k) => `<button type="button" class="linkbtn" data-act="copy-text" data-text="${esc(text)}" data-k="${k}">Copy</button>`;

function healthRow(repo, i, picked) {
  return `<button type="button" class="it hi${picked ? ' on' : ''}" data-act="health" data-href="${esc(healthHref(repo.name, i.id))}" data-k="hi-${esc(repo.name)}-${esc(i.id)}"${picked ? ' aria-current="true"' : ''}>
    ${sevPill(i.sev)}<b class="wrap">${plain(i.title)}</b><span class="d">${sinceDay(i.since)}</span>
    <span class="x d wrap"><span class="mono">${esc(i.id)}</span> · <span class="mono">${esc(healthPlace(i))}</span> · ${i.source === 'cycle' ? 'import cycle' : esc(i.source)}</span></button>`;
}
function healthGroup(repo, picked) {
  if (repo.error) {
    return `<div class="gh">${esc(repo.name)} <span>cannot be read</span></div>
      <p class="d pad wrap">${esc(repo.error)}. Fix the file by hand; the dashboard only reads it.</p>`;
  }
  if (!repo.checked && !repo.items.length) {
    return `<div class="gh">${esc(repo.name)} <span>never checked</span></div>
      <p class="d pad">Run <span class="mono">/the-factory:check-health</span> in a Claude session inside this repository.</p>`;
  }
  const facts = [
    repo.checked ? `<span data-checked="${esc(repo.checked)}">${checkedAgo(repo.checked)}</span>${repo.commit ? ` at <span class="mono">${esc(repo.commit)}</span>` : ''}` : '',
    ...SEVS.map((sev) => [repo.items.filter((i) => i.sev === sev).length, sev]).filter(([n]) => n).map(([n, sev]) => `${n} ${sev}`),
    esc(repo.coverage),
  ].filter(Boolean).join(' · ');
  return `<div class="gh">${esc(repo.name)} <span>${facts}</span></div>
    ${repo.items.length ? bySeverity(repo.items).map((i) => healthRow(repo, i, i === picked)).join('') : '<p class="d pad">Nothing is open in this repository.</p>'}`;
}
function healthProof(i, key) {
  const frame = (head, body, more = '') => `<div class="pf"><div class="df" style="padding:0"><div class="dh">${head}</div></div>${body}${more}</div>`;
  const line = (n, html) => `<div class="dr"><span class="ln">${n}</span>${html}</div>`;
  if (i.span) { // a long function: where it starts and ends says more than its first line
    const { start: from, end: to, branches } = i.span;
    return `<div class="pfs">${frame(`<span>${esc(i.evidence[0].path)}</span>`, `<div class="df">${line(from, `<span class="d"><code>${esc(i.function)}()</code> starts</span>`)}${line('⋮', `<span class="d">${plural(to - from + 1, 'line')}${branches == null ? '' : `, ${plural(branches, 'branch', 'branches')}`}</span>`)}${line(to, '<span class="d">ends</span>')}</div>`)}</div>`;
  }
  const left = i.evidence_total - i.evidence.length;
  const listed = left > 0 && i.source === 'lint'; // one rule in many files: the places, without their code
  const files = new Map();
  if (!listed) i.evidence.forEach((e) => files.set(e.path, [...(files.get(e.path) || []), e]));
  const frames = [...files].map(([path, lines]) => {
    // Which way an import goes is said beside the file; any other note stays under its line.
    const aside = i.source === 'cycle' && lines.length === 1 ? lines[0].note : '';
    const id = `hp-${key}-${esc(path)}`;
    return frame(`<span>${esc(path)}</span>${aside ? `<span class="d">${md(aside)}</span>` : ''}`,
      `<div class="df" tabindex="0" role="group" aria-label="Lines from ${esc(path)}" data-k="${id}" data-sx="${id}">${lines.map((e) => line(e.line, `<code>${esc(e.code)}</code>`)
        + (e.note && !aside ? `<div class="nt"><div class="wrap">${md(e.note)}</div></div>` : '')).join('')}</div>`);
  });
  if (left > 0) {
    frames.unshift(frame(`<span class="d">First ${i.evidence.length} of ${i.evidence_total} places</span>`,
      listed ? `<div class="df">${i.evidence.map((e) => `<span class="pl-row">${esc(e.path)}<span class="d mono">:${e.line}</span></span>`).join('')}</div>` : '',
      i.rerun ? `<div class="more d"><span>${left} more. List them all:</span><span class="mono wrap">${esc(i.rerun)}</span>${copyLink(i.rerun, 'h-rerun')}</div>` : ''));
  }
  return frames.length ? `<div class="pfs">${frames.join('')}</div>` : '';
}
function healthDetail(repo, i) {
  const dismiss = `/the-factory:check-health ignore ${i.id} <reason>`;
  const checks = `open after ${plural(i.checks, 'check')}`;
  return `<div class="row">${sevPill(i.sev)}<span class="mono d">${esc(i.id)}</span><span class="d">in ${esc(repo.name)}</span></div>
    <h2 class="dt-h wrap">${plain(i.title)}</h2>${i.problem && i.problem !== i.title ? `<p class="ld wrap">${md(i.problem)}</p>` : ''}
    ${i.fix ? `<div class="note fix"><h3>What to do</h3><p class="wrap">${md(i.fix)}</p></div>` : '' /* an agent wrote it: never offered as a command to copy */}
    ${healthProof(i, `${esc(repo.name)}-${esc(i.id)}`)}
    <div class="bk"><dl class="kv tight"><dt>Found by</dt><dd>${foundBy(i)}</dd>
      <dt>First seen</dt><dd>${i.since ? `${esc(i.since)}, ` : ''}${checks}</dd>
      <dt>To dismiss</dt><dd class="row"><span class="mono wrap">${esc(dismiss)}</span>${copyLink(dismiss, 'h-dismiss')}</dd></dl></div>`;
}
function healthView(rt) {
  const page = (facts, body) => `<main class="main" id="main"><header class="hd"><h1>Health</h1>${facts ? `<span class="d">${facts}</span>` : ''}</header>${body}</main>`;
  if (S.health && S.health.error) {
    return page('', `<div class="sc" data-s="health"><div class="empty"><p class="wrap">${esc(S.health.error)}</p>
      <p class="d">Fix the file by hand; the dashboard only reads it.</p></div></div>`);
  }
  const repos = healthRepos();
  const all = repos.flatMap((repo) => repo.items.map((item) => ({ repo, item, sev: item.sev })));
  // The address names the item; without one, or when it is gone, the most serious item is open.
  const cur = all.find((x) => x.repo.name === rt.repo && x.item.id === rt.id) || bySeverity(all)[0];
  const hot = healthHot();
  const list = `${repos.map((repo) => healthGroup(repo, cur && cur.item)).join('')}
    <p class="d pad">Read from <span class="mono">.the-factory/HEALTH.md</span>. A repository is listed when it is in the Repos table of PROJECT.md. Items leave this list when a later check finds them fixed, or when you dismiss them.</p>`;
  return page(`${plural(repos.length, 'repository', 'repositories')} · ${plural(all.length, 'open item')} · ${hot} ${hot === 1 ? 'is' : 'are'} P0 or P1`,
    cur ? `<div class="ib"><div class="l" data-s="health-list">${list}</div>
      <section class="dt" data-s="health-${esc(cur.repo.name)}-${esc(cur.item.id)}" aria-label="The chosen finding">${healthDetail(cur.repo, cur.item)}</section></div>`
      : `<div class="sc" data-s="health-list">${list}</div>`);
}

// ---------- cost and history: topics side by side ----------
function usageDetail(topic) {
  const u = topic.usage;
  const t = u.total;
  const roles = Object.entries(u.roles || {}).sort((a, b) => (b[1].cost_usd || 0) - (a[1].cost_usd || 0) || b[1].seconds - a[1].seconds);
  const rows = roles.map(([r, b]) => `<tr><th scope="row">${esc(r)}</th><td>${b.runs}</td><td>${dur(b.seconds)}</td><td>${tok(tokSum(b.tokens))}</td><td>${costOf(b)}</td>
    <td class="grow"><span class="ubar" style="width:${pct(b.cost_usd || 0, t.cost_usd || 0)}%" title="${pct(b.cost_usd || 0, t.cost_usd || 0)}% of the cost"></span></td></tr>`).join('');
  const models = Object.entries(u.models || {}).sort((a, b) => b[1] - a[1]).map(([m, n]) => `${esc(m.replace(/^claude-/, ''))} ${n}`).join(' · ');
  const exact = (u.sources || []).includes('claude-code');
  const running = (u.running || []).map((r) => `${esc(r.task)} ${esc(r.role)}`).join(', ');
  return `<div class="ud"><div class="scroll"><table class="t"><thead><tr><th scope="col">Role</th><th scope="col">Runs</th><th scope="col">Time</th><th scope="col">Tokens</th><th scope="col">Cost</th><th scope="col" class="grow">Share</th></tr></thead><tbody>${rows}</tbody></table></div>
    ${models ? `<p class="d">Replies by model: ${models}</p>` : ''}${running ? `<p class="d">Still running, not counted yet: ${running}</p>` : ''}
    <p class="d">${plural(t.runs, 'recorded run')}, ${tok(tokSum(t.tokens))} tokens. Cost is ${exact ? 'Claude Code\'s own total for a finished pane session, else ' : ''}an estimate from list prices checked ${dash(u.prices_checked)}${(u.fetched_prices || []).length ? ` (${esc(u.fetched_prices.join(', '))} looked up on the pricing page)` : ''}, not a bill. Agent time adds up runs that ran side by side, so it can be longer than the time from the first run to the last.${t.unpriced_replies ? ` ${t.unpriced_replies} replies used a model with no known price and add no cost.` : ''}</p></div>`;
}
function costView() {
  const topics = S.topics || [];
  const total = topics.reduce((s, t) => s + ((t.usage && t.usage.total && t.usage.total.cost_usd) || 0), 0);
  const recorded = topics.filter((t) => t.usage && t.usage.total && t.usage.total.runs).length;
  const row = (t) => {
    const u = t.usage && t.usage.total && t.usage.total.runs ? t.usage : null;
    const isOpen = ui.costOpen.has(t.name);
    const top = u ? Object.entries(u.roles || {}).sort((a, b) => (b[1].cost_usd || 0) - (a[1].cost_usd || 0))[0] : null;
    const share = u && t.budget_usd && u.total.cost_usd != null ? u.total.cost_usd / t.budget_usd : null;
    const none = '<span class="d">–</span>';
    return `<tr><th scope="row"><a href="${topicHref(t.name)}" data-k="ct-${esc(t.name)}">${esc(t.name)}</a><br><span class="d">${esc(STAGE_NOTE[t.phase] || t.phase || '')}</span></th>
      <td>${pips(t, false)}</td>
      <td class="n">${u ? costOf(u.total) : '<span class="d">not recorded</span>'}</td>
      ${!S.budget_usd ? '' : `<td class="hm">${share != null ? `<span class="mt${share >= 1 ? ' over' : share >= 0.8 ? ' near' : ''}" role="img" aria-label="${Math.round(share * 100)}% of the budget"><i style="width:${Math.min(100, share * 100)}%"></i></span> ${Math.round(share * 100)}%` : none}</td>`}
      <td class="hm">${u && u.wall ? dur(u.wall.seconds) : none}</td><td class="hm">${u ? dur(u.total.seconds) : none}</td>
      <td class="hm">${top ? `${esc(top[0])} ${costOf(top[1])}` : none}</td>
      <td>${u ? `<button type="button" class="btn" data-act="cost-open" data-topic="${esc(t.name)}" data-k="co-${esc(t.name)}" aria-expanded="${isOpen}">${isOpen ? 'Hide roles' : 'By role'}</button>` : ''}</td></tr>
      ${u && isOpen ? `<tr class="sub-row"><td colspan="${S.budget_usd ? 8 : 7}">${usageDetail(t)}</td></tr>` : ''}`;
  };
  return `<main class="main" id="main"><header class="hd"><h1>Cost and history</h1><span class="d">${plural(topics.length, 'topic')} · ${money(total)} recorded in ${recorded}</span></header>
    <div class="sc" data-s="cost">${topics.length ? `<div class="scroll"><table class="ct"><thead><tr><th scope="col">Topic</th><th scope="col">Attempts</th><th scope="col">Cost</th>${S.budget_usd ? '<th scope="col" class="hm">Budget</th>' : ''}<th scope="col" class="hm">First run to last</th><th scope="col" class="hm">Agent time</th><th scope="col" class="hm">Most spent on</th><th scope="col"><span class="vh">Details</span></th></tr></thead>
      <tbody>${topics.map(row).join('')}</tbody></table></div>` : '<div class="empty"><p class="d">No topics yet.</p></div>'}
      <p class="d pad">Attempts: red rejected, green approved, blue in hand. ${S.budget_usd ? `The budget is ${money(S.budget_usd)} per topic (<span class="mono">topic-budget-usd</span> in PROJECT.md). It warns at 80% and stops nothing.` : ''} A topic without recorded runs was run before time and cost were recorded.</p></div></main>`;
}

// ---------- render ----------
function render() {
  const app = $('#app');
  if (!S) { app.innerHTML = `<main class="main"><p class="d pad">${offline ? 'Waiting for the dashboard server…' : 'Loading…'}</p></main>`; return; }
  const rt = route();
  // Keep the reader where they were: each scrolling pane, the focus and an unsaved note survive a re-render.
  const tops = new Map([...app.querySelectorAll('[data-s]')].map((el) => [el.dataset.s, el.scrollTop]));
  const lefts = new Map([...app.querySelectorAll('[data-sx]')].map((el) => [el.dataset.sx, el.scrollLeft]));
  const y = window.scrollY;
  const focusK = document.activeElement && document.activeElement.closest && document.activeElement.closest('[data-k]');
  const fk = focusK && app.contains(focusK) ? focusK.dataset.k : null;
  const ta = $('#note-ta');
  const draft = ta ? { text: ta.value, a: ta.selectionStart, b: ta.selectionEnd } : null;
  const view = rt.view === 'topic' ? topicView(rt.topic) : rt.view === 'review' ? reviewView(rt.topic, rt.n, rt.task) : rt.view === 'tcost' ? topicCostView(rt.topic) : rt.view === 'cost' ? costView() : rt.view === 'health' ? healthView(rt) : inboxView();
  app.innerHTML = sidebar(rt) + view;
  app.querySelectorAll('[data-s]').forEach((el) => { if (tops.has(el.dataset.s)) el.scrollTop = tops.get(el.dataset.s); });
  app.querySelectorAll('[data-sx]').forEach((el) => {
    el.scrollLeft = lefts.get(el.dataset.sx) || 0;
    const on = el.querySelector('[aria-selected="true"]');
    if (on && (on.offsetLeft < el.scrollLeft || on.offsetLeft + on.offsetWidth > el.scrollLeft + el.clientWidth)) el.scrollLeft = Math.max(0, on.offsetLeft - 44);
    syncTabs(el);
  });
  const ta2 = $('#note-ta');
  if (ta2 && draft) { ta2.value = draft.text; ta2.setSelectionRange(draft.a, draft.b); }
  if (fk) { const el = app.querySelector(`[data-k="${CSS.escape(fk)}"]`); if (el) el.focus({ preventScroll: true }); }
  window.scrollTo(0, y);
  const n = (S.waiting || []).length;
  const where = rt.view === 'review' ? `${rt.n == null ? 'Changes' : `Attempt ${rt.n}`} · ${rt.topic}` : rt.view === 'topic' ? rt.topic : rt.view === 'tcost' ? `Cost · ${rt.topic}` : rt.view === 'cost' ? 'Cost and history' : rt.view === 'health' ? 'Health' : 'Inbox';
  document.title = `${n ? `(${n}) ` : ''}${where} · the-factory`;
  need(rt);
}

function tick() {
  document.querySelectorAll('[data-started]').forEach((el) => { el.textContent = elapsed(el.dataset.started); });
  document.querySelectorAll('[data-checked]').forEach((el) => { el.textContent = checkedAgo(el.dataset.checked); });
  document.querySelectorAll('[data-day]').forEach((el) => { el.textContent = daysAgo(el.dataset.day); });
}

// Fetch what the current page shows and does not have yet. Each answer renders again, which asks again.
function need(rt) {
  if (rt.view !== 'review' || !findTopic(rt.topic)) return;
  const vk = `${rt.topic}/${tagOf(rt.n)}`;
  if (rt.n != null) {
    loadReport(rt.topic, rt.n);
    if (compareOn.has(vk) && rt.n > 1) loadReport(rt.topic, rt.n - 1);
  }
  const c = changes.get(vk);
  if (!c) {
    changes.set(vk, 'loading');
    api.changes(rt.topic, rt.n).then((j) => changes.set(vk, j), (e) => changes.set(vk, { error: e.message })).then(render);
    return;
  }
  if (c === 'loading' || c.error) return;
  const cur = currentFile(vk, rt.topic, shownFiles(c, filterOf(vk, rt.task)));
  if (!cur) return;
  const dk = `${vk}/${cur.repo.repo}@${cur.repo.sha}\t${cur.f.path}`;
  if (diffs.has(dk)) return;
  diffs.set(dk, 'loading');
  api.diff(rt.topic, rt.n, cur.repo.repo, cur.f.path).then((j) => diffs.set(dk, j), (e) => diffs.set(dk, { error: e.message })).then(render);
}

async function loadReport(topic, n) {
  const key = `${topic}/${n}`;
  if (reports.has(key)) return;
  reports.set(key, null);
  try { reports.set(key, await api.attempt(topic, n)); } catch (e) { reports.set(key, { error: e.message }); }
  render();
}

function notifyNew(s) {
  const now = new Map((s.waiting || []).map((w) => [waitKey(w), w]));
  if (waitingSeen && notifyOn() && document.hidden) {
    [...now].filter(([k]) => !waitingSeen.has(k)).forEach(([k, w]) => {
      try {
        const note = new Notification(`the-factory · ${w.topic}`, { body: `${KINDS[w.kind] || w.kind}: ${w.detail || w.title || ''}`, tag: k });
        note.onclick = () => { window.focus(); ui.pick = k; location.hash = '#/'; note.close(); };
      } catch (e) { /* the browser refused: the tab title still counts */ }
    });
  }
  waitingSeen = new Set(now.keys());
}

function applyState(s) {
  S = s;
  if (MOCK && s.generated_at) mockOffset = Date.now() - Date.parse(s.generated_at);
  (s.topics || []).forEach((t) => {
    // A report that changed on disk (decision recorded, re-verified) is fetched again, and so are its changes.
    (t.attempts || []).forEach((a) => {
      const k = `${t.name}/${a.n}`;
      const sig = JSON.stringify(a);
      if (attemptSig.has(k) && attemptSig.get(k) !== sig) { reports.delete(k); changes.delete(k); }
      attemptSig.set(k, sig);
    });
    // The topic branch moves when a task is merged: read the live changes again then.
    const sig = JSON.stringify((t.tasks || []).map((k) => [k.id, k.status, k.merged]));
    if (liveSig.has(t.name) && liveSig.get(t.name) !== sig) changes.delete(`${t.name}/live`);
    liveSig.set(t.name, sig);
  });
  notifyNew(s);
  render();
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
  if (!rexOn()) return '<p class="d notice">rex is not available, so the dashboard cannot focus a pane. Switch to the orchestrator session yourself.</p>';
  const blocks = S.rex.blocks || [];
  if (!blocks.length) return '<p class="d notice">rex lists no panes. Switch to the orchestrator session yourself.</p>';
  const saved = store.get(`factory.orch.${topic}`);
  const sel = blocks.some((b) => b.id === saved) ? saved : blocks[0].id;
  return `<div class="field"><label for="orch" class="d">Orchestrator pane (remembered for ${esc(topic)})</label>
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
  const failed = t && t.check && !t.check.ok && String(t.attempt) === String(n);
  const canGo = rexOn() && (S.rex.blocks || []).length;
  openModal(`<div class="dialog" role="dialog" aria-modal="true" aria-labelledby="m-h" aria-describedby="m-d">
    <h2 id="m-h">Approve attempt ${esc(n)} · ${esc(topic)}</h2>
    <p id="m-d" class="d">Type this line in the orchestrator session for ${esc(topic)} and send it. The dashboard does not send anything: you paste and send. Approval counts only when you type it there.</p>
    ${failed ? '<p class="field-err">The report check failed: the report no longer matches the verifier\'s result or the current code. Have the orchestrator verify again first.</p>' : ''}
    ${facts.length ? `<p class="facts wrap">You are approving: ${facts.join(' · ')}.</p>` : ''}
    <div class="copyline"><code id="m-line">approve</code><button type="button" class="btn${canGo ? '' : ' primary'}" data-act="copy-line">Copy</button></div>
    ${panePicker(topic)}
    <p id="m-status" class="d" role="status" aria-live="polite"></p>
    <div class="foot"><button type="button" class="btn" data-act="close">Close</button>
      ${canGo ? '<button type="button" class="btn primary" data-act="go-orch">Go to orchestrator pane</button>' : ''}</div></div>`);
}
// The notes left on lines of the diff, as feedback text: one line per note, with its place.
const notesText = (vk) => notesOf(vk).map((x) => `${x.path}:${x.line} — ${x.text.replace(/\s*\n\s*/g, ' ')}`).join('\n');
function feedbackModal(topic, n) {
  const canFocus = rexOn() && (S.rex.blocks || []).length;
  const fromNotes = notesText(`${topic}/${n}`);
  const text = drafts.get(topic) || fromNotes;
  openModal(`<div class="dialog" role="dialog" aria-modal="true" aria-labelledby="m-h" aria-describedby="m-d">
    <h2 id="m-h">Feedback on attempt ${esc(n)} · ${esc(topic)}</h2>
    <p id="m-d" class="d notice">The dashboard does not send anything. ${canFocus ? 'The button copies your feedback and focuses the orchestrator pane;' : 'The button copies your feedback;'} you paste it there and send it.</p>
    <div class="field"><label for="fb">Your feedback</label>
      <textarea id="fb" rows="7" data-topic="${esc(topic)}" aria-describedby="fb-hint fb-err">${esc(text)}</textarea>
      <p id="fb-err" class="field-err" hidden></p>
      <p id="fb-hint" class="d">${fromNotes && !drafts.get(topic) ? 'Filled in from your notes on the diff. ' : ''}The orchestrator decides whether this is a spec change (back to /the-factory:spec) or an implementation defect (next attempt).</p></div>
    ${panePicker(topic)}
    <p id="m-status" class="d" role="status" aria-live="polite"></p>
    <div class="foot"><button type="button" class="btn" data-act="close">Cancel</button>
      <button type="button" class="btn primary" data-act="send-fb">${canFocus ? 'Copy and go to pane' : 'Copy feedback'}</button></div></div>`);
}
function specModal(topic) {
  openModal(`<div class="dialog" role="dialog" aria-modal="true" aria-labelledby="m-h" aria-describedby="m-d">
    <h2 id="m-h">Answer the interview · ${esc(topic)}</h2>
    <p id="m-d" class="d">The questions are asked in the session running <span class="mono">/the-factory:spec ${esc(topic)}</span>. Answer them there; the dashboard does not send anything.</p>
    ${panePicker(topic)}
    <p id="m-status" class="d" role="status" aria-live="polite"></p>
    <div class="foot"><button type="button" class="btn" data-act="close">Close</button>
      ${rexOn() && (S.rex.blocks || []).length ? '<button type="button" class="btn primary" data-act="go-orch">Go to that pane</button>' : ''}</div></div>`);
}

async function copy(text) {
  try { await navigator.clipboard.writeText(text); return true; } catch (e) { return false; }
}

// ---------- events ----------
// The file the review page shows now, with what is needed to mark it or to write a note on it.
function reviewNow() {
  const rt = route();
  if (rt.view !== 'review') return null;
  const vk = `${rt.topic}/${tagOf(rt.n)}`;
  const c = changes.get(vk);
  if (!c || c === 'loading' || c.error) return { rt, vk, shown: [], cur: null };
  const shown = shownFiles(c, filterOf(vk, rt.task));
  return { rt, vk, shown, cur: currentFile(vk, rt.topic, shown) };
}
function toggleRead() {
  const now = reviewNow();
  if (!now || !now.cur) return;
  const key = markKey(now.rt.topic, now.cur.repo, now.cur.f);
  const was = !!readMarks()[key];
  setRead(key, !was);
  let open = now.cur;
  if (!was) { // go on to the next file that is not read
    const marks = readMarks();
    const i = now.shown.indexOf(now.cur);
    open = [...now.shown.slice(i + 1), ...now.shown.slice(0, i)].find((x) => !marks[markKey(now.rt.topic, x.repo, x.f)]) || now.cur;
  }
  ui.file.set(now.vk, fileKey(open.repo, open.f));
  ui.noteAt = null;
  render();
}

// On a narrow window the chosen item is below the list: go to it.
function showDetail(sel = '.dt') {
  if (matchMedia('(max-width:900px)').matches) { const d = $(sel); if (d) d.scrollIntoView({ block: 'start' }); }
}

document.addEventListener('click', async (ev) => {
  const el = ev.target.closest('[data-act]');
  if (!el) return;
  const act = el.dataset.act;
  if (act === 'scrim') { if (ev.target === el) closeModal(); return; }
  if (act === 'skip') return focusHeading();
  if (act === 'tab-more') {
    const bar = el.parentElement.querySelector('.tabs');
    return bar.scrollBy({ left: Number(el.dataset.dir) * Math.max(120, bar.clientWidth * 0.6), behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
  }
  if (act === 'theme') return toggleTheme();
  if (act === 'focus') return focusPane(el.dataset.id, el.dataset.name);
  if (act === 'approve') return approveModal(el.dataset.topic, el.dataset.n);
  if (act === 'feedback') return feedbackModal(el.dataset.topic, el.dataset.n);
  if (act === 'spec') return specModal(el.dataset.topic);
  if (act === 'pick') {
    ui.pick = el.dataset.key;
    render();
    showDetail();
    return;
  }
  if (act === 'health') { // not location.hash: the page would jump to its heading and leave the list
    if (location.hash !== el.dataset.href) history.pushState(null, '', el.dataset.href);
    render();
    showDetail();
    return;
  }
  if (act === 'task') {
    ui.task.set(route().topic, el.dataset.id);
    ui.sideTab.set(route().topic, 'task');
    render();
    return showDetail('.sd');
  }
  if (act === 'side-tab') { ui.sideTab.set(route().topic, el.dataset.tab); return render(); }
  if (act === 'cost-open') {
    if (ui.costOpen.has(el.dataset.topic)) ui.costOpen.delete(el.dataset.topic); else ui.costOpen.add(el.dataset.topic);
    return render();
  }
  if (act === 'notify') {
    if (!canNotify()) return;
    if (notifyOn()) { store.set('factory.notify', '0'); toast('Notifications are off.'); return render(); }
    const answer = Notification.permission === 'granted' ? 'granted' : await Notification.requestPermission();
    if (answer !== 'granted') return toast('The browser did not allow notifications. The tab title still shows how many things wait.', true);
    store.set('factory.notify', '1');
    toast('You are notified when something new waits and this tab is in the background.');
    return render();
  }
  const now = reviewNow();
  if (now) {
    if (act === 'rev-tab') { ui.revTab.set(now.vk, el.dataset.tab); return render(); }
    if (act === 'file') { ui.file.set(now.vk, el.dataset.file); ui.noteAt = null; return render(); }
    if (act === 'flt') { ui.filter.set(now.vk, el.dataset.flt); return render(); }
    if (act === 'shut') { const k = `${now.vk}/${el.dataset.g}`; if (ui.shut.has(k)) ui.shut.delete(k); else ui.shut.add(k); return render(); }
    if (act === 'read') return toggleRead();
    if (act === 'note' && now.cur) {
      ui.file.set(now.vk, fileKey(now.cur.repo, now.cur.f));
      ui.noteAt = { vk: now.vk, repo: now.cur.repo.repo, path: now.cur.f.path, line: +el.dataset.line };
      render();
      const ta = $('#note-ta');
      if (ta) ta.focus();
      return;
    }
    if (act === 'note-cancel') { ui.noteAt = null; return render(); }
    if (act === 'note-save' && ui.noteAt) {
      const text = $('#note-ta').value.trim();
      if (!text) { $('#note-ta').focus(); return; }
      const list = notesOf(now.vk);
      list.push({ id: `${Date.now()}${Math.random().toString(16).slice(2, 6)}`, repo: ui.noteAt.repo, path: ui.noteAt.path, line: ui.noteAt.line, text });
      saveNotes(now.vk, list);
      ui.noteAt = null;
      return render();
    }
    if (act === 'note-del') { saveNotes(now.vk, notesOf(now.vk).filter((x) => x.id !== el.dataset.id)); return render(); }
    if (act === 'compare') {
      if (compareOn.has(now.vk)) compareOn.delete(now.vk); else compareOn.add(now.vk);
      return render();
    }
  }
  if (act === 'copy-cmd') {
    const ok = await copy(el.dataset.cmd);
    return toast(ok ? `Copied ${el.dataset.cmd}. Send it in a Claude session in this home.` : `Copy failed: type ${el.dataset.cmd} yourself.`, !ok);
  }
  if (act === 'copy-text') {
    const ok = await copy(el.dataset.text);
    return toast(ok ? 'Copied.' : `Copy failed: type ${el.dataset.text} yourself.`, !ok);
  }
  if (act === 'close') return closeModal();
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
  if (!dlg) {
    if (ev.key === 'Escape') { hideToast(); if (ui.noteAt) { ui.noteAt = null; render(); } return; }
    const typing = ev.target.closest && ev.target.closest('textarea, input, select');
    if (!typing && !ev.metaKey && !ev.ctrlKey && !ev.altKey && (ev.key || '').toLowerCase() === 'v' && route().view === 'review') { ev.preventDefault(); toggleRead(); }
    return;
  }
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

// The side panel's width: dragged at its left edge, or with the arrow keys on that edge, and kept in this browser.
// The topic screen reads in its panel, so it is wide and the list beside it keeps `room`; the review screen's panel is a
// margin beside the diff. Each screen keeps its own width. No `base` means the stylesheet's own width, which follows the screen.
const SIDES = {
  sd: { prop: '--topic-side-w', key: 'tf-topic-side-width', min: 340, cap: Infinity, room: 576 },
  ra: { prop: '--side-w', key: 'tf-side-width', min: 300, cap: 760, room: 760, base: 340 },
};
const sideEl = () => document.querySelector('.sd,.ra');
const sideOf = (el) => (el && el.classList.contains('ra') ? SIDES.ra : SIDES.sd);
function setSide(side, w, keep) {
  const max = Math.max(side.min, Math.min(side.cap, window.innerWidth - side.room));
  const px = Math.round(Math.max(side.min, Math.min(max, w)));
  document.documentElement.style.setProperty(side.prop, `${px}px`);
  if (keep) store.set(side.key, String(px));
  document.querySelectorAll('.tabs').forEach(syncTabs);
  return px;
}
function resetSide(side) {
  if (side.base) return setSide(side, side.base, true);
  document.documentElement.style.removeProperty(side.prop);
  store.set(side.key, '');
  document.querySelectorAll('.tabs').forEach(syncTabs);
}
const sideNow = () => { const el = sideEl(); return el ? el.getBoundingClientRect().width : 0; };
const keptSides = () => Object.values(SIDES).filter((side) => Number(store.get(side.key)));
keptSides().forEach((side) => setSide(side, Number(store.get(side.key))));
let sideDrag = null;   // while dragging: {side, off} where off is how far the pointer is from the panel's edge
let sideDown = 0;      // when the edge was last pressed: a second press soon after resets the width
document.addEventListener('pointerdown', (ev) => {
  if (!ev.target.classList || !ev.target.classList.contains('rz') || ev.button) return;
  ev.preventDefault();
  const side = sideOf(ev.target.parentElement);
  if (ev.timeStamp - sideDown < 400) { sideDown = 0; return resetSide(side); }
  sideDown = ev.timeStamp;
  sideDrag = { side, off: window.innerWidth - ev.clientX - sideNow() };
  document.body.classList.add('rzing');
});
document.addEventListener('pointermove', (ev) => { if (sideDrag) setSide(sideDrag.side, window.innerWidth - ev.clientX - sideDrag.off); });
document.addEventListener('pointerup', (ev) => {
  if (!sideDrag) return;
  setSide(sideDrag.side, window.innerWidth - ev.clientX - sideDrag.off, true);
  sideDrag = null; document.body.classList.remove('rzing');
});
document.addEventListener('keydown', (ev) => {
  if (!ev.target.classList || !ev.target.classList.contains('rz')) return;
  const side = sideOf(ev.target.parentElement);
  const step = { ArrowLeft: 24, ArrowRight: -24 }[ev.key];
  if (step) { ev.preventDefault(); setSide(side, sideNow() + step, true); } else if (ev.key === 'Home') { ev.preventDefault(); resetSide(side); }
});
document.addEventListener('scroll', (ev) => { if (ev.target.classList && ev.target.classList.contains('tabs')) syncTabs(ev.target); }, true);
window.addEventListener('resize', () => { keptSides().forEach((side) => setSide(side, Number(store.get(side.key)))); document.querySelectorAll('.tabs').forEach(syncTabs); });
window.addEventListener('hashchange', () => {
  if ($('#modal-root').innerHTML) closeModal();
  ui.noteAt = null;
  window.scrollTo(0, 0);
  render();
  focusHeading();
});
matchMedia('(prefers-color-scheme: dark)').addEventListener('change', (e) => {
  if (store.get('factory.theme')) return; // the user chose explicitly
  document.documentElement.className = e.matches ? 'frappe' : 'latte';
  render();
});

setInterval(tick, 60000);
connect();
