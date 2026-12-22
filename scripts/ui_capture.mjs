// Captures the key screens of the three apps with real headless Chrome, for docs/ui/ (T9).
//
//   node scripts/ui_capture.mjs --base http://localhost:8080 --out docs/ui/after --theme light
//
//   --base    where nginx serves /host/, /player/ and /admin/ (default http://localhost:8080)
//   --out     directory for the PNGs (created)
//   --theme   light | dark | none. `none` sets no preference and no emulation (the "before" shots).
//             light/dark emulate prefers-color-scheme AND store the explicit choice, so both the
//             OS-default path and the toggle's saved value are exercised.
//   --chrome  Chrome binary (default: the macOS path)
//
// What it does: signs in as the admin from .env (ADMIN_USERNAME / ADMIN_PASSWORD), creates one
// throwaway game in the first course with a prompt image, a multiple-choice, a numeric-estimate and
// an image-labeling question, plays it live (one real phone-sized player, a few bot players), takes
// a screenshot at each step, then deletes the game and its images. It needs the Docker stack and the
// three built apps behind nginx; it is not part of CI (there is no browser there).
//
// Host and player run in separate browser contexts because all three apps share one origin and
// therefore one localStorage 'token'.
import { spawn } from 'node:child_process';
import { createRequire } from 'node:module';
import { deflateSync } from 'node:zlib';
import { mkdirSync, mkdtempSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, '..');
const arg = (name, dflt) => { const i = process.argv.indexOf(`--${name}`); return i > 0 ? process.argv[i + 1] : dflt; };
const BASE = arg('base', 'http://localhost:8080');
const OUT = resolve(arg('out', join(ROOT, 'docs/ui/capture')));
const THEME = arg('theme', 'none');
const CHROME = arg('chrome', '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome');
const PORT = Number(arg('port', '9444'));
const THEME_KEY = 'buzzer-theme';
mkdirSync(OUT, { recursive: true });

const requireFromHost = createRequire(join(ROOT, 'frontend/host/package.json'));
const { io } = requireFromHost('socket.io-client');


// Measures the contrast of the text actually rendered on the page (WCAG 2.1 AA: 4.5:1, or 3:1 for
// large text), by compositing each text node's colour over the backgrounds behind it. It cannot
// see through an <img>, a canvas or a gradient, so text on those is skipped and counted.
const AUDIT_JS = `(() => {
  const parse = (c) => { const m = c.match(/rgba?\\(([^)]+)\\)/); if (!m) return [0, 0, 0, 0]; const p = m[1].split(/[ ,/]+/).filter(Boolean).map(Number); return [p[0], p[1], p[2], p.length > 3 ? p[3] : 1]; };
  const over = (top, bot) => { const a = top[3] + bot[3] * (1 - top[3]); if (a === 0) return [0, 0, 0, 0]; return [0, 1, 2].map((i) => (top[i] * top[3] + bot[i] * bot[3] * (1 - top[3])) / a).concat(a); };
  const lum = (c) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }; return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]); };
  const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };
  const backdrop = (el) => { let bg = [0, 0, 0, 0]; const chain = []; for (let e = el; e; e = e.parentElement) chain.push(e); for (const e of chain) { const cs = getComputedStyle(e); if (cs.backgroundImage !== 'none') return null; bg = over(bg, parse(cs.backgroundColor)); if (bg[3] >= 0.999) return bg; } return over(bg, parse(getComputedStyle(document.body).backgroundColor)); };
  const out = { checked: 0, skipped: 0, fails: [] };
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    const text = n.textContent.trim(); if (!text) continue;
    const el = n.parentElement; if (!el || el.closest('script,style,noscript')) continue;
    const cs = getComputedStyle(el); const r = el.getBoundingClientRect();
    if (cs.visibility === 'hidden' || cs.display === 'none' || r.width === 0 || r.height === 0 || Number(cs.opacity) === 0) continue;
    if (el.closest(':disabled, [aria-disabled="true"]')) continue; // inactive controls are exempt
    const bg = backdrop(el); if (!bg) { out.skipped++; continue; }
    const fg = over(parse(cs.color), bg);
    const size = parseFloat(cs.fontSize), bold = Number(cs.fontWeight) >= 700;
    const need = size >= 24 || (size >= 18.66 && bold) ? 3 : 4.5;
    const got = ratio(fg, bg); out.checked++;
    if (got < need) out.fails.push({ text: text.slice(0, 40), got: Math.round(got * 100) / 100, need, fg: cs.color, bg: 'rgb(' + bg.slice(0, 3).map(Math.round).join(',') + ')', cls: String(el.className).slice(0, 70) });
  }
  return JSON.stringify(out);
})()`;
const auditLog = [];
const focusLog = [];

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const log = (...a) => console.log(...a);

