#!/usr/bin/env node
/* the-factory screen probe: open pages in a headless browser and report what can be measured.

    node ui_probe.cjs --cwd <repo> --url http://127.0.0.1:5173 [--serve "<command>"]
        [--pages /,/settings] [--widths 390,1440] --out <dir> [--baseline <probe.json>] [--states <states.json>]
        [--no-shots]

Starts the app with --serve when given (and stops it afterwards), loads every page at every width, saves a
full-page screenshot per load and writes <out>/probe.json. With --baseline, a finding that is also in that
file is marked `known`: it was there before the change.

--states names a JSON file listing states no address reaches, each probed at every width like a page:

    [{"name": "added", "page": "/orders.html", "steps": [{"click": "text=Order again"}], "wait": "[role=status]"},
     {"name": "error", "page": "/orders.html", "fail": ["**orders.json"]},
     {"name": "none",  "page": "/orders.html", "respond": {"**orders.json": {"json": []}}}]

`fail` aborts the requests a glob matches and `respond` answers them (`status`, and `json` or `body`), both
before the page loads. `steps` then run in order: {"click": <selector>}, {"fill": <selector>, "value": <text>},
{"press": <key>}; selectors are Playwright's. `wait` is a selector that must be visible afterwards. A state
whose step or `wait` finds nothing, or whose glob matches no request, is recorded as not reached, with a
screenshot of where it stopped and no measurements. Its screenshot is <page>-<name>-<width>.png.

Checks, by the IDs agents/ui-reviewer.md uses:
  U1 errors    console errors, uncaught exceptions, failed requests
  U2 overflow  the page scrolls sideways
  U4 keyboard  a control Tab does not reach, or one that shows no focus
  U5 contrast  text below 4.5:1 (3:1 for large text) on a plain background
  U6 targets   a control smaller than 24x24 CSS px, at widths up to 480
  U7 clipping  text cut off by its box (candidates: a person or the reviewer looks at the screenshot)
  U8 names     an image, button, link or field with no accessible name

Playwright is taken from the repository (playwright, @playwright/test or playwright-core), then from NODE_PATH.
Exit 0: probed, whatever was found. 2: usage. 3: no Playwright or no browser. 4: the app did not come up, or
something else already answers at --url. Changes nothing in the repository. */
'use strict';
const fs = require('fs');
const path = require('path');
const http = require('http');
const https = require('https');
const { spawn } = require('child_process');

function args(argv) {
  const o = { widths: '390,1440', pages: '/', timeout: '60' };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--no-shots') o.noShots = true;
    else if (a.startsWith('--') && i + 1 < argv.length) o[a.slice(2)] = argv[++i];
    else return null;
  }
  return o.url && o.out ? o : null;
}

// The states file, checked: a mistake in it is a usage error, not a state that was not reached.
function readStates(file) {
  const list = JSON.parse(fs.readFileSync(file, 'utf8'));
  if (!Array.isArray(list)) throw new Error('the file must hold a list');
  const seen = new Set();
  for (const s of list) {
    if (!s || !/^[A-Za-z0-9][A-Za-z0-9-]*$/.test(s.name || '')) throw new Error(`a state needs a "name" of letters, digits and hyphens: ${JSON.stringify(s)}`);
    if (typeof s.page !== 'string' || !s.page) throw new Error(`state ${s.name} needs a "page"`);
    if (seen.has(`${s.page} ${s.name}`)) throw new Error(`state ${s.name} is listed twice for ${s.page}`);
    seen.add(`${s.page} ${s.name}`);
    for (const k of Object.keys(s)) if (!['name', 'page', 'steps', 'wait', 'fail', 'respond'].includes(k)) throw new Error(`state ${s.name}: unknown key "${k}"`);
    for (const st of s.steps || []) {
      const kind = ['click', 'fill', 'press'].filter((k) => typeof st[k] === 'string');
      if (kind.length !== 1 || (kind[0] === 'fill' && typeof st.value !== 'string')) throw new Error(`state ${s.name}: a step is {"click": sel}, {"fill": sel, "value": text} or {"press": key}, not ${JSON.stringify(st)}`);
    }
    if (!(s.steps || []).length && !(s.fail || []).length && !Object.keys(s.respond || {}).length) throw new Error(`state ${s.name} has no steps, fail or respond: an address alone belongs in --pages`);
  }
  return list;
}

