# Theming: tokens, light and dark (T9)

Status: done. All three apps are on the tokens with `strict: true` and no raw colours left; evidence in `docs/ui/`. Author: Hriday. Split with Amiah: Hriday builds the
token layer and converts Host and Admin; Amiah converts Player, the canvas board and the image
surfaces on top of it. The T3 design-before-code process is not required for T9, so this is a short
plan rather than a Goldfish-tested spec.

## Problem

All three apps hardcode one dark palette: about 1,060 raw Tailwind classes (`bg-slate-800`,
`text-red-400`) in 53 files, and a hex body colour in each `index.css`. There is no way to offer a
light theme, no toggle, and several pairings fail WCAG AA even in the current dark theme (the 100+
uses of `text-slate-500` and `-600` on slate-800/900, and white text on `bg-green-500`).

## Decisions

| # | Decision | Why |
|---|---|---|
| 1 | One token file, `frontend/shared/theme/tokens.css`, plus a Tailwind preset in the same folder | The colours must be written once. Only plain files are shared: a file outside an app cannot resolve that app's `node_modules`, so React code (`theme.ts`, `ThemeToggle.tsx`) is copied into each app like its other UI primitives |
| 2 | Tokens are `R G B` triples (`--c-surface: 30 41 59`), mapped as `rgb(var(--c-x) / <alpha-value>)` | Existing code uses opacity variants (`bg-slate-800/60`); a plain hex variable cannot take one |
| 3 | Names are roles (`surface`, `fg-muted`, `accent`, `danger-soft`, `on-accent`), not looks | A raw class can map to different roles depending on the context, so the mapping is by role |
| 4 | Every solid fill has a matching `on-*` text token | White text on `bg-success` fails AA in dark mode; the pair is chosen so each passes in both themes |
| 5 | Theme = `<html data-theme>`, set before first paint by a tiny inline script in each `index.html` (saved choice, else OS preference); `tokens.css` also follows `prefers-color-scheme` if no script ran | No flash on load, and a first visit follows the OS |
| 6 | Tailwind preset has `strict`: false while an app is being converted, true when done | `strict: true` removes the default palette, so a leftover raw class shows as a missing style instead of silently passing |
| 7 | Contrast and bypass checks are committed scripts (`scripts/check_theme_*.mjs`), run by hand | CI has no browser, and T2 forbids changing CI |
| 8 | Answer tiles use `choice-1`..`choice-8`, which pass 4.5:1 with white text in both themes | Tiles are the player's main surface, and the old yellow/orange/teal tiles fail with white text |
| 9 | The light/dark toggle is a 44px button: in the sidebar for Host and Admin, floating top-right on login and Host game screens | Reachable without disturbing the layouts; Player places its own on screens where it will not sit over the timer or an answer |

## Accessibility bar

WCAG 2.1 AA: 4.5:1 for text and 3:1 for input edges and the focus ring, in both themes; a visible
`:focus-visible` outline on every interactive element. `check_theme_contrast.mjs` checks 53
pairings per theme; the browser captures are the evidence that rendered pages use them.

## Conversion method

1. A scripted remap turns raw classes into token classes by role. The same class is remapped by
   context: `text-white` on a coloured fill becomes `text-on-accent`/`-danger`/`-success`, but a
   heading's `text-white` becomes `text-fg`; `bg-slate-800` is `bg-surface`, `bg-slate-700` is
   `bg-raised`, `text-slate-400` and `-500` are `text-fg-muted` (the old `-500` failed AA).
2. Every file's diff is read afterwards, because a class used for two jobs is the case a script
   gets wrong.
3. The page is then checked in both themes in a real browser (`ui_capture.mjs`), including the
   Host game screens at a classroom distance and the Player screens at phone width.
4. `check_theme_tokens.mjs <app>` must report nothing before the app's preset goes `strict: true`.

## Risks

- A remap that picks the wrong role is invisible in one theme and unreadable in the other. The
  second theme's screenshots are how it is caught.
- Canvas drawing (the Player image board) uses hex colours in JavaScript, which tokens cannot
  reach; it needs to read the CSS variables and redraw when `data-theme` changes. That is Amiah's
  part.
- Muted text is now lighter in dark mode (`fg-muted` is slate-300-ish, not slate-400/500) so it
  passes AA. Pages look slightly crisper, and secondary text is less recessive.

## Evidence

`docs/ui/before/` (captured from `main` before any of this) and `docs/ui/after/` (light and dark),
produced by `scripts/ui_capture.mjs` from one scripted game. The selection strategy: every distinct
screen of each app, with the live game captured on the Host at desktop size and the Player at phone
size, covering each new T7 and T8 surface (numeric results, canvas board, image library, picker,
editors).