// ---------------------------------------------------------------------------------------------
// A diagram to put in the questions: four coloured panels on a pale background (no external files).
function pngDiagram(w = 720, h = 405) {
  const raw = Buffer.alloc((w * 4 + 1) * h);
  const panels = [[40, 60, 150, 220, [59, 130, 246]], [210, 60, 150, 220, [245, 158, 11]], [380, 60, 150, 220, [34, 197, 94]], [550, 60, 130, 220, [168, 85, 247]]];
  for (let y = 0; y < h; y++) {
    raw[y * (w * 4 + 1)] = 0;
    for (let x = 0; x < w; x++) {
      let c = [238 - Math.floor((y / h) * 20), 242 - Math.floor((y / h) * 14), 247];
      for (const [px, py, pw, ph, col] of panels) if (x >= px && x < px + pw && y >= py && y < py + ph) c = (x - px < 4 || px + pw - x <= 4 || y - py < 4 || py + ph - y <= 4) ? [30, 41, 59] : col;
      const o = y * (w * 4 + 1) + 1 + x * 4; raw[o] = c[0]; raw[o + 1] = c[1]; raw[o + 2] = c[2]; raw[o + 3] = 255;
    }
  }
  const crcT = new Uint32Array(256).map((_, n) => { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; return c >>> 0; });
  const crc = (b) => { let c = 0xffffffff; for (const x of b) c = crcT[(c ^ x) & 255] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; };
  const chunk = (t, d) => { const len = Buffer.alloc(4); len.writeUInt32BE(d.length); const td = Buffer.concat([Buffer.from(t), d]); const cr = Buffer.alloc(4); cr.writeUInt32BE(crc(td)); return Buffer.concat([len, td, cr]); };
  const ihdr = Buffer.alloc(13); ihdr.writeUInt32BE(w, 0); ihdr.writeUInt32BE(h, 4); ihdr[8] = 8; ihdr[9] = 6;
  return Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk('IHDR', ihdr), chunk('IDAT', deflateSync(raw)), chunk('IEND', Buffer.alloc(0))]);
}

// ---------------------------------------------------------------------------------------------
// API helpers
const env = Object.fromEntries(readFileSync(join(ROOT, '.env'), 'utf8').split('\n').filter((l) => l.includes('=') && !l.trim().startsWith('#')).map((l) => { const i = l.indexOf('='); return [l.slice(0, i).trim(), l.slice(i + 1).trim()]; }));
const login = await (await fetch(`${BASE}/api/auth/login`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ username: env.ADMIN_USERNAME || 'admin', password: env.ADMIN_PASSWORD || 'changeme123' }) })).json();
const TOKEN = login.access_token;
const call = async (method, path, body) => {
  const r = await fetch(`${BASE}/api${path}`, { method, headers: { authorization: `Bearer ${TOKEN}`, 'content-type': 'application/json' }, body: body ? JSON.stringify(body) : undefined });
  const t = await r.text(); return { status: r.status, body: t ? JSON.parse(t) : null };
};
const courses = (await call('GET', '/admin/courses')).body;
const COURSE = courses.find((c) => /smoke/i.test(c.name)) ?? courses[0];

const uploadImage = async (buf, name) => {
  const f = new FormData(); f.append('file', new Blob([buf], { type: 'image/png' }), name);
  const r = await fetch(`${BASE}/api/game/courses/${COURSE.id}/images`, { method: 'POST', headers: { authorization: `Bearer ${TOKEN}` }, body: f });
  return r.json();
};