// Brings an opened page into a state. Returns why it was not reached, or null.
async function enter(page, state, hit) {
  for (const glob of [...(state.fail || []), ...Object.keys(state.respond || {})]) if (!hit.has(glob)) return `no request matched ${glob}`;
  let n = 0;
  for (const st of state.steps || []) {
    n++;
    try {
      if (st.click) await page.click(st.click, { timeout: 5000 });
      else if (st.fill) await page.fill(st.fill, st.value, { timeout: 5000 });
      else await page.keyboard.press(st.press);
    } catch (e) { return `step ${n} ${JSON.stringify(st)}: ${String(e.message).split('\n')[0]}`; }
  }
  if (state.wait) {
    try { await page.waitForSelector(state.wait, { state: 'visible', timeout: 5000 }); } catch (e) { return `nothing visible matches ${state.wait}`; }
  }
  await page.waitForLoadState('networkidle', { timeout: 3000 }).catch(() => {});
  return null;
}

function loadPlaywright(cwd) {
  for (const name of ['playwright', '@playwright/test', 'playwright-core']) {
    for (const paths of [[cwd], undefined]) {
      try {
        const mod = require(require.resolve(name, paths ? { paths } : undefined));
        if (mod.chromium) return mod;
      } catch (e) { /* next */ }
    }
  }
  return null;
}

