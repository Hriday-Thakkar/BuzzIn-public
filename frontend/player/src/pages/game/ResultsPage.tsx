import { useGame } from './GameLayout';
import { ImageLabelingBoard } from '../../components/ImageLabelingBoard';
import { countRight, labelText, verdict } from '../../lib/imageLabeling';
import type { Placements } from '../../types/game';
import { OptionThumbs } from '../../components/QuestionImage';

import { TIER_LABEL, describeNumeric, tierFor, type Tier } from '../../lib/numeric';

const TIER_COLOR: Record<Tier, string> = {
  spot: 'text-success-text',
  close: 'text-warning-text',
  miss: 'text-danger-text',
  recorded: 'text-accent-text',
};

function describeAnswer(
  lastAnswerData: Record<string, unknown> | null,
  type: string,
  options: string[] | undefined,
): string | null {
  if (!lastAnswerData) return null;
  if (type === 'multiple_choice') {
    const idx = lastAnswerData.selectedIndex;
    if (typeof idx === 'number' && options && options[idx] !== undefined) {
      return `${String.fromCharCode(65 + idx)} — ${options[idx]}`;
    }
  }
  if (type === 'true_false') {
    return lastAnswerData.selectedValue ? 'True' : 'False';
  }
  if (type === 'fill_in_the_blank') {
    return typeof lastAnswerData.text === 'string' ? lastAnswerData.text : null;
  }
  if (type === 'multi_select') {
    const indices = lastAnswerData.selectedIndices;
    if (Array.isArray(indices) && indices.length > 0 && options) {
      return indices.map((i: number) => `${String.fromCharCode(65 + i)} — ${options[i]}`).join(', ');
    }
  }
  return null;
}

/** The option indices this player chose, for their image thumbnails (T8). */
function chosenIndices(lastAnswerData: Record<string, unknown> | null): number[] {
  if (!lastAnswerData) return [];
  if (typeof lastAnswerData.selectedIndex === 'number') return [lastAnswerData.selectedIndex];
  if (Array.isArray(lastAnswerData.selectedIndices)) return lastAnswerData.selectedIndices as number[];
  return [];
}

