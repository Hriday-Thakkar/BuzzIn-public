import { useNavigate } from 'react-router-dom';
import { useGame } from './GameLayout';
import { Button } from '../../components/ui/button';
import { countRight, describeBoard, verdict } from '../../lib/imageLabeling';
import { TIER_LABEL, describeNumeric, tierFor } from '../../lib/numeric';
import type { PlayerAnswer, PlayerAnswerReveal, QuestionConfig, QuestionSummaryItem } from '../../types/game';
import { OptionThumbs, QuestionImage } from '../../components/QuestionImage';

/** Option indices for thumbnails (T8): what the player chose, and what was correct. */
function answerIndices(playerAnswer: PlayerAnswer | null): number[] {
  if (typeof playerAnswer?.selectedIndex === 'number') return [playerAnswer.selectedIndex];
  return playerAnswer?.selectedIndices ?? [];
}

function correctIndices(answerReveal: PlayerAnswerReveal): number[] {
  if (answerReveal.type === 'multiple_choice') return answerReveal.correctIndices;
  if (answerReveal.type === 'multi_select') {
    return answerReveal.answerPoints.flatMap((p, i) => (p > 0 ? [i] : []));
  }
  return [];
}

function describePlayerAnswer(
  playerAnswer: PlayerAnswer | null,
  type: string,
  config: QuestionConfig,
): string {
  const options = config.options;
  if (!playerAnswer) return 'No answer';
  if (type === 'image_labeling') {
    return describeBoard(config, playerAnswer.placements);
  }
  if (type === 'multiple_choice') {
    const idx = playerAnswer.selectedIndex;
    if (typeof idx === 'number' && options && options[idx] !== undefined) {
      return `${String.fromCharCode(65 + idx)} — ${options[idx]}`;
    }
    return '?';
  }
  if (type === 'true_false') {
    return playerAnswer.selectedValue ? 'True' : 'False';
  }
  if (type === 'fill_in_the_blank') {
    return typeof playerAnswer.text === 'string' ? playerAnswer.text : '—';
  }
  if (type === 'multi_select') {
    const indices = playerAnswer.selectedIndices;
    if (!indices || indices.length === 0) return 'No selection';
    if (options) return indices.map(i => `${String.fromCharCode(65 + i)} — ${options[i]}`).join(', ');
    return indices.map(i => String.fromCharCode(65 + i)).join(', ');
  }
  return '—';
}

function describeCorrectAnswer(
  answerReveal: PlayerAnswerReveal,
  config: QuestionConfig,
): string {
  const options = config.options;
  if (answerReveal.type === 'image_labeling') {
    return describeBoard(config, answerReveal.correct);
  }
  if (answerReveal.type === 'multiple_choice') {
    const indices = answerReveal.correctIndices;
    if (options) {
      return indices.map(i => `${String.fromCharCode(65 + i)} — ${options[i]}`).join(', ');
    }
    return indices.map(i => String.fromCharCode(65 + i)).join(', ');
  }
  if (answerReveal.type === 'true_false') {
    return answerReveal.correctValue ? 'True' : 'False';
  }
  if (answerReveal.type === 'fill_in_the_blank') {
    const label = answerReveal.acceptedAnswers.join(' / ');
    return answerReveal.editDistance > 0 ? `${label} (±${answerReveal.editDistance})` : label;
  }
  if (answerReveal.type === 'multi_select') {
    const correct = answerReveal.answerPoints
      .map((p, i) => ({ p, i }))
      .filter(({ p }) => p > 0)
      .map(({ i }) => options ? `${String.fromCharCode(65 + i)} — ${options[i]}` : String.fromCharCode(65 + i));
    return correct.join(', ');
  }
  return '';
}