function answers(url) {
  return new Promise((resolve) => {
    const req = (url.startsWith('https') ? https : http).get(url, { timeout: 2000 }, (res) => { res.resume(); resolve(true); });
    req.on('error', () => resolve(false));
    req.on('timeout', () => { req.destroy(); resolve(false); });
  });
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// Runs in the page. Returns the findings one load can measure without input.
function measure(narrow) {
  const sel = (el) => {
    const parts = [];
    for (let n = el; n && n.nodeType === 1 && parts.length < 3; n = n.parentElement) {
      if (n.id) { parts.unshift(`${n.tagName.toLowerCase()}#${n.id}`); break; }
      const cls = [...n.classList].slice(0, 2).map((c) => `.${c}`).join('');
      parts.unshift(n.tagName.toLowerCase() + cls);
    }
    return parts.join(' > ');
  };
  const text = (el) => (el.innerText || el.textContent || '').trim().replace(/\s+/g, ' ').slice(0, 40);
  const shown = (el) => {
    const r = el.getBoundingClientRect();
    if (r.width < 1 || r.height < 1) return false;
    const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && Number(s.opacity) > 0;
  };
  const out = [];
  const add = (check, el, detail) => out.push({ check, key: `${sel(el)}|${text(el)}`, where: sel(el), text: text(el), detail });
  const de = document.documentElement;

  if (de.scrollWidth > de.clientWidth + 1) {
    const wide = [...document.body.querySelectorAll('*')].filter((el) => shown(el) && el.getBoundingClientRect().right > de.clientWidth + 1
      && ![...el.children].some((c) => c.getBoundingClientRect().right > de.clientWidth + 1)).slice(0, 5);
    out.push({ check: 'U2', key: 'page', where: 'page', text: '', detail: `page is ${de.scrollWidth}px wide in a ${de.clientWidth}px viewport; widest: ${wide.map(sel).join(', ') || 'unknown'}` });
  }

  const cv = document.createElement('canvas');
  cv.width = cv.height = 1;
  const cx = cv.getContext('2d', { willReadFrequently: true });
  const rgba = (c) => { cx.clearRect(0, 0, 1, 1); cx.fillStyle = '#000'; cx.fillStyle = c; cx.fillRect(0, 0, 1, 1); const d = cx.getImageData(0, 0, 1, 1).data; return [d[0], d[1], d[2], d[3] / 255]; };
  const lum = ([r, g, b]) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }; return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b); };
  const over = (top, under) => top.slice(0, 3).map((v, i) => v * top[3] + under[i] * (1 - top[3]));
  const ground = (el) => {  // the plain colour behind el, or null when a picture, a gradient or a see-through layer is in the way
    const layers = [];
    for (let n = el; n && n.nodeType === 1; n = n.parentElement) {
      const s = getComputedStyle(n);
      if (s.backgroundImage !== 'none' || Number(s.opacity) < 1) return null;
      const c = rgba(s.backgroundColor);
      if (c[3] > 0) layers.push(c);
      if (c[3] === 1) break;
    }
    let base = [255, 255, 255];
    for (const c of layers.reverse()) base = over(c, base);
    return base;
  };
  const seen = new Set();
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    const el = n.parentElement;
    if (!n.nodeValue.trim() || !el || seen.has(el) || !shown(el) || el.closest('[aria-hidden="true"],[disabled],[aria-disabled="true"]')) continue;
    seen.add(el);
    const s = getComputedStyle(el);
    const bg = ground(el);
    if (bg) {
      const fg = rgba(s.color);
      const a = lum(over(fg, bg)); const b = lum(bg);
      const ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
      const size = parseFloat(s.fontSize);
      const need = size >= 24 || (size >= 18.66 && Number(s.fontWeight) >= 700) ? 3 : 4.5;
      if (ratio + 0.005 < need) add('U5', el, `contrast ${ratio.toFixed(2)}:1, needs ${need}:1 (${s.color} on rgb(${bg.map(Math.round).join(', ')}))`);
    }
    const cutX = el.scrollWidth > el.clientWidth + 1 && /hidden|clip/.test(s.overflowX) && s.textOverflow !== 'ellipsis';
    const cutY = el.scrollHeight > el.clientHeight + 1 && /hidden|clip/.test(s.overflowY) && !s.webkitLineClamp.match(/\d/);
    if ((cutX || cutY) && el.clientWidth > 0) add('U7', el, `text is ${el.scrollWidth}x${el.scrollHeight}px in a ${el.clientWidth}x${el.clientHeight}px box that hides the rest`);
  }

  const controls = [...document.querySelectorAll('a[href],button,input:not([type=hidden]),select,textarea,summary,[role=button],[role=link],[role=tab],[role=checkbox],[role=switch],[tabindex]')]
    .filter((el) => shown(el) && !el.disabled && !el.closest('[inert]'));
  const named = (el) => {
    if ((el.getAttribute('aria-label') || '').trim() || el.getAttribute('title')) return true;
    const by = el.getAttribute('aria-labelledby');
    if (by && by.split(/\s+/).some((id) => document.getElementById(id))) return true;
    if (/^(INPUT|SELECT|TEXTAREA)$/.test(el.tagName)) {
      if (/^(submit|button|reset)$/.test(el.type)) return Boolean(el.value);
      return Boolean(el.closest('label') || (el.id && document.querySelector(`label[for="${CSS.escape(el.id)}"]`)));
    }
    return Boolean((el.textContent || '').trim() || el.querySelector('img[alt]:not([alt=""]),svg title,[aria-label]'));
  };
  for (const el of controls) {
    if (!named(el)) add('U8', el, `${el.tagName.toLowerCase()} has no accessible name`);
    if (narrow) {
      const r = el.getBoundingClientRect();
      const s = getComputedStyle(el);
      const inText = el.tagName === 'A' && s.display.startsWith('inline') && el.parentElement && el.parentElement.textContent.trim().length > el.textContent.trim().length;
      if (!inText && !/^(checkbox|radio)$/.test(el.type || '') && (r.width < 24 || r.height < 24)) add('U6', el, `target is ${Math.round(r.width)}x${Math.round(r.height)}px, needs 24x24`);
    }
  }
  for (const img of document.querySelectorAll('img:not([alt])')) if (shown(img) && !img.closest('[aria-hidden="true"]')) add('U8', img, 'img has no alt attribute');

  // For the keyboard walk: remember each control and how it looks without focus.
  const look = (el) => { const s = getComputedStyle(el); return [s.outlineStyle, s.outlineWidth, s.outlineColor, s.boxShadow, s.borderColor, s.backgroundColor, s.color, s.textDecorationLine].join('|'); };
  const pair = (el) => look(el) + '||' + (el.parentElement ? look(el.parentElement) : '');  // a wrapper may carry the focus ring
  window.__probe = { sel, text, pair, tabbable: controls.filter((el) => el.tabIndex >= 0), before: new Map(), reached: new Set(), flat: [] };
  for (const el of window.__probe.tabbable) window.__probe.before.set(el, pair(el));
  return out;
}

