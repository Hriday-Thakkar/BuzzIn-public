import type { Draft, Options } from './types';

// The draft lives in component state and is mirrored here so a reload or an
// accidental navigation does not lose it. Keyed by user id (from the JWT `sub`) so a
// shared computer never shows one host's draft to the next.

const PREFIX = 'buzzer.aiDraft.v1:';

export interface StoredDraft {
  draft: Draft;
  courseId: number | null;
  options: Options;
}

function userId(): string | null {
  try {
    const token = localStorage.getItem('token');
    if (!token) return null;
    const payload = token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/');
    const sub = (JSON.parse(atob(payload)) as { sub?: unknown }).sub;
    return typeof sub === 'string' ? sub : null;
  } catch {
    return null;
  }
}

export function loadDraft(): StoredDraft | null {
  try {
    const id = userId();
    if (!id) return null;
    const raw = sessionStorage.getItem(PREFIX + id);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as StoredDraft;
    if (!parsed?.draft?.questions) return null;
    // Drafts saved before per-type minimums existed have no such field.
    parsed.options = { ...parsed.options, min_per_type: parsed.options?.min_per_type ?? {} };
    return parsed;
  } catch {
    return null;
  }
}

export function saveDraft(value: StoredDraft): void {
  try {
    const id = userId();
    if (id) sessionStorage.setItem(PREFIX + id, JSON.stringify(value));
  } catch {
    // storage full or disabled: the in-memory draft still works
  }
}

export function clearDraft(): void {
  try {
    const id = userId();
    if (id) sessionStorage.removeItem(PREFIX + id);
  } catch {
    // ignore
  }
}