// ---------------------------------------------------------------------------------------------
// Minimal CDP client over a page websocket
class Page {
  constructor(ws) { this.ws = ws; this.id = 0; this.pending = new Map(); ws.onmessage = (m) => { const d = JSON.parse(m.data); if (d.id && this.pending.has(d.id)) { this.pending.get(d.id)(d); this.pending.delete(d.id); } }; }
  send(method, params = {}) { return new Promise((res) => { const i = ++this.id; this.pending.set(i, res); this.ws.send(JSON.stringify({ id: i, method, params })); }); }
  async ev(expr) { const d = await this.send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true }); return d.result?.result?.value; }
  async go(url) { await this.send('Page.navigate', { url }); await sleep(1100); }
  async waitFor(expr, what, ms = 12000) { const t = Date.now(); while (Date.now() - t < ms) { if (await this.ev(expr)) return true; await sleep(150); } log(`   (timeout waiting for ${what})`); return false; }
  // Tabs through the page with real key presses and reports every focused control that shows no
  // focus indicator (no outline and no ring/box-shadow). Programmatic .focus() would not count: only
  // keyboard focus triggers :focus-visible.
  async focusAudit(name, maxTabs = 30) {
    await this.ev('document.activeElement && document.activeElement.blur()');
    const seen = new Set(); const bad = [];
    for (let i = 0; i < maxTabs; i++) {
      await this.send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9 });
      await this.send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9 });
      const r = JSON.parse(await this.ev(`(() => { const e = document.activeElement; if (!e || e === document.body) return 'null'; const cs = getComputedStyle(e); const outline = cs.outlineStyle !== 'none' && cs.outlineStyle !== 'auto' && parseFloat(cs.outlineWidth) > 0 && cs.outlineColor !== 'rgba(0, 0, 0, 0)'; const shadow = cs.boxShadow !== 'none'; const label = (e.getAttribute('aria-label') || e.textContent || e.placeholder || e.tagName).trim().slice(0, 30); return JSON.stringify({ key: e.tagName + ':' + label, shown: outline || shadow }); })()`));
      if (!r) continue;
      if (seen.has(r.key)) break; // wrapped around
      seen.add(r.key); if (!r.shown) bad.push(r.key);
    }
    focusLog.push({ name, tested: seen.size, bad });
  }
  clickText(text, sel = 'button') { return this.ev(`(() => { const e = [...document.querySelectorAll(${JSON.stringify(sel)})].find(x => x.textContent.trim().includes(${JSON.stringify(text)}) && !x.disabled); if (!e) return false; e.click(); return true; })()`); }
  async shot(name, { full = false } = {}) {
    await sleep(500);
    const params = { format: 'png' };
    if (full) {
      const m = await this.send('Page.getLayoutMetrics');
      const { width, height } = m.result.cssContentSize;
      params.clip = { x: 0, y: 0, width, height: Math.min(height, 2400), scale: 1 }; params.captureBeyondViewport = true;
    }
    const r = await this.send('Page.captureScreenshot', params);
    writeFileSync(join(OUT, `${name}-${THEME === 'none' ? 'before' : THEME}.png`), Buffer.from(r.result.data, 'base64'));
    log('   shot', name);
    try { const res = JSON.parse(await this.ev(AUDIT_JS)); auditLog.push({ name, ...res }); } catch { /* the page may be mid-navigation */ }
  }
}

const chrome = spawn(CHROME, ['--headless=new', `--remote-debugging-port=${PORT}`, `--user-data-dir=${mkdtempSync(join(tmpdir(), 'uicap-'))}`, '--no-first-run', '--hide-scrollbars', 'about:blank'], { stdio: 'ignore' });
let version; for (let i = 0; i < 60; i++) { try { version = await (await fetch(`http://localhost:${PORT}/json/version`)).json(); break; } catch { await sleep(200); } }
const browser = new Page(new WebSocket(version.webSocketDebuggerUrl)); await new Promise((r) => (browser.ws.onopen = r));

