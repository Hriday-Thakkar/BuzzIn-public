// Real-Chrome check of the theme behaviour in all three apps (T9):
//   node scripts/check_theme_toggle.mjs --base http://localhost:8080
// For each app's entry page it checks, with nothing saved: the first visit follows the OS
// preference (both light and dark) before paint; the visible toggle flips the theme, repaints the
// page background from the tokens, and saves the choice; a reload keeps the saved choice even when
// the OS preference says the opposite; the toggle has an accessible name and a >= 44px target.
// Needs the Docker stack and the three built apps behind nginx. Hand-run (CI has no browser).
import { spawn } from 'node:child_process';
import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const arg = (n, d) => { const i = process.argv.indexOf(`--${n}`); return i > 0 ? process.argv[i + 1] : d; };
const BASE = arg('base', 'http://localhost:8080');
const CHROME = arg('chrome', '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome');
const PORT = Number(arg('port', '9555'));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const chrome = spawn(CHROME, ['--headless=new', `--remote-debugging-port=${PORT}`, `--user-data-dir=${mkdtempSync(join(tmpdir(), 'thm-'))}`, '--no-first-run', 'about:blank'], { stdio: 'ignore' });
let version; for (let i = 0; i < 60; i++) { try { version = await (await fetch(`http://localhost:${PORT}/json/version`)).json(); break; } catch { await sleep(200); } }
const browser = { ws: new WebSocket(version.webSocketDebuggerUrl), id: 0, pending: new Map() };
await new Promise((r) => (browser.ws.onopen = r));
browser.ws.onmessage = (m) => { const d = JSON.parse(m.data); browser.pending.get(d.id)?.(d); };
const bsend = (method, params = {}) => new Promise((res) => { const i = ++browser.id; browser.pending.set(i, res); browser.ws.send(JSON.stringify({ id: i, method, params })); });

async function openPage() {
  const ctx = (await bsend('Target.createBrowserContext')).result.browserContextId; // fresh storage per case
  const t = (await bsend('Target.createTarget', { url: 'about:blank', browserContextId: ctx })).result.targetId;
  await sleep(300);
  const info = (await (await fetch(`http://localhost:${PORT}/json`)).json()).find((x) => x.id === t);
  const ws = new WebSocket(info.webSocketDebuggerUrl); await new Promise((r) => (ws.onopen = r));
  const p = { ws, id: 0, pending: new Map() };
  ws.onmessage = (m) => { const d = JSON.parse(m.data); p.pending.get(d.id)?.(d); };
  p.send = (method, params = {}) => new Promise((res) => { const i = ++p.id; p.pending.set(i, res); ws.send(JSON.stringify({ id: i, method, params })); });
  p.ev = async (e) => (await p.send('Runtime.evaluate', { expression: e, returnByValue: true, awaitPromise: true })).result?.result?.value;
  await p.send('Page.enable'); await p.send('Runtime.enable');
  await p.send('Emulation.setDeviceMetricsOverride', { width: 1200, height: 800, deviceScaleFactor: 1, mobile: false });
  return p;
}

let failed = 0;
const check = (name, ok, detail = '') => { if (!ok) failed++; console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail ? '  -> ' + detail : ''}`); };
const state = (p) => p.ev(`JSON.stringify({ theme: document.documentElement.getAttribute('data-theme'), saved: localStorage.getItem('buzzer-theme'), bg: getComputedStyle(document.body).backgroundColor, scheme: getComputedStyle(document.documentElement).colorScheme })`).then(JSON.parse);
const DARK_BG = 'rgb(15, 23, 42)', LIGHT_BG = 'rgb(248, 250, 252)';

for (const [app, path] of [['admin', '/admin/login'], ['host', '/host/login'], ['player', '/player/join']]) {
  for (const os of ['dark', 'light']) {
    const p = await openPage();
    await p.send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: os }] });
    await p.send('Page.navigate', { url: BASE + path }); await sleep(1500);
    let s = await state(p);
    check(`${app}: first visit follows the OS (${os})`, s.theme === os && s.saved === null && s.bg === (os === 'dark' ? DARK_BG : LIGHT_BG) && s.scheme === os, JSON.stringify(s));
    const btn = JSON.parse(await p.ev(`(() => { const b = document.querySelector('button[aria-label^="Switch to"]'); if (!b) return 'null'; const r = b.getBoundingClientRect(); return JSON.stringify({ label: b.getAttribute('aria-label'), w: r.width, h: r.height, visible: r.width > 0 && r.top >= 0 && r.right <= innerWidth }); })()`));
    check(`${app}: a visible toggle with an accessible name, >= 44px (${os})`, btn && btn.visible && btn.w >= 44 && btn.h >= 44 && btn.label === `Switch to ${os === 'dark' ? 'light' : 'dark'} theme`, JSON.stringify(btn));
    await p.ev(`document.querySelector('button[aria-label^="Switch to"]').click()`); await sleep(300);
    s = await state(p); const flipped = os === 'dark' ? 'light' : 'dark';
    check(`${app}: clicking flips to ${flipped}, repaints and saves the choice`, s.theme === flipped && s.saved === flipped && s.bg === (flipped === 'dark' ? DARK_BG : LIGHT_BG), JSON.stringify(s));
    // reload with the OS still saying `os`: the saved choice must win
    await p.send('Page.reload'); await sleep(1500);
    s = await state(p);
    check(`${app}: after a reload the saved ${flipped} choice beats the OS (${os})`, s.theme === flipped && s.saved === flipped, JSON.stringify(s));
    p.ws.close();
  }
}
chrome.kill();
console.log(failed ? `\n${failed} check(s) failed` : '\nall theme behaviour checks passed');
process.exit(failed ? 1 : 0);
