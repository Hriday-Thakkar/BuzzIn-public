import { useEffect } from 'react';
import { useGame } from './GameLayout';
import { Button } from '../../components/ui/button';
import { TimerBar } from '../../components/ui/TimerBar';
import { ImageSpots } from '../../components/ImageSpots';
import { ImageThumb } from '../../components/ImageThumb';

export default function QuestionPage() {
  const { currentQuestion, answeredCount, playerCount, allAnswered, answerPhaseEnded, questionLocked, lockedTimerSeconds, autoAdvance, emitAdvance, emitLockQuestion } = useGame();

  useEffect(() => {
    if (!autoAdvance || !answerPhaseEnded) return;
    const id = setTimeout(emitAdvance, 1500);
    return () => clearTimeout(id);
  }, [autoAdvance, answerPhaseEnded, emitAdvance]);

  if (!currentQuestion) {
    return (
      <div className="min-h-screen flex items-center justify-center">
        <p className="text-fg-muted">Loading question…</p>
      </div>
    );
  }

  const typeLabel: Record<string, string> = {
    multiple_choice: 'Multiple Choice',
    true_false: 'True / False',
    fill_in_the_blank: 'Fill in the Blank',
    multi_select: 'Multi-Select',
    image_labeling: 'Image Labeling',
    numeric_estimate: 'Numeric Estimate',
  };

  function editDistanceLabel(d: number): string {
    if (d === 0) return 'Exact spelling required';
    if (d === 1) return 'Up to 1 typo allowed';
    return `Up to ${d} typos allowed`;
  }

  const remainingSeconds = questionLocked && lockedTimerSeconds !== null
    ? lockedTimerSeconds
    : currentQuestion.startedAt
      ? Math.max(0, currentQuestion.timeLimitSeconds - (Date.now() - new Date(currentQuestion.startedAt).getTime()) / 1000)
      : currentQuestion.timeLimitSeconds;

  return (
    <div className="min-h-screen flex flex-col items-center justify-center p-8 gap-8">
      <div className="flex items-center gap-3 text-base uppercase tracking-wider">
        <span className="text-fg-muted">
          Question {currentQuestion.questionNumber} of {currentQuestion.totalQuestions}
        </span>
        <span className="text-fg-muted">·</span>
        <span className="text-fg-muted">{typeLabel[currentQuestion.type] ?? currentQuestion.type}</span>
        <span className="text-fg-muted">·</span>
        <span className={currentQuestion.gradingType === 'COMPLETENESS' ? 'text-warning-text' : 'text-accent-text'}>
          {currentQuestion.gradingType === 'COMPLETENESS' ? 'Participation' : 'Accuracy'}
        </span>
        {currentQuestion.type === 'fill_in_the_blank' && currentQuestion.gradingType === 'ACCURACY' && (
          <>
            <span className="text-fg-muted">·</span>
            <span className="text-fg-muted normal-case">
              {editDistanceLabel(currentQuestion.editDistance ?? 0)}
            </span>
          </>
        )}
      </div>

      <div className="w-full max-w-3xl">
        <TimerBar
          key={currentQuestion.questionId}
          totalSeconds={currentQuestion.timeLimitSeconds}
          initialSeconds={remainingSeconds}
          paused={questionLocked}
        />
      </div>

      {/* T8: the prompt image, above the prompt and hidden with it while locked. Players
          never see the prompt, so this is the only place it shows during play. */}
      {!questionLocked && currentQuestion.config.prompt_image_id && (
        <ImageThumb
          eager
          id={currentQuestion.config.prompt_image_id}
          alt={currentQuestion.config.prompt_image_alt ?? ''}
          className="max-h-[45vh] max-w-full w-auto object-contain rounded-xl"
        />
      )}

      {!questionLocked && (
        <h2 className="text-4xl font-bold text-fg text-center max-w-3xl leading-tight">
          {currentQuestion.prompt}
        </h2>
      )}

      {/* image_labeling: the diagram and its numbered spots, never the labels. */}
      {!questionLocked && currentQuestion.type === 'image_labeling' && (
        <ImageSpots
          imageId={currentQuestion.config.canvas_image_id}
          alt={currentQuestion.config.canvas_image_alt}
          spots={currentQuestion.config.spots ?? []}
        />
      )}

      {currentQuestion.type === 'numeric_estimate' &&
        currentQuestion.minText != null &&
        currentQuestion.maxText != null && (
          <p className="text-fg-secondary text-2xl">
            Guess a number from{' '}
            <span className="font-semibold text-fg">{currentQuestion.minText}</span> to{' '}
            <span className="font-semibold text-fg">{currentQuestion.maxText}</span>
            {currentQuestion.config.unit ? ` ${currentQuestion.config.unit}` : ''}
          </p>
        )}

      <div className="text-fg-secondary text-xl">
        {answeredCount} / {playerCount} answered
        {allAnswered && <span className="ml-3 text-success-text font-semibold">All answered!</span>}
        {questionLocked && <span className="ml-3 text-warning-text font-semibold">· Answers locked</span>}
      </div>

      <div className="flex gap-4">
        <Button
          size="lg"
          variant="outline"
          onClick={emitLockQuestion}
          className={`px-10 ${questionLocked ? 'border-warning-border text-warning-text hover:bg-warning/10' : ''}`}
        >
          {questionLocked ? 'Unlock Question' : 'Lock Question'}
        </Button>
        <Button size="lg" onClick={emitAdvance} className="px-10">
          Show Results
        </Button>
      </div>
    </div>
  );
}