async function newPage({ width, height, mobile = false, token }) {
  const ctx = (await browser.send('Target.createBrowserContext')).result.browserContextId;
  const t = (await browser.send('Target.createTarget', { url: 'about:blank', browserContextId: ctx })).result.targetId;
  await sleep(300);
  const info = (await (await fetch(`http://localhost:${PORT}/json`)).json()).find((x) => x.id === t);
  const ws = new WebSocket(info.webSocketDebuggerUrl); await new Promise((r) => (ws.onopen = r));
  const p = new Page(ws);
  await p.send('Page.enable'); await p.send('Runtime.enable');
  await p.send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: mobile ? 2 : 1, mobile });
  if (THEME !== 'none') await p.send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: THEME }] });
  // Seed storage before any app code runs: the sign-in token, and for light/dark the saved choice.
  const seed = `${token ? `localStorage.setItem('token', ${JSON.stringify(token)});` : ''}${THEME !== 'none' ? `localStorage.setItem(${JSON.stringify(THEME_KEY)}, ${JSON.stringify(THEME)});` : ''}`;
  if (seed) await p.send('Page.addScriptToEvaluateOnNewDocument', { source: seed });
  return p;
}

// ---------------------------------------------------------------------------------------------
// Fixture: one game, played live
const created = { game: null, images: [] };
const results = [];
try {
  log(`course: ${COURSE.id} ${COURSE.name}; theme: ${THEME}; out: ${OUT}`);
  const diagram = pngDiagram();
  const img = await uploadImage(diagram, 'ui-capture-diagram.png'); created.images.push(img.id);
  const img2 = await uploadImage(pngDiagram(480, 300), 'ui-capture-option.png'); created.images.push(img2.id);
  const game = (await call('POST', '/game/games', { title: 'Campus Quiz Night', description: 'UI capture fixture', max_players: 20, course_id: COURSE.id })).body;
  created.game = game.id;
  const addQ = async (b) => { const r = await call('POST', `/game/games/${game.id}/questions`, b); if (r.status !== 201) log('question failed', JSON.stringify(r.body).slice(0, 300)); return r.body; };
  await addQ({ type: 'multiple_choice', grading_type: 'ACCURACY', prompt: 'Which of these is the capital of Wisconsin?', time_limit_seconds: 120, points_value: 1000, config: { options: ['Milwaukee', 'Madison', 'Green Bay', 'Eau Claire'], option_image_ids: [null, img2.id, null, null], prompt_image_id: img.id, prompt_image_alt: 'Four coloured panels joined by arrows' }, answer_data: { answer_points: [0, 1000, 0, 0] } });
  await addQ({ type: 'numeric_estimate', grading_type: 'ACCURACY', prompt: 'How many kilometres is it from Madison to Chicago, by road?', time_limit_seconds: 120, points_value: 1000, config: { min: 0, max: 400, unit: 'km' }, answer_data: { target: 235, full_tolerance: 15, partial_tolerance: 60, partial_fraction: 0.5 } });
  await addQ({ type: 'image_labeling', grading_type: 'ACCURACY', prompt: 'Label each coloured panel.', time_limit_seconds: 120, points_value: 1000, config: { canvas_image_id: img.id, canvas_image_alt: 'Four coloured panels', spots: [{ id: 'spotblue', x: 0.15, y: 0.4 }, { id: 'spotamber', x: 0.4, y: 0.4 }, { id: 'spotgreen', x: 0.64, y: 0.4 }, { id: 'spotpurple', x: 0.86, y: 0.4 }], labels: [{ id: 'lblblue', text: 'Blue' }, { id: 'lblamber', text: 'Amber' }, { id: 'lblgreen', text: 'Green' }, { id: 'lblpurple', text: 'Purple' }, { id: 'lblred', text: 'Red' }] }, answer_data: { correct: { spotblue: 'lblblue', spotamber: 'lblamber', spotgreen: 'lblgreen', spotpurple: 'lblpurple' } } });

  // ---- admin and host, static screens (desktop)
  const host = await newPage({ width: 1440, height: 900, token: TOKEN });
  await host.go(`${BASE}/admin/login`); // logged in already via seeded token, so use a fresh context for the login screen
  const anon = await newPage({ width: 1440, height: 900 });
  await anon.go(`${BASE}/admin/login`); await anon.shot('admin-login');
  await anon.go(`${BASE}/host/login`); await anon.shot('host-login');
  await anon.go(`${BASE}/player/join`); await anon.shot('player-join', {}); await anon.focusAudit('player-join');
  await host.go(`${BASE}/admin/users`); await host.waitFor(`document.body.innerText.includes('Users')`, 'users'); await host.shot('admin-users', { full: true }); await host.focusAudit('admin-users');
  await host.go(`${BASE}/admin/courses`); await host.waitFor(`document.body.innerText.includes('Courses')`, 'courses'); await host.shot('admin-courses');
  await host.go(`${BASE}/admin/sessions`); await sleep(800); await host.shot('admin-sessions');
  await host.go(`${BASE}/host/home`); await sleep(900); await host.shot('host-home'); await host.focusAudit('host-home');
  await host.go(`${BASE}/host/courses/${COURSE.id}/games`); await host.waitFor(`document.body.innerText.includes('Campus Quiz Night')`, 'games'); await host.shot('host-games');
  await host.go(`${BASE}/host/courses/${COURSE.id}/images`); await host.waitFor(`document.querySelectorAll('img').length>0`, 'images'); await sleep(800); await host.shot('host-images');
  await host.go(`${BASE}/host/courses/${COURSE.id}/games/${game.id}/questions`); await host.waitFor(`document.body.innerText.includes('Which of these')`, 'editor'); await host.shot('host-editor-list', { full: true });
  const openEdit = async (i) => { await host.go(`${BASE}/host/courses/${COURSE.id}/games/${game.id}/questions`); await host.waitFor(`document.body.innerText.includes('Which of these')`, 'editor'); await host.ev(`[...document.querySelectorAll('button')].filter(b => b.textContent.trim() === 'Edit')[${i}].click()`); await sleep(900); };
  await openEdit(0); await host.shot('host-editor-multiple-choice', { full: true }); await host.focusAudit('host-editor-multiple-choice', 60);
  await openEdit(1); await host.shot('host-editor-numeric', { full: true });
  await openEdit(2); await host.shot('host-editor-labeling', { full: true });

  // ---- live game: host (desktop), one real player (phone), bots
  const room = (await call('POST', '/game/rooms', { course_id: COURSE.id, game_id: game.id })).body.room_code;
  log('room', room);
  await host.go(`${BASE}/host/game/${room}/lobby`); await sleep(1200);
  const guest = async (name) => (await (await fetch(`${BASE}/api/auth/guest`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ display_name: name, email: `${name.toLowerCase()}.${Date.now()}@example.com`, room_code: room }) })).json()).access_token;
  const phone = await newPage({ width: 390, height: 844, mobile: true, token: await guest('Avery') });
  await phone.go(`${BASE}/player/game/${room}/lobby`); await sleep(1500);
  const bots = [];
  for (const name of ['Blake', 'Casey', 'Devon', 'Ellis']) {
    const tok = await guest(name);
    const s = io(BASE, { path: '/socket.io', auth: { token: tok }, transports: ['websocket'] });
    s.on('connect', () => s.emit('join_room', { room_code: room, role: 'PLAYER' }));
    s.on('new_question', (q) => {
      const delay = 800 + Math.random() * 2500;
      setTimeout(() => {
        let answer = null;
        if (q.type === 'multiple_choice') answer = { selectedIndex: Math.random() < 0.6 ? 1 : Math.floor(Math.random() * 4) };
        if (q.type === 'numeric_estimate') answer = { value: 235 + Math.round((Math.random() - 0.5) * 220) };
        if (answer) s.emit('submit_answer', { question_id: q.questionId, answer_data: answer, answer_time_ms: Math.round(delay) });
      }, delay);
    });
    bots.push(s);
  }
  await sleep(2500);
  await host.shot('host-lobby'); await phone.shot('player-lobby');

  // Clicks a host button and waits for the page to actually reach `path` (retrying the click: a
  // press that lands while the server is mid-transition is ignored).
  const advance = async (text, path) => {
    for (let attempt = 0; attempt < 4; attempt++) {
      await host.waitFor(`[...document.querySelectorAll('button')].some(b => b.textContent.includes(${JSON.stringify(text)}) && !b.disabled)`, `"${text}" button`, 10000);
      if (!(await host.clickText(text))) log(`   (no "${text}" button)`);
      if (await host.waitFor(`location.pathname.endsWith(${JSON.stringify(path)})`, `${path} after "${text}"`, 6000)) break;
    }
    await sleep(1200);
  };
  await advance('Start Game', '/question');
  // Q1 multiple choice
  await sleep(1200);
  await host.shot('host-question-multiple-choice'); await phone.shot('player-question-multiple-choice'); await phone.focusAudit('player-question-multiple-choice');
  await phone.ev(`(() => { const b = [...document.querySelectorAll('button')].filter(x => /madison/i.test(x.textContent)); if (b[0]) b[0].click(); })()`); await sleep(1500);
  await phone.shot('player-answered');
  await sleep(2500);
  await advance('Show Results', '/results'); await sleep(800);
  await host.shot('host-results-multiple-choice'); await phone.shot('player-results-multiple-choice');
  await advance('Next Question', '/question');
  // Q2 numeric
  await sleep(1200);
  await host.shot('host-question-numeric'); await phone.shot('player-question-numeric');
  await phone.ev(`(() => { const i = document.querySelector('input'); if (!i) return; Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(i, '240'); i.dispatchEvent(new Event('input', { bubbles: true })); })()`); await sleep(300);
  await phone.shot('player-question-numeric-filled');
  await phone.ev(`(() => { const b = [...document.querySelectorAll('button[type=submit]')][0]; if (b) b.click(); })()`); await sleep(2800);
  await advance('Show Results', '/results'); await sleep(800);
  await host.shot('host-results-numeric'); await phone.shot('player-results-numeric');
  await advance('Next Question', '/question');
  // Q3 labeling
  await sleep(1500);
  await host.shot('host-question-labeling'); await phone.shot('player-question-labeling'); await phone.focusAudit('player-question-labeling');
  await advance('Show Results', '/results'); await sleep(800);
  await host.shot('host-results-labeling'); await phone.shot('player-results-labeling');
  await advance('Show Final Results', '/gameover'); await sleep(1500);
  await host.shot('host-gameover', { full: true }); await phone.shot('player-gameover', { full: true }); await phone.focusAudit('player-gameover');
  bots.forEach((s) => s.close());
} catch (e) {
  console.error('capture failed:', e);
  process.exitCode = 1;
} finally {
  if (created.game) await call('DELETE', `/game/games/${created.game}`);
  await sleep(1000); // the HTTP session commits after the response; free the images afterwards
  for (const id of created.images) await call('DELETE', `/game/courses/${COURSE.id}/images/${id}`);
  chrome.kill();
  const lines = auditLog.map((a) => `${a.name}: ${a.checked} text nodes checked, ${a.skipped} skipped (image/gradient behind), ${a.fails.length} below AA` + a.fails.map((f) => `\n    ${f.got}:1 (needs ${f.need}) "${f.text}"  fg ${f.fg} on ${f.bg}  [${f.cls}]`).join(''));
  const total = auditLog.reduce((n, a) => n + a.fails.length, 0);
  const checkedTotal = auditLog.reduce((n, a) => n + a.checked, 0);
  for (const f of focusLog) lines.push(`focus ${f.name}: ${f.tested} controls tabbed, ${f.bad.length} with no visible focus indicator${f.bad.length ? ': ' + f.bad.join(', ') : ''}`);
  lines.push(`TOTAL: ${checkedTotal} rendered text nodes across ${auditLog.length} screens, ${total} below WCAG AA`);
  writeFileSync(join(OUT, `contrast-audit-${THEME === 'none' ? 'before' : THEME}.txt`), lines.join('\n') + '\n');
  lines.filter((l) => l.startsWith('focus ')).forEach((l) => log(l));
  log(lines[lines.length - 1]);
  log('done');
  process.exit(process.exitCode ?? 0);
}
