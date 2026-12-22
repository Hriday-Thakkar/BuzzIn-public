import type { AnswerReveal, NumericEstimateReveal } from '../types/game';

// The host's histogram for numeric_estimate (docs/plans/numeric-estimate.md): the
// room's guesses across 10 equal bins of the question's range.
//
// It computes nothing. The bin edge labels (`binEdges`), the target's bin and the
// bins each credit band touches all come from the server, so Python and TypeScript
// can never disagree about which bin a value belongs to, or how a number is printed.
// Shared by ResultsPage and GameOverPage (those two already duplicate their bar-chart
// code; this type does not add a third copy).

interface Props {
  /** The 11 bin edge labels from the server; null/absent for a malformed question. */
  binEdges: string[] | null | undefined;
  /** Count of answers per bin, keyed "0".."9". */
  distribution: Record<string, number>;
  /** The answer reveal; only the ACCURACY (`numeric_estimate`) reveal marks bins. */
  reveal?: AnswerReveal;
  unit?: string;
  totalAnswered?: number;
  totalPlayers?: number;
  /** Smaller rows, for the recap cards. */
  compact?: boolean;
}

const BIN_COUNT = 10;

function asNumericReveal(reveal: AnswerReveal | undefined): NumericEstimateReveal | null {
  return reveal && reveal.type === 'numeric_estimate' ? (reveal as NumericEstimateReveal) : null;
}

function inRange(i: number, range: [number, number] | null | undefined): boolean {
  return !!range && range[0] <= i && i <= range[1];
}

export function NumericHistogram({
  binEdges,
  distribution,
  reveal,
  unit,
  totalAnswered,
  totalPlayers,
  compact = false,
}: Props) {
  if (!binEdges || binEdges.length !== BIN_COUNT + 1) return null;

  const numeric = asNumericReveal(reveal);
  const counts = Array.from({ length: BIN_COUNT }, (_, i) => distribution[String(i)] ?? 0);
  const maxCount = Math.max(...counts, 1);
  const unitText = unit ? ` ${unit}` : '';

  const summary = counts
    .map((count, i) => `${binEdges[i]} to ${binEdges[i + 1]}${unitText}: ${count}`)
    .join('; ');

  return (
    <figure
      className="w-full max-w-2xl space-y-2 m-0"
      aria-label={`Guesses across ten ranges. ${summary}`}
    >
      {numeric && numeric.targetText !== null && (
        <figcaption className="text-fg-secondary text-base text-center">
          Answer: <span className="font-semibold text-success-text">{numeric.targetText}{unitText}</span>
          {numeric.fullToleranceText !== null && (
            <span className="text-fg-muted">
              {' '}
              · full credit within {numeric.fullToleranceText}
              {numeric.partialToleranceText !== null &&
                `, partial within ${numeric.partialToleranceText}`}
            </span>
          )}
        </figcaption>
      )}

      {counts.map((count, i) => {
        const isTarget = numeric?.targetBin === i;
        const full = inRange(i, numeric?.fullBins);
        // Full credit wins where the two bands overlap.
        const partial = !full && inRange(i, numeric?.partialBins);
        const barColor = full ? 'bg-success' : partial ? 'bg-warning' : 'bg-accent';
        // The count sits on the bar, so its colour is the text token paired with the fill.
        const barText = full ? 'text-on-success' : partial ? 'text-on-warning' : 'text-on-accent';
        const pct = Math.round((count / maxCount) * 100);

        return (
          <div key={i} className="flex items-center gap-3">
            <span
              className={`text-fg-secondary font-mono text-right shrink-0 ${compact ? 'w-40 text-xs' : 'w-48 text-base'}`}
            >
              {binEdges[i]} – {binEdges[i + 1]}
            </span>
            <div className={`flex-1 bg-raised rounded-full overflow-hidden ${compact ? 'h-5' : 'h-8'}`}>
              <div
                className={`h-full rounded-full flex items-center justify-end pr-2 transition-all duration-500 ${barColor}`}
                style={{ width: `${Math.max(pct, count > 0 ? 4 : 0)}%` }}
              >
                {count > 0 && <span className={`${barText} font-bold ${compact ? 'text-xs' : 'text-sm'}`}>{count}</span>}
              </div>
            </div>
            <span className={`shrink-0 font-semibold ${compact ? 'text-xs w-28' : 'text-sm w-36'} ${full ? 'text-success-text' : 'text-warning-text'}`}>
              {isTarget && '◎ Answer '}
              {full ? '✓ full' : partial ? '~ partial' : ''}
            </span>
          </div>
        );
      })}

      {totalAnswered !== undefined && totalPlayers !== undefined && (
        <p className="text-fg-muted text-sm lg:text-base text-right pt-1">
          {totalAnswered} / {totalPlayers} answered
        </p>
      )}
    </figure>
  );
}
