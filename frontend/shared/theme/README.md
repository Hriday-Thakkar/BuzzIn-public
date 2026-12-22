# frontend/shared/theme/

The colour system for all three apps (T9). It is the one directory the apps share, and only for
plain files: CSS and a Tailwind preset. No React code is shared (each app keeps its own copy of
`src/lib/theme.ts` and `src/components/ThemeToggle.tsx`, like its other UI primitives), because
a file outside an app cannot resolve that app's `node_modules`.

## Files

- **`tokens.css`**: every colour value, as `R G B` triples in CSS variables (`--c-surface`, ...),
  for the dark theme, the light theme, and the OS preference. Imported first thing in each app's
  `src/index.css`. It also sets a visible `:focus-visible` outline on every interactive element.
- **`tailwind-preset.ts`**: `themePreset({ strict })` maps the variables to Tailwind colours, so
  `bg-surface`, `text-fg-muted`, `border-line`, `bg-accent`, `text-on-accent` and `bg-surface/60`
  work. Listed under `presets` in each app's `tailwind.config.ts`.

## Using the tokens

Pick the class by role, not by look:

| Need | Class |
|---|---|
| page / card / hover or input on a card | `bg-canvas` / `bg-surface` / `bg-raised` |
| divider / edge of an input or button | `border-line` / `border-line-strong` |
| text, strongest to quietest | `text-fg` / `text-fg-secondary` / `text-fg-muted` |
| primary action | `bg-accent hover:bg-accent-hover text-on-accent` |
| selected tint, link text, selected edge | `bg-accent-soft`, `text-accent-text`, `border-accent-border` |
| destructive / error | `bg-danger text-on-danger`, `text-danger-text`, `bg-danger-soft`, `border-danger-border` |
| correct / success | `bg-success text-on-success`, `text-success-text`, `bg-success-soft`, `border-success-border` |
| warning / partial | `bg-warning text-on-warning`, `text-warning-text`, `bg-warning-soft`, `border-warning-border` |
| answer tiles | `bg-choice-1` ... `bg-choice-8` with `text-on-accent` |
| keyboard focus ring | `ring-focus` (the global outline already covers elements with no ring) |
| always white (a QR code's backing, a toggle knob, a ring round a marker over a photo) | `bg-paper`, `border-paper` |
| a modal's dimmed backdrop | `bg-overlay/60` |

Rules:

- **Text and its background must be a pair from the table.** `text-fg-muted` on `bg-surface` is
  fine; `text-fg-muted` on `bg-accent` is not. Use the `on-*` token for text on a solid fill.
- **Never write a palette class, `white`/`black`, or a hex value** in a component. In JavaScript
  (a canvas, an SVG attribute) read a token with
  `getComputedStyle(document.documentElement).getPropertyValue('--c-surface')` and build
  `rgb(${value})`; redraw when the theme changes (the `data-theme` attribute changes).
- Add a role by adding it to **all four blocks** of `tokens.css` and to `tokenNames` in the preset.

## Checks (hand-run; CI has no browser and T2 forbids changing CI)

```bash
node scripts/check_theme_contrast.mjs        # WCAG AA for every token pairing, both themes
node scripts/check_theme_tokens.mjs host     # raw colours still in an app (VERBOSE=1 lists them)
node scripts/check_theme_toggle.mjs --base http://localhost:8080   # OS default, toggle, persistence
node scripts/ui_capture.mjs --base http://localhost:8080 --out docs/ui/after --theme light
```

## strict mode

While an app still has raw palette classes, its `tailwind.config.ts` uses
`themePreset({ strict: false })` (tokens added beside Tailwind's palette). When
`check_theme_tokens.mjs <app>` reports nothing, switch it to `strict: true`: the default palette is
removed, so any raw class that sneaks in later compiles to nothing and shows up as a missing
style.

## How the theme is chosen

1. The inline script in each app's `index.html` runs before first paint: it reads
   `localStorage['buzzer-theme']` (`light` or `dark`); if nothing is saved it uses
   `prefers-color-scheme`. It sets `<html data-theme>`.
2. `ThemeToggle` (`src/components/`) calls `src/lib/theme.ts`, which flips `data-theme` and saves
   the choice. While nothing is saved, an OS change updates the page live.
3. If JavaScript has not run, `tokens.css` still follows `prefers-color-scheme` on its own.
