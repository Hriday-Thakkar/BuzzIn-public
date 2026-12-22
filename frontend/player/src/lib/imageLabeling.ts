import type { LabelingSpot, Placements, QuestionConfig } from '../types/game';

/** Correctly placed spots: k of n. */
export function countRight(correct: Placements, placements: Placements | null | undefined): number {
  if (!placements) return 0;
  return Object.entries(correct).filter(([sid, lid]) => placements[sid] === lid).length;
}

/**
 * The verdict for a board, from k alone (docs/plans/image-labeling.md, D3), so a
 * question worth 0 points still gets the right one.
 */
export function verdict(k: number, n: number): { text: string; tone: 'right' | 'partial' | 'wrong' } {
  if (n > 0 && k === n) return { text: 'Correct!', tone: 'right' };
  if (k > 0) return { text: `Partly correct (${k} of ${n})`, tone: 'partial' };
  return { text: 'Incorrect', tone: 'wrong' };
}

export function labelText(config: QuestionConfig, labelId: string | undefined): string {
  return config.labels?.find((l) => l.id === labelId)?.text ?? '—';
}

/** "1 Aorta, 2 —, 3 Valve" in spot order. */
export function describeBoard(config: QuestionConfig, placements: Placements | null | undefined): string {
  const spots: LabelingSpot[] = config.spots ?? [];
  if (!placements || Object.keys(placements).length === 0) return 'No labels placed';
  return spots.map((s, i) => `${i + 1} ${labelText(config, placements[s.id])}`).join(', ');
}
