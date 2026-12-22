import { useEffect, useState } from 'react';
import { useGame } from './GameLayout';
import { Button } from '../../components/ui/button';
import { NumericHistogram } from '../../components/NumericHistogram';
import type { AnswerReveal } from '../../types/game';
import { ImageSpots } from '../../components/ImageSpots';
import { spotStats } from '../../lib/imageLabeling';
import { ImageThumb } from '../../components/ImageThumb';

const RESULTS_DISPLAY_SECONDS = 10;

function optionLabel(i: number): string {
  return String.fromCharCode(65 + i);
}

// ---------------------------------------------------------------------------
// Levenshtein distance — used to colour word-cloud entries for FITB questions
// ---------------------------------------------------------------------------

function levenshtein(a: string, b: string): number {
  const m = a.length, n = b.length;
  const dp: number[][] = Array.from({ length: m + 1 }, (_, i) =>
    Array.from({ length: n + 1 }, (_, j) => (i === 0 ? j : j === 0 ? i : 0))
  );
  for (let i = 1; i <= m; i++) {
    for (let j = 1; j <= n; j++) {
      dp[i][j] =
        a[i - 1] === b[j - 1]
          ? dp[i - 1][j - 1]
          : 1 + Math.min(dp[i - 1][j], dp[i][j - 1], dp[i - 1][j - 1]);
    }
  }
  return dp[m][n];
}

// ---------------------------------------------------------------------------
// Word Cloud — for fill_in_the_blank questions
// ---------------------------------------------------------------------------

interface WordCloudProps {
  distribution: Record<string, number>;
  answerReveal: AnswerReveal;
  totalAnswered: number;
  totalPlayers: number;
}

