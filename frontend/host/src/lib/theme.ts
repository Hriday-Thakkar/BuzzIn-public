// Theme choice (T9): 'light' or 'dark', saved in localStorage and applied as <html data-theme>.
// The inline script in index.html applies the saved choice (or the OS preference on a first visit)
// before first paint; this module is what the toggle uses afterwards. The tokens themselves are in
// frontend/shared/theme/tokens.css.
import { useCallback, useEffect, useState } from 'react';

export type Theme = 'light' | 'dark';
export const THEME_KEY = 'buzzer-theme';

const isTheme = (v: unknown): v is Theme => v === 'light' || v === 'dark';

export function storedTheme(): Theme | null {
  try {
    const v = localStorage.getItem(THEME_KEY);
    return isTheme(v) ? v : null;
  } catch {
    return null; // storage can be blocked (private window); the OS preference still applies
  }
}

export function systemTheme(): Theme {
  return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
}

export function currentTheme(): Theme {
  const attr = document.documentElement.getAttribute('data-theme');
  return isTheme(attr) ? attr : storedTheme() ?? systemTheme();
}

function apply(theme: Theme) {
  document.documentElement.setAttribute('data-theme', theme);
}

/** Switch and remember the choice. */
export function setTheme(theme: Theme) {
  apply(theme);
  try {
    localStorage.setItem(THEME_KEY, theme);
  } catch {
    /* not saved; applies for this visit only */
  }
}

/** The current theme and a function that flips it. Follows the OS while nothing is saved. */
export function useTheme(): [Theme, () => void] {
  const [theme, setLocal] = useState<Theme>(currentTheme);

  useEffect(() => {
    const mq = window.matchMedia('(prefers-color-scheme: dark)');
    const onChange = () => {
      if (storedTheme() === null) {
        apply(systemTheme());
        setLocal(systemTheme());
      }
    };
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }, []);

  const toggle = useCallback(() => {
    const next: Theme = currentTheme() === 'dark' ? 'light' : 'dark';
    setTheme(next);
    setLocal(next);
  }, []);

  return [theme, toggle];
}
