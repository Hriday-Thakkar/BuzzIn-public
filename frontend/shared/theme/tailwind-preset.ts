/**
 * Maps the CSS variables in tokens.css into Tailwind's colour palette (T9). Each app's
 * tailwind.config.ts lists `themePreset({ strict })` as a preset. The variables hold "R G B"
 * triples, so opacity modifiers work: `bg-surface/60`, `border-line/50`.
 *
 * strict: false  the tokens are added beside Tailwind's default palette. Raw classes such as
 *                `bg-slate-800` still compile; use this while an app is being converted.
 * strict: true   the default palette is removed. A raw palette class compiles to nothing and shows
 *                up at once as a missing style, which is how an app proves it is fully converted.
 *                Only `transparent` and `current` remain besides the tokens.
 * An app moves to strict: true when it has no raw palette classes left (scripts/check_theme_tokens.mjs).
 */
const token = (name: string) => `rgb(var(--c-${name}) / <alpha-value>)`;

export const tokenNames = [
  'canvas', 'surface', 'raised', 'line', 'line-strong',
  'fg', 'fg-secondary', 'fg-muted',
  'accent', 'accent-hover', 'on-accent', 'accent-soft', 'accent-text', 'accent-border',
  'danger', 'danger-hover', 'on-danger', 'danger-soft', 'danger-text', 'danger-border',
  'success', 'on-success', 'success-soft', 'success-text', 'success-border',
  'warning', 'on-warning', 'warning-soft', 'warning-text', 'warning-border',
  'choice-1', 'choice-2', 'choice-3', 'choice-4', 'choice-5', 'choice-6', 'choice-7', 'choice-8',
  'focus', 'overlay', 'paper',
] as const;

const tokens = Object.fromEntries(tokenNames.map((n) => [n, token(n)]));

// Typed by hand rather than as Tailwind's `Config`: this file sits outside every app, so it cannot
// resolve `tailwindcss` from its own folder. The shape is a subset of a Tailwind preset.
export interface ThemePreset {
  content: string[];
  theme: { colors: Record<string, string> } | { extend: { colors: Record<string, string> } };
}

export function themePreset({ strict }: { strict: boolean }): ThemePreset {
  return {
    content: [],
    theme: strict
      ? { colors: { transparent: 'transparent', current: 'currentColor', ...tokens } }
      : { extend: { colors: tokens } },
  };
}
