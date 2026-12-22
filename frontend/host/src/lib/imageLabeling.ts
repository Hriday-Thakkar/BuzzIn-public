import type { AnswerReveal, Placements, QuestionConfig } from '../types/game';

export interface SpotStat {
  /** The intended label's text, or null if the reveal has none. */
  correctLabel: string | null;
  /** % of answering players who got this spot right, or null when not graded. */
  pctRight: number | null;
  /** The most placed labels on this spot, most first (at most 3). */
  top: { text: string; count: number; correct: boolean }[];
}

/** The answer mapping from a reveal: ACCURACY, or COMPLETENESS (which carries it too). */
export function revealMapping(reveal: AnswerReveal): Placements {
  return 'correct' in reveal && reveal.correct ? reveal.correct : {};
}

/**
 * Per-spot stats for the results screens. "% right" = players who put the correct
 * label on the spot / totalAnswered (players with a score), from the
 * "<spot>:<label>" distribution keys; only under ACCURACY.
 */
export function spotStats(
  config: QuestionConfig,
  reveal: AnswerReveal,
  distribution: Record<string, number>,
  totalAnswered: number,
): SpotStat[] {
  const correct = revealMapping(reveal);
  const graded = reveal.type === 'image_labeling';
  const labelText = (id: string) => config.labels?.find((l) => l.id === id)?.text ?? '';
  return (config.spots ?? []).map((spot) => {
    const right = correct[spot.id];
    const placed = Object.entries(distribution)
      .filter(([key]) => key.startsWith(`${spot.id}:`))
      .map(([key, count]) => {
        const labelId = key.slice(spot.id.length + 1);
        return { text: labelText(labelId), count, correct: labelId === right };
      })
      .filter((p) => p.text)
      .sort((a, b) => b.count - a.count);
    const rightCount = right ? distribution[`${spot.id}:${right}`] ?? 0 : 0;
    return {
      correctLabel: right ? labelText(right) || null : null,
      pctRight: graded && totalAnswered > 0 ? Math.round((rightCount / totalAnswered) * 100) : null,
      top: placed.slice(0, 3),
    };
  });
}
