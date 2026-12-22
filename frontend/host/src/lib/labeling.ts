// Pure helpers for the image_labeling editor (T7 MR 3, docs/plans/image-labeling.md
// "Editor"). They mirror the server's rules in backend/app/schemas/image_labeling.py and
// the spacing check in game_service; keep the numbers in step. The server re-checks
// everything, so these only exist to show problems before a save.

export const MIN_SPOTS = 2;
export const MAX_SPOTS = 6;
export const MAX_LABELS = 8;
export const LABEL_MAX_LEN = 40;
export const ALT_MAX_LEN = 255;
export const MIN_SPOT_GAP = 0.04; // image widths, aspect-corrected
export const MIN_TIME_LIMIT = 20;
export const DEFAULT_TIME_LIMIT = 60;
export const DEFAULT_POINTS = 10; // split across the spots, so 1 point would be fractions

/** The chosen image's state: its natural size once loaded, or why there is none. */
export type ImageStatus = { w: number; h: number } | 'loading' | 'failed';

/** A spot and the label that belongs on it (its correct answer). */
export interface EditorSpot {
  id: string;
  x: number; // 0-1, relative to the image's width
  y: number; // 0-1, relative to the image's height
  labelId: string;
  text: string;
}

/** A label that belongs on no spot. */
export interface EditorDistractor {
  id: string;
  text: string;
}

export interface LabelingState {
  imageId: string | null;
  alt: string;
  spots: EditorSpot[];
  distractors: EditorDistractor[];
}

export const emptyLabeling = (): LabelingState => ({ imageId: null, alt: '', spots: [], distractors: [] });

const ID_CHARS = 'abcdefghijklmnopqrstuvwxyz0123456789';

/**
 * A new 8-character id (the server accepts ^[a-z0-9]{6,12}$), regenerated until it
 * clashes with none in `taken`: spot and label ids must all be distinct.
 */
export function newId(taken: Iterable<string>): string {
  const used = new Set(taken);
  for (;;) {
    const bytes = new Uint8Array(8);
    crypto.getRandomValues(bytes);
    const id = Array.from(bytes, (b) => ID_CHARS[b % ID_CHARS.length]).join('');
    if (!used.has(id)) return id;
  }
}

/** Every id in use, for newId. */
export function takenIds(state: LabelingState): string[] {
  return [
    ...state.spots.flatMap((s) => [s.id, s.labelId]),
    ...state.distractors.map((d) => d.id),
  ];
}

/**
 * Editor state from a stored question. Ids are kept as they are, so placements
 * stored for sessions already played still match after an edit.
 */
export function labelingFromQuestion(
  config: Record<string, unknown>,
  answerData: Record<string, unknown>,
): LabelingState {
  const spots = (config['spots'] as { id: string; x: number; y: number }[] | undefined) ?? [];
  const labels = (config['labels'] as { id: string; text: string }[] | undefined) ?? [];
  const correct = (answerData['correct'] as Record<string, string> | undefined) ?? {};
  const textOf = new Map(labels.map((l) => [l.id, l.text]));
  const used = new Set(Object.values(correct));
  return {
    imageId: (config['canvas_image_id'] as string | undefined) ?? null,
    alt: (config['canvas_image_alt'] as string | undefined) ?? '',
    spots: spots.map((s) => ({
      id: s.id,
      x: s.x,
      y: s.y,
      labelId: correct[s.id] ?? '',
      text: textOf.get(correct[s.id] ?? '') ?? '',
    })),
    distractors: labels.filter((l) => !used.has(l.id)).map((l) => ({ id: l.id, text: l.text })),
  };
}

/** Distance between two spots in image widths, with y scaled by the image's aspect. */
function gap(a: { x: number; y: number }, b: { x: number; y: number }, w: number, h: number): number {
  return Math.hypot(a.x - b.x, (a.y - b.y) * (h / w));
}

/** Indices of every spot that is too close to another (for the live highlight). */
export function tooCloseSpots(spots: { x: number; y: number }[], w: number, h: number): Set<number> {
  const close = new Set<number>();
  for (let i = 0; i < spots.length; i++) {
    for (let j = i + 1; j < spots.length; j++) {
      if (gap(spots[i], spots[j], w, h) < MIN_SPOT_GAP) {
        close.add(i);
        close.add(j);
      }
    }
  }
  return close;
}

/**
 * The first problem with the labeling part of the form, as a sentence, or null.
 * `image` is the chosen image's status: the spacing check needs its natural size.
 */
export function labelingProblem(state: LabelingState, image: ImageStatus): string | null {
  if (!state.imageId) return 'Choose the image players will label.';
  if (image === 'failed') return 'The image failed to load. Choose another image.';
  if (!state.alt.trim()) return 'Describe the image (alt text) for people who can’t see it.';
  if (state.alt.trim().length > ALT_MAX_LEN) return `The image description is over ${ALT_MAX_LEN} characters.`;
  if (state.spots.length < MIN_SPOTS) return `Add at least ${MIN_SPOTS} spots: click the image to place them.`;
  if (state.spots.length > MAX_SPOTS) return `Use at most ${MAX_SPOTS} spots.`;
  const total = state.spots.length + state.distractors.length;
  if (total > MAX_LABELS) return `Use at most ${MAX_LABELS} labels in all (spots plus extra labels).`;

  const texts: { text: string; where: string }[] = [
    ...state.spots.map((s, i) => ({ text: s.text, where: `Spot ${i + 1}'s label` })),
    ...state.distractors.map((d, i) => ({ text: d.text, where: `Extra label ${i + 1}` })),
  ];
  const seen = new Map<string, string>();
  for (const { text, where } of texts) {
    const t = text.trim();
    if (!t) return `${where} is empty.`;
    if (t.length > LABEL_MAX_LEN) return `${where} is over ${LABEL_MAX_LEN} characters.`;
    const key = t.toLowerCase();
    const first = seen.get(key);
    if (first) return `${where} repeats ${first.toLowerCase()} ("${t}"). Labels must differ.`;
    seen.set(key, where);
  }

  if (image === 'loading') return 'Wait for the image to load.';
  const close = tooCloseSpots(state.spots, image.w, image.h);
  if (close.size > 0) {
    const [a, b] = Array.from(close).sort((p, q) => p - q);
    return `Spots ${a + 1} and ${b + 1} are too close for players to tell apart. Move them further apart.`;
  }
  return null;
}

/**
 * The editor's own keys for a save: config (spots and labels; the server shuffles
 * the labels) and answer_data. Only call when labelingProblem returned null.
 */
export function labelingPayload(state: LabelingState): {
  config: Record<string, unknown>;
  answer_data: Record<string, unknown>;
} {
  return {
    config: {
      canvas_image_id: state.imageId,
      canvas_image_alt: state.alt.trim(),
      spots: state.spots.map((s) => ({ id: s.id, x: s.x, y: s.y })),
      labels: [
        ...state.spots.map((s) => ({ id: s.labelId, text: s.text.trim() })),
        ...state.distractors.map((d) => ({ id: d.id, text: d.text.trim() })),
      ],
    },
    answer_data: { correct: Object.fromEntries(state.spots.map((s) => [s.id, s.labelId])) },
  };
}

/** The labels as a player receives them: every label, in a random order. */
export function shuffledLabels(state: LabelingState): string[] {
  const texts = [...state.spots.map((s) => s.text), ...state.distractors.map((d) => d.text)]
    .map((t) => t.trim())
    .filter(Boolean);
  for (let i = texts.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [texts[i], texts[j]] = [texts[j], texts[i]];
  }
  return texts;
}