function WordCloud({ distribution, answerReveal, totalAnswered, totalPlayers }: WordCloudProps) {
  const entries = Object.entries(distribution).sort(([, a], [, b]) => b - a);
  const maxCount = Math.max(...entries.map(([, c]) => c), 1);

  const isAccuracy =
    'type' in answerReveal && answerReveal.type === 'fill_in_the_blank';
  const acceptedAnswers: string[] =
    isAccuracy && 'acceptedAnswers' in answerReveal
      ? (answerReveal as { type: 'fill_in_the_blank'; acceptedAnswers: string[]; editDistance: number }).acceptedAnswers.map(a => a.toLowerCase())
      : [];
  const editDistance: number =
    isAccuracy && 'editDistance' in answerReveal
      ? (answerReveal as { type: 'fill_in_the_blank'; acceptedAnswers: string[]; editDistance: number }).editDistance
      : 0;

  function sizeClass(count: number): string {
    const f = count / maxCount;
    if (f > 0.75) return 'text-5xl font-black';
    if (f > 0.5)  return 'text-4xl font-bold';
    if (f > 0.25) return 'text-3xl font-semibold';
    if (f > 0.1)  return 'text-2xl font-medium';
    return 'text-xl';
  }

  function isCorrectWord(word: string): boolean {
    if (!isAccuracy || acceptedAnswers.length === 0) return false;
    return acceptedAnswers.some(a => levenshtein(word.toLowerCase(), a) <= editDistance);
  }

  return (
    <div className="w-full max-w-3xl flex flex-col gap-4">
      {isAccuracy && acceptedAnswers.length > 0 && (
        <p className="text-center text-fg-muted text-base">
          Correct answer:{' '}
          <span className="text-success-text font-semibold">
            {(answerReveal as { acceptedAnswers: string[] }).acceptedAnswers.join(' / ')}
            {editDistance > 0 && (
              <span className="text-fg-muted font-normal text-sm ml-1">(±{editDistance})</span>
            )}
          </span>
        </p>
      )}

      <div className="flex flex-wrap gap-x-5 gap-y-3 justify-center items-center min-h-32 p-4 bg-surface/40 rounded-2xl">
        {entries.map(([word, count]) => (
          <span
            key={word}
            title={`${count} player${count !== 1 ? 's' : ''}`}
            className={`${sizeClass(count)} transition-colors ${
              isCorrectWord(word) ? 'text-success-text' : 'text-fg-secondary'
            }`}
          >
            {word}
          </span>
        ))}
        {entries.length === 0 && (
          <p className="text-fg-muted text-sm">No answers submitted</p>
        )}
      </div>

      <p className="text-fg-muted text-base text-right">
        {totalAnswered} / {totalPlayers} answered
      </p>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Bar Chart — for multiple_choice and true_false
// ---------------------------------------------------------------------------

interface BarChartProps {
  // imageId (T8): set on every bar when any option has an image (null = none), so
  // the labels stay aligned; undefined when the question has no option images.
  bars: { label: string; count: number; correct: boolean | null; imageId?: string | null }[];
  totalAnswered: number;
  totalPlayers: number;
}

function AnswerBarChart({ bars, totalAnswered, totalPlayers }: BarChartProps) {
  const maxCount = Math.max(...bars.map(b => b.count), 1);

  return (
    <div className="w-full max-w-2xl space-y-3">
      {bars.map((bar, i) => {
        const pct = Math.round((bar.count / maxCount) * 100);
        const barColor =
          bar.correct === true
            ? 'bg-success'
            : bar.correct === false
            ? 'bg-line-strong'
            : 'bg-accent';
        // The count sits on the bar, so its colour is the text token paired with the fill.
        const barText = bar.correct === true ? 'text-on-success' : 'text-on-accent';

        return (
          <div key={i} className="flex items-center gap-3">
            {/* alt="": the "A  text" label beside it is the text alternative. */}
            {bar.imageId !== undefined &&
              (bar.imageId ? (
                <ImageThumb eager id={bar.imageId} alt="" className="w-12 h-12 object-cover rounded-lg shrink-0" />
              ) : (
                <span className="w-12 h-12 shrink-0" />
              ))}
            <span className="text-fg-secondary font-bold font-mono w-8 text-right shrink-0">
              {bar.label}
            </span>
            <div className="flex-1 bg-raised rounded-full h-10 overflow-hidden">
              <div
                className={`h-full rounded-full flex items-center justify-end pr-3 transition-all duration-500 ${barColor}`}
                style={{ width: `${Math.max(pct, bar.count > 0 ? 4 : 0)}%` }}
              >
                {bar.count > 0 && (
                  <span className={`${barText} font-bold text-base`}>{bar.count}</span>
                )}
              </div>
            </div>
            {bar.correct === true && (
              <span className="text-success-text text-base font-semibold shrink-0">✓ Correct</span>
            )}
            {bar.count === 0 && bar.correct !== true && (
              <span className="text-fg-muted text-base shrink-0">0</span>
            )}
          </div>
        );
      })}

      <p className="text-fg-muted text-base text-right pt-1">
        {totalAnswered} / {totalPlayers} answered
      </p>
    </div>
  );
}

function buildBars(
  reveal: AnswerReveal,
  distribution: Record<string, number>,
  options: string[] | undefined,
  optionImageIds?: (string | null)[],
): BarChartProps['bars'] {
  const withImages = (optionImageIds ?? []).some(Boolean);
  const imageId = (i: number) => (withImages ? optionImageIds?.[i] ?? null : undefined);
  if (reveal.type === 'multiple_choice') {
    const opts = options ?? [];
    return opts.map((opt, i) => ({
      label: `${optionLabel(i)}  ${opt}`,
      count: distribution[String(i)] ?? 0,
      correct: reveal.correctIndices.includes(i),
      imageId: imageId(i),
    }));
  }

  if (reveal.type === 'multi_select') {
    const opts = options ?? [];
    return opts.map((opt, i) => ({
      label: `${optionLabel(i)}  ${opt}`,
      count: distribution[String(i)] ?? 0,
      correct: (reveal.answerPoints[i] ?? 0) > 0,
      imageId: imageId(i),
    }));
  }

  if (reveal.type === 'true_false') {
    return [
      { label: 'True', count: distribution['true'] ?? 0, correct: reveal.correctValue === true },
      { label: 'False', count: distribution['false'] ?? 0, correct: reveal.correctValue === false },
    ];
  }

  // completeness (non-FITB) — no right/wrong
  if (options && options.length > 0) {
    return options.map((opt, i) => ({
      label: `${optionLabel(i)}  ${opt}`,
      count: distribution[String(i)] ?? 0,
      correct: null,
      imageId: imageId(i),
    }));
  }

  if ('true' in distribution || 'false' in distribution) {
    return [
      { label: 'True', count: distribution['true'] ?? 0, correct: null },
      { label: 'False', count: distribution['false'] ?? 0, correct: null },
    ];
  }

  return [];
}

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------

export default function ResultsPage() {
  const { questionResults, currentQuestion, autoAdvance, emitAdvance } = useGame();
  const [countdown, setCountdown] = useState(RESULTS_DISPLAY_SECONDS);

  const isLast = currentQuestion
    ? currentQuestion.questionNumber >= currentQuestion.totalQuestions
    : false;

  useEffect(() => {
    if (!autoAdvance) return;
    setCountdown(RESULTS_DISPLAY_SECONDS);
    const interval = setInterval(() => {
      setCountdown(prev => {
        if (prev <= 1) { clearInterval(interval); emitAdvance(); return 0; }
        return prev - 1;
      });
    }, 1000);
    return () => clearInterval(interval);
  }, [autoAdvance, questionResults, emitAdvance]);

  const isFitb = currentQuestion?.type === 'fill_in_the_blank';
  const isNumeric = currentQuestion?.type === 'numeric_estimate';
  const isLabeling = currentQuestion?.type === 'image_labeling';

  const bars =
    !isFitb && !isNumeric && !isLabeling && questionResults
      ? buildBars(
          questionResults.answerReveal,
          questionResults.answerDistribution,
          currentQuestion?.config?.options,
          currentQuestion?.config?.option_image_ids,
        )
      : [];

  return (
    <div className="min-h-screen flex flex-col items-center justify-center p-8 gap-8">
      <h2 className="text-3xl font-bold text-fg">
        Question {currentQuestion?.questionNumber} Results
      </h2>

      {currentQuestion && (
        <p className="text-fg-secondary text-xl text-center max-w-2xl">
          {currentQuestion.prompt}
        </p>
      )}

      {questionResults && isLabeling && currentQuestion ? (
        <div className="flex flex-col items-center gap-3">
          <ImageSpots
            imageId={currentQuestion.config.canvas_image_id}
            alt={currentQuestion.config.canvas_image_alt}
            spots={currentQuestion.config.spots ?? []}
            stats={spotStats(
              currentQuestion.config,
              questionResults.answerReveal,
              questionResults.answerDistribution,
              questionResults.totalAnswered,
            )}
            maxHeightClass="max-h-[55vh]"
          />
          <p className="text-fg-muted text-base">
            {questionResults.totalAnswered} / {questionResults.totalPlayers} answered
            {questionResults.answerReveal.type === 'image_labeling' && ' · % = players who placed the right label'}
          </p>
        </div>
      ) : questionResults && isFitb ? (
        <WordCloud
          distribution={questionResults.answerDistribution}
          answerReveal={questionResults.answerReveal}
          totalAnswered={questionResults.totalAnswered}
          totalPlayers={questionResults.totalPlayers}
        />
      ) : questionResults && isNumeric ? (
        <NumericHistogram
          binEdges={currentQuestion?.binEdges}
          distribution={questionResults.answerDistribution}
          reveal={questionResults.answerReveal}
          unit={currentQuestion?.config?.unit}
          totalAnswered={questionResults.totalAnswered}
          totalPlayers={questionResults.totalPlayers}
        />
      ) : questionResults ? (
        <AnswerBarChart
          bars={bars}
          totalAnswered={questionResults.totalAnswered}
          totalPlayers={questionResults.totalPlayers}
        />
      ) : null}

      <div className="flex flex-col items-center gap-2">
        <Button size="lg" onClick={emitAdvance} className="px-10">
          {isLast ? 'Show Final Results' : 'Next Question'}
        </Button>
        {autoAdvance && (
          <p className="text-fg-muted text-base tabular-nums">
            Auto-advancing in {countdown}s
          </p>
        )}
      </div>
    </div>
  );
}
