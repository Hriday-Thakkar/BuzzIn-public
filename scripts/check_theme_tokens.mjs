// Finds colours that bypass the token layer (T9):
//   node scripts/check_theme_tokens.mjs [host|player|admin ...]     (default: all three)
// Reports, per app, every raw Tailwind palette class (`bg-slate-800`, `text-red-400`,
// `hover:bg-indigo-500/20`, `bg-white`, `text-black`), arbitrary colour (`bg-[#fff]`), and hex /
// rgb() / hsl() literal under src/, in .ts/.tsx/.css files. Exits non-zero if any are found.
// Allowed: the token classes (`bg-surface`, `text-fg-muted`, ...), `transparent`, `current`, and
// `var(--c-*)`. tokens.css itself is the only file that may hold colour values.
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { dirname, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const apps = process.argv.slice(2).length ? process.argv.slice(2) : ['host', 'player', 'admin'];
const PALETTE = '(?:slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose)';
const PREFIX = '(?:bg|text|border|border-[xytblr]|ring|ring-offset|from|to|via|divide|placeholder|fill|stroke|outline|shadow|accent|caret|decoration)';
const patterns = [
  ['raw palette class', new RegExp(`(?<![\\w-])(?:[a-z-]+:)*${PREFIX}-${PALETTE}-\\d{2,3}(?:/\\d+)?(?![\\w-])`, 'g')],
  ['white/black class', new RegExp(`(?<![\\w-])(?:[a-z-]+:)*${PREFIX}-(?:white|black)(?:/\\d+)?(?![\\w-])`, 'g')],
  ['arbitrary colour', new RegExp(`(?<![\\w-])(?:[a-z-]+:)*${PREFIX}-\\[(?:#|rgb|hsl)[^\\]]*\\]`, 'g')],
  ['hex colour', /#[0-9a-fA-F]{3,8}\b(?![\w-])/g],
  ['rgb/hsl literal', /\b(?:rgba?|hsla?)\(\s*\d/g],
];

function* files(dir) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) yield* files(p);
    else if (/\.(tsx?|css)$/.test(name)) yield p;
  }
}

let total = 0;
for (const app of apps) {
  const hits = [];
  for (const file of files(join(ROOT, 'frontend', app, 'src'))) {
    readFileSync(file, 'utf8').split('\n').forEach((line, i) => {
      if (/^\s*(\/\/|\*|\/\*)/.test(line)) return; // comments may name colours
      for (const [kind, re] of patterns) for (const m of line.matchAll(re)) hits.push({ file: relative(ROOT, file), line: i + 1, kind, text: m[0] });
    });
  }
  total += hits.length;
  const byFile = new Map();
  for (const h of hits) byFile.set(h.file, (byFile.get(h.file) ?? 0) + 1);
  console.log(`${app}: ${hits.length} bypass(es) in ${byFile.size} file(s)`);
  if (process.env.VERBOSE) for (const h of hits) console.log(`  ${h.file}:${h.line}  ${h.kind}  ${h.text}`);
  else for (const [f, n] of [...byFile].sort((a, b) => b[1] - a[1]).slice(0, 8)) console.log(`  ${String(n).padStart(4)}  ${f}`);
}
console.log(total ? `\n${total} colour(s) outside the token layer (VERBOSE=1 lists each)` : '\nno colours outside the token layer');
process.exit(total ? 1 : 0);