function QuestionRow({ item, index }: { item: QuestionSummaryItem; index: number }) {
  const isCompleteness = item.answerReveal.type === 'completeness';
  const noAnswer = !item.playerAnswer;
  // image_labeling: the verdict comes from k (right spots), not from points.
  const labeling = item.type === 'image_labeling' && item.answerReveal.type === 'image_labeling'
    ? (() => {
        const correct = item.answerReveal.correct;
        const k = countRight(correct, item.playerAnswer?.placements);
        return verdict(k, Object.keys(correct).length);
      })()
    : null;
  const isCorrect = !isCompleteness && !noAnswer && (labeling ? labeling.tone === 'right' : item.pointsAwarded > 0);
  const showCorrectAnswer = !isCompleteness && !isCorrect;

  // numeric_estimate: the guess and the answer are server-built text, and a near miss is
  // "Close", not a tick. The target is always shown, including for a correct guess.
  const numeric = item.answerReveal.type === 'numeric_estimate' ? item.answerReveal : null;
  const numericTier = numeric ? tierFor(item.pointsAwarded, item.maxPoints) : null;
  const numericAnswer = describeNumeric(numeric?.targetText, item.config.unit);

  const playerAnswerLabel =
    item.type === 'numeric_estimate'
      ? noAnswer
        ? 'No answer'
        : describeNumeric(item.playerAnswerText, item.config.unit) ?? '—'
      : describePlayerAnswer(item.playerAnswer, item.type, item.config);
  const correctAnswerLabel = !isCompleteness
    ? describeCorrectAnswer(item.answerReveal, item.config)
    : '';

  return (
    <div className="bg-surface/60 rounded-xl p-4 border border-line/50">
      <p className="text-fg-muted text-xs uppercase tracking-wider mb-1">Q{index + 1}</p>
      <div className="flex items-start gap-3 mb-3">
        {item.config.prompt_image_id && (
          <QuestionImage
            id={item.config.prompt_image_id}
            alt={item.config.prompt_image_alt ?? ''}
            className="w-10 h-10 object-cover rounded shrink-0"
          />
        )}
        <p className="text-fg text-sm font-medium leading-snug">{item.prompt}</p>
      </div>

      <div className="flex items-start justify-between gap-3">
        <div className="flex-1 min-w-0">
          <p className="text-fg-muted text-xs mb-0.5">Your answer</p>
          <div className="flex items-center gap-2">
            {noAnswer ? (
              <span className="text-fg-muted text-base">—</span>
            ) : isCompleteness ? (
              <span className="text-accent-text text-base">●</span>
            ) : numericTier === 'spot' ? (
              <span className="text-success-text text-base">✓</span>
            ) : numericTier === 'close' ? (
              <span className="text-warning-text text-base">~</span>
            ) : numericTier === 'recorded' ? (
              <span className="text-accent-text text-base">●</span>
            ) : isCorrect && !numeric ? (
              <span className="text-success-text text-base">✓</span>
            ) : (
              <span className="text-danger-text text-base">✗</span>
            )}
            <OptionThumbs imageIds={item.config.option_image_ids} indices={answerIndices(item.playerAnswer)} />
            <span className={`text-sm font-semibold truncate ${
              noAnswer ? 'text-fg-muted' :
              isCompleteness ? 'text-accent-text' :
              numericTier === 'close' ? 'text-warning-text' :
              numericTier === 'recorded' ? 'text-accent-text' :
              isCorrect && numericTier !== 'miss' ? 'text-success-text' : 'text-danger-text'
            }`}>
              {playerAnswerLabel}
            </span>
            {numericTier && !noAnswer && (
              <span className="text-fg-muted text-xs shrink-0">{TIER_LABEL[numericTier]}</span>
            )}
          </div>
          {labeling && !noAnswer && labeling.tone === 'partial' && (
            <p className="text-warning-text text-xs mt-1">{labeling.text}</p>
          )}

          {numericAnswer && (
            <p className="text-fg-muted text-xs mt-1">
              Answer: <span className="text-success-text font-medium">{numericAnswer}</span>
            </p>
          )}

          {showCorrectAnswer && !numeric && correctAnswerLabel && (
            <p className="text-fg-muted text-xs mt-1">
              Correct:{' '}
              <OptionThumbs imageIds={item.config.option_image_ids} indices={correctIndices(item.answerReveal)} />{' '}
              <span className="text-success-text font-medium">{correctAnswerLabel}</span>
            </p>
          )}
        </div>

        <div className="text-right shrink-0">
          <p className={`text-sm font-bold ${
            item.pointsAwarded > 0 ? 'text-success-text' : 'text-fg-muted'
          }`}>
            +{item.pointsAwarded.toLocaleString()}
          </p>
          <p className="text-fg-muted text-xs">pts</p>
        </div>
      </div>
    </div>
  );
}

export default function GameOverPage() {
  const { gameOver } = useGame();
  const navigate = useNavigate();

  if (!gameOver) {
    return (
      <div className="min-h-screen flex items-center justify-center">
        <p className="text-fg-muted">Loading final results…</p>
      </div>
    );
  }

  const { yourFinalScore, yourFinalRank, playerCount, questionSummary } = gameOver;

  return (
    <div className="min-h-screen flex flex-col p-4 gap-5">
      <div className="text-center pt-4 pb-2">
        <h1 className="text-4xl font-black text-fg">Game Over!</h1>
        <div className="mt-3 flex items-baseline justify-center gap-3">
          <span className="text-5xl font-black text-accent-text">#{yourFinalRank}</span>
          <span className="text-fg-muted text-lg">of {playerCount}</span>
        </div>
        <p className="text-fg text-2xl font-bold mt-1">
          {yourFinalScore.toLocaleString()} pts
        </p>
      </div>

      <div className="flex flex-col gap-3 pb-4">
        <p className="text-fg-muted text-xs uppercase tracking-widest text-center">Question Recap</p>
        {questionSummary.map((item, i) => (
          <QuestionRow key={item.questionId} item={item} index={i} />
        ))}
      </div>

      <div className="pb-6 flex justify-center">
        <Button
          variant="outline"
          onClick={() => {
            localStorage.removeItem('token');
            navigate('/join');
          }}
        >
          Play Again
        </Button>
      </div>
    </div>
  );
}
