import type { ReactNode } from 'react';
import { cn } from '../../lib/utils';
import type { Confidence } from './types';

// Semantic theme tokens (frontend/shared/theme), so these screens follow light and dark.
export const controlClass =
  'w-full rounded-lg border border-line-strong bg-surface px-3 py-2 text-fg placeholder-fg-muted ' +
  'focus:outline-none focus:ring-2 focus:ring-focus disabled:opacity-60';

export function Label({ htmlFor, children }: { htmlFor?: string; children: ReactNode }) {
  return (
    <label htmlFor={htmlFor} className="block text-sm font-medium text-fg mb-1">
      {children}
    </label>
  );
}

export function Hint({ id, children }: { id?: string; children: ReactNode }) {
  return (
    <p id={id} className="text-xs text-fg-muted mt-1">
      {children}
    </p>
  );
}

export function ErrorBanner({ children }: { children: ReactNode }) {
  return (
    <div
      role="alert"
      className="rounded-lg border border-danger-border bg-danger-soft px-4 py-3 text-sm text-danger-text"
    >
      {children}
    </div>
  );
}

export function InfoBanner({ children }: { children: ReactNode }) {
  return (
    <div
      role="status"
      className="rounded-lg border border-line-strong bg-surface px-4 py-3 text-sm text-fg"
    >
      {children}
    </div>
  );
}

const CONFIDENCE_STYLE: Record<Confidence, string> = {
  high: 'border-success-border bg-success-soft text-success-text',
  medium: 'border-warning-border bg-warning-soft text-warning-text',
  low: 'border-danger-border bg-danger-soft text-danger-text',
};

export function ConfidenceBadge({ confidence }: { confidence: Confidence }) {
  return (
    <span
      className={cn(
        'inline-flex items-center rounded-full border px-2 py-0.5 text-xs font-medium',
        CONFIDENCE_STYLE[confidence],
      )}
    >
      {confidence} confidence
    </span>
  );
}

export function Pill({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <span
      className={cn(
        'inline-flex items-center rounded-full border border-line-strong bg-raised px-2 py-0.5 text-xs font-medium text-fg',
        className,
      )}
    >
      {children}
    </span>
  );
}
