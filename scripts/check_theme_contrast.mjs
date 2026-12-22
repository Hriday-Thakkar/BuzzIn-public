// Checks the colour tokens in frontend/shared/theme/tokens.css against WCAG 2.1 AA, in both
// themes (T9):  node scripts/check_theme_contrast.mjs
//
//  - text pairings need 4.5:1; the edge of an input/button and the focus ring need 3:1
//  - the light values written in the prefers-color-scheme block must equal the ones in
//    [data-theme='light'], and the dark :root equal [data-theme='dark'], so the OS-default path and
//    the toggle can never show different colours
//  - every token a Tailwind class can name exists in both themes
// Exits non-zero on any failure. Hand-run (CI has no step for it, and T2 forbids changing CI).
import { readFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const css = readFileSync(join(ROOT, 'frontend/shared/theme/tokens.css'), 'utf8');

function varsIn(block) {
  const out = {};
  for (const m of block.matchAll(/--c-([a-z0-9-]+):\s*(\d+)\s+(\d+)\s+(\d+)\s*;/g)) out[m[1]] = [Number(m[2]), Number(m[3]), Number(m[4])];
  return out;
}
function blockAfter(marker) {
  const i = css.indexOf(marker); if (i < 0) throw new Error(`missing ${marker}`);
  const open = css.indexOf('{', i); let depth = 0;
  for (let j = open; j < css.length; j++) { if (css[j] === '{') depth++; if (css[j] === '}' && --depth === 0) return css.slice(open + 1, j); }
  throw new Error('unbalanced');
}
const dark = varsIn(blockAfter(':root {'));
const darkExplicit = varsIn(blockAfter(":root[data-theme='dark']"));
const lightExplicit = varsIn(blockAfter(":root[data-theme='light']"));
const lightMedia = varsIn(blockAfter('@media (prefers-color-scheme: light)'));

const lum = ([r, g, b]) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }; return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b); };
const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };

let failures = 0;
const fail = (msg) => { failures++; console.log(`FAIL  ${msg}`); };

// 1. the two spellings of each theme agree
const same = (a, b) => Object.keys({ ...a, ...b }).every((k) => a[k] && b[k] && a[k].join() === b[k].join());
if (!same(dark, darkExplicit)) fail("dark :root differs from :root[data-theme='dark']");
if (!same(lightMedia, lightExplicit)) fail("the prefers-color-scheme: light block differs from :root[data-theme='light']");
if (Object.keys(dark).join() !== Object.keys(lightExplicit).join()) fail('dark and light define different tokens');

// 2. contrast
const TEXT = 4.5, UI = 3;
const surfaces = ['canvas', 'surface', 'raised'];
const pairs = [
  ...surfaces.flatMap((s) => ['fg', 'fg-secondary', 'fg-muted', 'accent-text', 'danger-text', 'success-text', 'warning-text'].map((f) => [f, s, TEXT])),
  ['on-accent', 'accent', TEXT], ['on-accent', 'accent-hover', TEXT],
  ['on-danger', 'danger', TEXT], ['on-danger', 'danger-hover', TEXT],
  ['on-success', 'success', TEXT], ['on-warning', 'warning', TEXT],
  ['accent-text', 'accent-soft', TEXT], ['danger-text', 'danger-soft', TEXT], ['success-text', 'success-soft', TEXT], ['warning-text', 'warning-soft', TEXT],
  ['fg', 'accent-soft', TEXT], ['fg', 'danger-soft', TEXT], ['fg', 'success-soft', TEXT], ['fg', 'warning-soft', TEXT],
  ...[1, 2, 3, 4, 5, 6, 7, 8].map((n) => ['on-accent', `choice-${n}`, TEXT]),
  // Player canvas markers sit on a photo: number and tag text on an unplaced marker or tag, and
  // the selected-target marker (accent number on a paper fill).
  ['paper', 'overlay', TEXT], ['accent', 'paper', TEXT],
  ...['canvas', 'surface'].map((s) => ['line-strong', s, UI]), // an input sits on a card or the page, not on a hover state
  ...surfaces.map((s) => ['focus', s, UI]),
  ['accent-border', 'canvas', UI], ['accent-border', 'surface', UI], ['danger-border', 'surface', UI], // a selected or invalid edge
  // a filled button is identified by its label (on-accent on accent, checked above), not by its edge
];
for (const [themeName, vars] of [['dark', dark], ['light', lightExplicit]]) {
  let worst = Infinity;
  for (const [fg, bg, need] of pairs) {
    if (!vars[fg] || !vars[bg]) { fail(`${themeName}: unknown token in pair ${fg}/${bg}`); continue; }
    const r = ratio(vars[fg], vars[bg]); worst = Math.min(worst, r);
    if (r < need) fail(`${themeName}: ${fg} on ${bg} is ${r.toFixed(2)}:1, needs ${need}:1`);
  }
  console.log(`${themeName}: ${pairs.length} pairings checked, lowest ratio ${worst.toFixed(2)}:1`);
}

// 3. the Tailwind preset names every token
const preset = readFileSync(join(ROOT, 'frontend/shared/theme/tailwind-preset.ts'), 'utf8');
const listed = [...preset.slice(preset.indexOf('tokenNames'), preset.indexOf('as const')).matchAll(/'([a-z0-9-]+)'/g)].map((m) => m[1]);
for (const k of Object.keys(dark)) if (!listed.includes(k)) fail(`token --c-${k} is not in tailwind-preset.ts`);
for (const k of listed) if (!dark[k]) fail(`tailwind-preset.ts names '${k}' but tokens.css has no --c-${k}`);

console.log(failures ? `\n${failures} failure(s)` : '\nall token checks passed');
process.exit(failures ? 1 : 0);