async function keyboard(page) {
  const count = await page.evaluate(() => window.__probe.tabbable.length);
  const limit = Math.min(count + 3, 80);
  for (let i = 0; i < limit; i++) {
    await page.keyboard.press('Tab');
    const again = await page.evaluate(() => {
      const p = window.__probe; const el = document.activeElement;
      if (!el || el === document.body) return false;
      if (p.reached.has(el)) return true;
      p.reached.add(el);
      const was = p.before.get(el);
      if (was !== undefined && was === p.pair(el)) p.flat.push(el);
      return false;
    });
    if (again) break;
  }
  return page.evaluate((capped) => {
    const p = window.__probe; const out = [];
    const add = (el, detail) => out.push({ check: 'U4', key: `${p.sel(el)}|${p.text(el)}`, where: p.sel(el), text: p.text(el), detail });
    for (const el of p.flat) add(el, 'looks the same with keyboard focus as without');
    if (!capped) for (const el of p.tabbable) if (!p.reached.has(el) && el.isConnected && el.getClientRects().length) add(el, 'Tab never reaches it');
    return out;
  }, count + 3 > 80);
}

async function main() {
  const o = args(process.argv.slice(2));
  if (!o) { console.error('usage: ui_probe.cjs --cwd <repo> --url <url> [--serve "<cmd>"] [--pages /,/x] [--widths 390,1440] --out <dir> [--baseline <probe.json>] [--states <states.json>] [--no-shots]'); return 2; }
  let states = [];
  if (o.states) {
    try { states = readStates(o.states); } catch (e) { console.error(`--states ${o.states}: ${e.message}`); return 2; }
  }
  const cwd = path.resolve(o.cwd || '.');
  const pw = loadPlaywright(cwd);
  if (!pw) { console.log(`NO-BROWSER: Playwright is not installed in ${cwd} or on NODE_PATH`); return 3; }
  fs.mkdirSync(o.out, { recursive: true });
  const base = o.url.replace(/\/$/, '');
  let known = new Set();
  if (o.baseline && fs.existsSync(o.baseline)) {
    for (const r of JSON.parse(fs.readFileSync(o.baseline, 'utf8')).results || []) for (const f of r.findings) known.add([f.check, r.page, r.state || '', r.width, f.key].join('\u0001'));
  }

  let server = null;
  const stop = () => { if (server && server.pid) { try { process.kill(-server.pid, 'SIGTERM'); } catch (e) { /* gone */ } } };
  if (o.serve) {
    if (await answers(base)) { console.log(`NO-SERVE: something already answers at ${base}; stop it so the probe sees this checkout, not that one`); return 4; }
    const log = fs.openSync(path.join(o.out, 'serve.log'), 'w');
    server = spawn(o.serve, { cwd, shell: true, detached: true, stdio: ['ignore', log, log] });
    const until = Date.now() + Number(o.timeout) * 1000;
    let up = false;
    while (Date.now() < until && server.exitCode === null && !(up = await answers(base))) await sleep(500);
    if (!up) { stop(); console.log(`NO-SERVE: \`${o.serve}\` did not answer at ${base} within ${o.timeout}s; see ${path.join(o.out, 'serve.log')}`); return 4; }
  }

  let browser;
  try {
    browser = await pw.chromium.launch().catch(() => pw.chromium.launch({ channel: 'chrome' }));
  } catch (e) { stop(); console.log(`NO-BROWSER: no Chromium or Chrome to launch (${String(e.message).split('\n')[0]})`); return 3; }

  const results = [];
  try {
    const loads = o.pages.split(',').map((s) => s.trim()).filter(Boolean).map((pg) => ({ pg, state: null }))
      .concat(states.map((state) => ({ pg: state.page, state })));
    for (const width of o.widths.split(',').map(Number).filter(Boolean)) {
      for (const { pg, state } of loads) {
        const context = await browser.newContext({ viewport: { width, height: width <= 480 ? 844 : 900 } });
        const page = await context.newPage();
        const findings = [];
        const err = (detail) => findings.push({ check: 'U1', key: detail.slice(0, 160), where: 'page', text: '', detail: detail.slice(0, 300) });
        page.on('console', (m) => { if (m.type() === 'error' && !/^Failed to load resource/.test(m.text())) err(`console error: ${m.text()}`); });  // a failed resource is reported once, by its response
        page.on('pageerror', (e) => err(`uncaught exception: ${e.message}`));
        const staged = new Set();  // requests the state fails or answers on purpose: not errors of the page
        const hit = new Set();
        page.on('requestfailed', (r) => { if (!staged.has(r.url()) && !/ERR_ABORTED/.test((r.failure() || {}).errorText || '')) err(`request failed: ${r.method()} ${r.url()}`); });
        page.on('response', (r) => { if (r.status() >= 400 && !staged.has(r.url()) && !/\/favicon\.ico$/.test(r.url())) err(`HTTP ${r.status()}: ${r.url()}`); });
        const slug = `${pg.replace(/[^A-Za-z0-9]+/g, '-').replace(/^-+|-+$/g, '') || 'home'}${state ? `-${state.name}` : ''}-${width}`;
        let shot = null;
        let why = null;
        try {
          if (state) {
            const stage = (glob, act) => page.route(glob, (route) => { staged.add(route.request().url()); hit.add(glob); return act(route); });
            for (const glob of state.fail || []) await stage(glob, (route) => route.abort('failed'));
            for (const [glob, a] of Object.entries(state.respond || {})) {
              await stage(glob, (route) => route.fulfill({ status: a.status || 200, contentType: a.json !== undefined ? 'application/json' : (a.type || 'text/plain'), body: a.json !== undefined ? JSON.stringify(a.json) : (a.body || '') }));
            }
          }
          await page.goto(base + (pg.startsWith('/') ? pg : `/${pg}`), { waitUntil: 'load', timeout: 30000 });
          await page.waitForLoadState('networkidle', { timeout: 5000 }).catch(() => {});
          if (state) why = await enter(page, state, hit);
          if (!why) findings.push(...await page.evaluate(measure, width <= 480));
          if (!o.noShots) { shot = `${slug}.png`; await page.screenshot({ path: path.join(o.out, shot), fullPage: true }); }
          if (!why) findings.push(...await keyboard(page));
        } catch (e) { err(`page did not load: ${String(e.message).split('\n')[0]}`); if (state) why = why || 'the page did not load'; }
        const uniq = new Map();
        for (const f of findings) { f.known = known.has([f.check, pg, state ? state.name : '', width, f.key].join('\u0001')); if (!uniq.has(f.check + f.key)) uniq.set(f.check + f.key, f); }
        const result = { page: pg, width, shot, findings: [...uniq.values()] };
        if (state) Object.assign(result, { state: state.name, reached: !why }, why ? { why } : {});
        results.push(result);
        await context.close();
      }
    }
  } finally { await browser.close(); stop(); }

  const names = { U1: 'errors', U2: 'overflow', U4: 'keyboard', U5: 'contrast', U6: 'targets', U7: 'clipping', U8: 'names' };
  const summary = {};
  for (const id of Object.keys(names)) summary[id] = { new: 0, known: 0 };
  for (const r of results) for (const f of r.findings) summary[f.check][f.known ? 'known' : 'new']++;
  fs.writeFileSync(path.join(o.out, 'probe.json'), JSON.stringify({ url: base, widths: o.widths, pages: o.pages, summary, results }, null, 1));
  console.log(`probed ${results.length} loads; ${path.join(o.out, 'probe.json')}`);
  for (const r of results) if (r.state) console.log(`STATE ${r.state} ${r.page} @${r.width}: ${r.reached ? `reached${r.shot ? `, ${r.shot}` : ''}` : `NOT REACHED: ${r.why}`}`);
  for (const [id, c] of Object.entries(summary)) console.log(`${id} ${names[id]}: ${c.new} new, ${c.known} known`);
  let shown = 0;
  for (const want of [false, true]) {  // new findings first
    for (const r of results) for (const f of r.findings) if (f.known === want && shown++ < 60) console.log(`  ${f.check} ${r.page}${r.state ? ` [${r.state}]` : ''} @${r.width} ${f.where}${f.text ? ` "${f.text}"` : ''}: ${f.detail}${f.known ? ' (known)' : ''}`);
  }
  if (shown > 60) console.log(`  ... ${shown - 60} more in probe.json`);
  return 0;
}

main().then((code) => process.exit(code), (e) => { console.error(e); process.exit(1); });
