import { Moon, Sun } from 'lucide-react';
import { useTheme } from '../lib/theme';

/**
 * The light/dark switch (T9). `floating` pins it to the top-right of a page that has no sidebar;
 * `inline` is a full-width row for a sidebar. The label names the theme you will get, and the
 * button is at least 44px tall so it is easy to hit on a phone.
 */
export function ThemeToggle({ variant = 'floating' }: { variant?: 'floating' | 'inline' }) {
  const [theme, toggle] = useTheme();
  const next = theme === 'dark' ? 'light' : 'dark';
  const Icon = theme === 'dark' ? Sun : Moon;
  const base =
    'inline-flex items-center gap-3 rounded-lg text-sm font-medium transition-colors text-fg-secondary hover:bg-raised hover:text-fg';
  return (
    <button
      type="button"
      onClick={toggle}
      aria-label={`Switch to ${next} theme`}
      title={`Switch to ${next} theme`}
      className={
        variant === 'floating'
          ? `${base} fixed top-3 right-3 z-40 h-11 w-11 justify-center border border-line-strong bg-surface`
          : `${base} w-full px-4 py-2.5 min-h-11`
      }
    >
      <Icon size={variant === 'floating' ? 20 : 16} aria-hidden="true" />
      {variant === 'inline' && <span>{theme === 'dark' ? 'Light theme' : 'Dark theme'}</span>}
    </button>
  );
}