export default function ResultsPage() {
  const { questionResults, currentQuestion, lastAnswerData } = useGame();

  if (!questionResults) {
    return (
      <div className="min-h-screen flex items-center justify-center">
        <p className="text-fg-muted">Loading results…</p>
      </div>
    );
  }

  const { answerReveal, yourPoints, yourScore, yourRank, playerCount } = questionResults;

  if (currentQuestion?.type === 'image_labeling') {
    // The board the server scored (it survives a reload), else the last one sent.
    const board: Placements =
      questionResults.yourAnswer?.placements ??
      ((lastAnswerData?.placements as Placements | undefined) ?? {});
    const correct: Placements = 'correct' in answerReveal && answerReveal.correct ? answerReveal.correct : {};
    const spots = currentQuestion.config.spots ?? [];
    const k = countRight(correct, board);
    const v = verdict(k, spots.length);
    const completeness = answerReveal.type === 'completeness';
    const toneClass = v.tone === 'right' ? 'text-success-text' : v.tone === 'partial' ? 'text-warning-text' : 'text-danger-text';
    return (
      <div className="min-h-screen flex flex-col items-center p-6 gap-4 text-center">
        {completeness ? (
          <p className="text-accent-text text-4xl font-black">Answer recorded!</p>
        ) : (
          <p className={`${toneClass} text-4xl font-black`}>{v.text}</p>
        )}
        <div className="w-full max-w-md">
          <ImageLabelingBoard mode="review" question={currentQuestion} placements={board} correct={completeness ? undefined : correct} />
        </div>
        {!completeness && (
          <ul className="text-sm text-fg-secondary space-y-1">
            {spots.map((spot, i) =>
              board[spot.id] === correct[spot.id] ? null : (
                <li key={spot.id}>
                  Spot {i + 1}: <span className="text-success-text font-semibold">{labelText(currentQuestion.config, correct[spot.id])}</span>
                  {board[spot.id] ? <span className="text-fg-muted"> (you placed {labelText(currentQuestion.config, board[spot.id])})</span> : null}
                </li>
              ),
            )}
          </ul>
        )}
        <p className="text-fg text-3xl font-bold">+{yourPoints.toLocaleString()} pts</p>
        <div className="space-y-1">
          <p className="text-fg-secondary text-lg">
            Total: <span className="font-bold text-fg">{yourScore.toLocaleString()}</span> pts
          </p>
          <p className="text-fg-muted text-base">
            Rank <span className="font-bold text-fg">#{yourRank}</span> of {playerCount}
          </p>
        </div>
        <p className="text-fg-muted text-sm mt-2">Waiting for next question…</p>
      </div>
    );
  }
  const answeredLabel = describeAnswer(
    lastAnswerData,
    currentQuestion?.type ?? '',
    currentQuestion?.config.options,
  );
  const isCompleteness = answerReveal.type === 'completeness';
  const isFitb = answerReveal.type === 'fill_in_the_blank';
  const isCorrect = !isCompleteness && yourPoints > 0;

  // numeric_estimate has its own wording: a near miss is not "Correct!". The generic
  // "points > 0 means Correct!" rule is left alone for every other type. Under COMPLETENESS
  // the usual "Answer recorded!" still shows.
  const isNumeric =
    answerReveal.type === 'numeric_estimate' || questionResults.yourAnswerText !== undefined;
  const numericReveal = answerReveal.type === 'numeric_estimate' ? answerReveal : null;
  const tier = tierFor(yourPoints, currentQuestion?.pointsValue);
  const unit = currentQuestion?.config.unit;
  const numericGuess = describeNumeric(questionResults.yourAnswerText, unit);
  const numericAnswer = describeNumeric(numericReveal?.targetText, unit);

  const fitbAccepted: string[] =
    isFitb && 'acceptedAnswers' in answerReveal ? answerReveal.acceptedAnswers : [];

  return (
    <div className="min-h-screen flex flex-col items-center justify-center p-6 gap-5 text-center">

      {/* Correct / Wrong / Recorded */}
      {isCompleteness ? (
        <p className="text-accent-text text-4xl font-black">Answer recorded!</p>
      ) : numericReveal ? (
        <p className={`${TIER_COLOR[tier]} text-4xl font-black`}>{TIER_LABEL[tier]}</p>
      ) : isCorrect ? (
        <p className="text-success-text text-4xl font-black">Correct!</p>
      ) : (
        <p className="text-danger-text text-4xl font-black">Incorrect</p>
      )}

      {/* numeric_estimate: the stored guess (from the server, so it survives a reload) and the answer */}
      {isNumeric && numericGuess && (
        <p className="text-fg-muted text-base">
          You said: <span className="text-fg font-semibold">{numericGuess}</span>
        </p>
      )}
      {numericAnswer && (
        <p className="text-fg-muted text-base">
          Answer: <span className="text-success-text font-semibold">{numericAnswer}</span>
        </p>
      )}

      {/* What the player answered */}
      {answeredLabel && (
        <p className="text-fg-muted text-base">
          You answered:{' '}
          <OptionThumbs imageIds={currentQuestion?.config.option_image_ids} indices={chosenIndices(lastAnswerData)} />{' '}
          <span className="text-fg font-semibold">{answeredLabel}</span>
        </p>
      )}

      {/* Correct answer for FITB ACCURACY */}
      {isFitb && fitbAccepted.length > 0 && (
        <p className="text-fg-muted text-base">
          Correct: <span className="text-success-text font-semibold">{fitbAccepted.join(' / ')}</span>
        </p>
      )}

      {/* Points for this question */}
      <p className="text-fg text-3xl font-bold">
        +{yourPoints.toLocaleString()} pts
      </p>

      {/* Running total and rank */}
      <div className="mt-2 space-y-1">
        <p className="text-fg-secondary text-lg">
          Total: <span className="font-bold text-fg">{yourScore.toLocaleString()}</span> pts
        </p>
        <p className="text-fg-muted text-base">
          Rank <span className="font-bold text-fg">#{yourRank}</span> of {playerCount}
        </p>
      </div>

      <p className="text-fg-muted text-sm mt-4">Waiting for next question…</p>
    </div>
  );
}
