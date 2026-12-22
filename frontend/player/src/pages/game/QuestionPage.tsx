import { useEffect, useRef, useState, useCallback } from 'react';
import { useGame } from './GameLayout';
import { TimerBar } from '../../components/ui/TimerBar';
import { ImageLabelingBoard } from '../../components/ImageLabelingBoard';
import { parseNumeric } from '../../lib/numeric';
import { QuestionImage } from '../../components/QuestionImage';

// Answer tiles (T9): the choice-n tokens, each of which passes AA with text-on-accent in both themes.
const OPTION_COLORS = [
  'bg-choice-1 hover:brightness-90 border-choice-1',
  'bg-choice-2 hover:brightness-90 border-choice-2',
  'bg-choice-3 hover:brightness-90 border-choice-3',
  'bg-choice-4 hover:brightness-90 border-choice-4',
  'bg-choice-5 hover:brightness-90 border-choice-5',
  'bg-choice-6 hover:brightness-90 border-choice-6',
  'bg-choice-7 hover:brightness-90 border-choice-7',
  'bg-choice-8 hover:brightness-90 border-choice-8',
];

function optionLabel(i: number): string {
  return String.fromCharCode(65 + i); // A, B, C, … Z
}

/**
 * The picture area of an option tile (T8). alt="" on purpose: the tile's caption
 * (letter and text) already says what the option is, and repeating it in alt would
 * make screen readers read it twice. An option without an image gets an empty
 * area of the same size, so the grid stays even.
 */
function OptionTileImage({ id }: { id: string | null | undefined }) {
  return id ? (
    <QuestionImage id={id} alt="" className="w-full aspect-[4/3] object-contain bg-overlay/20" />
  ) : (
    <div className="w-full aspect-[4/3] bg-overlay/20" />
  );
}

export default function QuestionPage() {
  const { currentQuestion, questionLocked, lockedRemainingSeconds, emitAnswer, emitPlacements } = useGame();
  const startTimeRef = useRef(Date.now());
  const [submitted, setSubmitted] = useState(false);
  const [inputValue, setInputValue] = useState('');
  const [selectedIndices, setSelectedIndices] = useState<Set<number>>(new Set());

  // This page does not remount between questions (navigating to the route you are already on
  // keeps it mounted), so everything held per question is reset here when the question
  // changes. Before this, `submitted`, the typed text and the selection leaked from the
  // previous question whenever a new_question arrived while the player was still on /question.
  const questionId = currentQuestion?.questionId;
  useEffect(() => {
    setSubmitted(false);
    setInputValue('');
    setSelectedIndices(new Set());
    startTimeRef.current = Date.now();
  }, [questionId]);

  const toggleIndex = useCallback((i: number) => {
    if (submitted || questionLocked) return;
    setSelectedIndices(prev => {
      const next = new Set(prev);
      if (next.has(i)) next.delete(i); else next.add(i);
      return next;
    });
  }, [submitted, questionLocked]);

  if (!currentQuestion) {
    return (
      <div className="min-h-screen flex items-center justify-center">
        <p className="text-fg-muted">Loading question…</p>
      </div>
    );
  }

  function submit(answerData: Record<string, unknown>) {
    if (submitted) return;
    setSubmitted(true);
    emitAnswer(currentQuestion!.questionId, answerData, Date.now() - startTimeRef.current);
  }

  const questionLabel = (
    <p className="text-fg-muted text-sm text-center tracking-wide uppercase mb-1">
      Question {currentQuestion.questionNumber} of {currentQuestion.totalQuestions}
    </p>
  );

  const lockedMsg = (
    <p className="text-center text-warning-text text-sm mt-4 font-semibold">
      Answers locked — waiting for results…
    </p>
  );

  // T8: when any option has an image, every option of the question is a tile in a
  // two-column grid; with none, the original full-width buttons are unchanged.
  const optionImageIds = currentQuestion.config.option_image_ids ?? [];
  const optionTiles = optionImageIds.some(Boolean);

  if (currentQuestion.type === 'multiple_choice') {
    const options = currentQuestion.config.options ?? [];
    return (
      <div className="py-6 px-4 flex flex-col gap-3">
        <div className="pb-2">
          {questionLabel}
          <TimerBar key={currentQuestion.questionId} totalSeconds={currentQuestion.timeLimitSeconds} paused={questionLocked} />
        </div>
        {optionTiles ? (
          <div className="grid grid-cols-2 gap-3">
            {options.map((opt, i) => (
              <button
                key={i}
                disabled={submitted || questionLocked}
                onClick={() => submit({ selectedIndex: i })}
                aria-label={`${optionLabel(i)}: ${opt}`}
                className={`flex flex-col overflow-hidden rounded-2xl text-left text-on-accent font-semibold border-2 transition-all
                  ${submitted || questionLocked ? 'saturate-[.35] cursor-not-allowed' : 'active:scale-95'}
                  ${OPTION_COLORS[i % OPTION_COLORS.length]}`}
              >
                <OptionTileImage id={optionImageIds[i]} />
                <span className="flex items-center gap-2 px-3 py-2">
                  <span className="text-xl font-black shrink-0">{optionLabel(i)}</span>
                  <span className="text-base leading-tight">{opt}</span>
                </span>
              </button>
            ))}
          </div>
        ) : options.map((opt, i) => (
          <button
            key={i}
            disabled={submitted || questionLocked}
            onClick={() => submit({ selectedIndex: i })}
            aria-label={`${optionLabel(i)}: ${opt}`}
            className={`w-full flex items-center gap-4 rounded-2xl px-5 py-4 text-left text-on-accent font-semibold text-lg border-2 transition-all
              ${submitted || questionLocked ? 'saturate-[.35] cursor-not-allowed' : 'active:scale-95'}
              ${OPTION_COLORS[i % OPTION_COLORS.length]}`}
          >
            <span className="text-2xl font-black w-8 shrink-0">{optionLabel(i)}</span>
            <span>{opt}</span>
          </button>
        ))}
        {submitted && <p className="text-center text-fg-muted text-sm mt-4">Answer submitted — waiting for results…</p>}
        {!submitted && questionLocked && lockedMsg}
      </div>
    );
  }

  if (currentQuestion.type === 'true_false') {
    return (
      <div className="min-h-screen flex flex-col justify-center p-4 gap-4">
        {questionLabel}
        <TimerBar key={currentQuestion.questionId} totalSeconds={currentQuestion.timeLimitSeconds} paused={questionLocked} />
        <button
          disabled={submitted || questionLocked}
          onClick={() => submit({ selectedValue: true })}
          className={`w-full rounded-2xl py-8 text-on-success font-black text-3xl border-2 border-success-border transition-all
            ${submitted || questionLocked ? 'saturate-[.35] cursor-not-allowed bg-success' : 'bg-success hover:brightness-90 active:scale-95'}`}
        >
          True
        </button>
        <button
          disabled={submitted || questionLocked}
          onClick={() => submit({ selectedValue: false })}
          className={`w-full rounded-2xl py-8 text-on-danger font-black text-3xl border-2 border-danger-border transition-all
            ${submitted || questionLocked ? 'saturate-[.35] cursor-not-allowed bg-danger' : 'bg-danger hover:bg-danger-hover active:scale-95'}`}
        >
          False
        </button>
        {submitted && <p className="text-center text-fg-muted text-sm mt-2">Answer submitted — waiting for results…</p>}
        {!submitted && questionLocked && lockedMsg}
      </div>
    );
  }

  if (currentQuestion.type === 'fill_in_the_blank') {
    const maxLength = currentQuestion.config.maxLength ?? 100;
    return (
      <div className="min-h-screen flex flex-col justify-center p-4 gap-5">
        {questionLabel}
        <TimerBar key={currentQuestion.questionId} totalSeconds={currentQuestion.timeLimitSeconds} paused={questionLocked} />

        {submitted ? (
          <div className="flex flex-col items-center gap-3">
            <div className="text-5xl">🔒</div>
            <p className="text-fg text-xl font-bold">Answer locked in!</p>
            <p className="text-fg-muted text-base italic">"{inputValue.trim()}"</p>
            <p className="text-fg-muted text-sm mt-2">Waiting for results…</p>
          </div>
        ) : questionLocked ? (
          <div className="flex flex-col items-center gap-3 mt-4">
            {lockedMsg}
          </div>
        ) : (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              const trimmed = inputValue.trim();
              if (trimmed) submit({ text: trimmed });
            }}
            className="flex flex-col gap-4"
          >
            <input
              type="text"
              maxLength={maxLength}
              value={inputValue}
              onChange={(e) => setInputValue(e.target.value)}
              placeholder="Type your answer…"
              autoFocus
              className="w-full rounded-xl px-4 py-4 text-fg text-xl bg-surface border-2 border-line-strong placeholder:text-fg-muted focus:outline-none focus:ring-2 focus:ring-focus"
            />
            <button
              type="submit"
              disabled={!inputValue.trim()}
              className="w-full rounded-2xl py-5 text-on-accent font-black text-2xl bg-accent hover:bg-accent-hover active:scale-95 transition-all disabled:opacity-40 disabled:cursor-not-allowed"
            >
              Submit
            </button>
          </form>
        )}
      </div>
    );
  }

  if (currentQuestion.type === 'multi_select') {
    const options = currentQuestion.config.options ?? [];
    return (
      <div className="py-6 px-4 flex flex-col gap-3">
        <div className="pb-2">
          {questionLabel}
          <TimerBar key={currentQuestion.questionId} totalSeconds={currentQuestion.timeLimitSeconds} paused={questionLocked} />
        </div>
        <p id="multi-select-hint" className="text-center text-fg-muted text-sm">Select all that apply</p>
        {optionTiles && (
          <div className="grid grid-cols-2 gap-3">
            {options.map((opt, i) => {
              const isSelected = selectedIndices.has(i);
              return (
                <button
                  key={i}
                  disabled={submitted || questionLocked}
                  onClick={() => toggleIndex(i)}
                  aria-label={`${optionLabel(i)}: ${opt}`}
                  aria-pressed={isSelected}
                  aria-describedby="multi-select-hint"
                  className={`flex flex-col overflow-hidden rounded-2xl text-left font-semibold border-2 transition-all
                    ${submitted || questionLocked ? `cursor-not-allowed ${isSelected ? 'saturate-[.35]' : 'opacity-50'}` : 'active:scale-95'}
                    ${isSelected ? 'bg-accent border-accent-border text-on-accent' : 'bg-raised border-line-strong text-fg'}`}
                >
                  <OptionTileImage id={optionImageIds[i]} />
                  <span className="flex items-center gap-2 px-3 py-2">
                    <span className={`text-base font-black w-7 h-7 shrink-0 flex items-center justify-center rounded-md border-2
                      ${isSelected ? 'border-paper bg-paper text-accent' : 'border-line-strong text-fg-muted'}`}>
                      {isSelected ? <span aria-hidden="true">✓</span> : optionLabel(i)}
                    </span>
                    <span className="text-base leading-tight">{opt}</span>
                  </span>
                </button>
              );
            })}
          </div>
        )}
        {!optionTiles && options.map((opt, i) => {
          const isSelected = selectedIndices.has(i);
          return (
            <button
              key={i}
              disabled={submitted || questionLocked}
              onClick={() => toggleIndex(i)}
              aria-label={`${optionLabel(i)}: ${opt}`}
              aria-pressed={isSelected}
              aria-describedby="multi-select-hint"
              className={`w-full flex items-center gap-4 rounded-2xl px-5 py-4 text-left font-semibold text-lg border-2 transition-all
                ${submitted || questionLocked ? `cursor-not-allowed ${isSelected ? 'saturate-[.35]' : 'opacity-50'}` : 'active:scale-95'}
                ${isSelected
                  ? 'bg-accent border-accent-border text-on-accent'
                  : 'bg-raised border-line-strong text-fg hover:bg-accent-soft'
                }`}
            >
              <span className={`text-xl font-black w-8 shrink-0 flex items-center justify-center rounded-md border-2 transition-colors
                ${isSelected ? 'border-paper bg-paper text-accent' : 'border-line-strong text-fg-muted'}`}>
                {isSelected ? <span aria-hidden="true">✓</span> : optionLabel(i)}
              </span>
              <span>{opt}</span>
            </button>
          );
        })}
        {!submitted && !questionLocked && (
          <button
            disabled={selectedIndices.size === 0}
            onClick={() => submit({ selectedIndices: Array.from(selectedIndices) })}
            className="w-full rounded-2xl py-5 text-on-accent font-black text-2xl bg-accent hover:bg-accent-hover active:scale-95 transition-all disabled:opacity-40 disabled:cursor-not-allowed mt-2"
          >
            Submit ({selectedIndices.size} selected)
          </button>
        )}
        {submitted && <p className="text-center text-fg-muted text-sm mt-4">Answer submitted — waiting for results…</p>}
        {!submitted && questionLocked && lockedMsg}
      </div>
    );
  }

  if (currentQuestion.type === 'image_labeling') {
    // The board on the device is the answer: every change is synced as a draft and
    // scored at results; "I'm done" scores it now. key: a new question always
    // starts a fresh board, even though this page stays mounted.
    return (
      <div className="py-6 px-4 flex flex-col gap-3">
        <div className="pb-1">
          {questionLabel}
          <TimerBar key={currentQuestion.questionId} totalSeconds={currentQuestion.timeLimitSeconds} paused={questionLocked} />
        </div>
        <ImageLabelingBoard
          key={currentQuestion.questionId}
          mode="play"
          question={currentQuestion}
          locked={questionLocked}
          lockedRemainingSeconds={lockedRemainingSeconds}
          done={submitted}
          onChange={(placements) => emitPlacements(currentQuestion.questionId, placements)}
          onDone={(placements) => submit({ placements })}
        />
      </div>
    );
  }

  if (currentQuestion.type === 'numeric_estimate') {
    const { min, max, unit } = currentQuestion.config;
    const minText = currentQuestion.minText ?? (min === undefined ? '' : String(min));
    const maxText = currentQuestion.maxText ?? (max === undefined ? '' : String(max));
    const unitText = unit ? ` ${unit}` : '';
    const parsed = parseNumeric(inputValue);
    const inRange =
      typeof parsed === 'number' &&
      (min === undefined || parsed >= min) &&
      (max === undefined || parsed <= max);
    // Say what is wrong, but only once something has been typed.
    const problem =
      inputValue.trim() === ''
        ? ''
        : parsed === 'ambiguous'
        ? 'Use a dot for decimals, for example 1.5'
        : parsed === null
        ? 'Enter a number'
        : !inRange
        ? `Enter a number between ${minText} and ${maxText}${unitText}`
        : '';
    // The iOS decimal keypad has no minus key, so a range that goes below zero needs the
    // full keyboard.
    const needsMinus = min !== undefined && min < 0;

    return (
      <div className="min-h-screen flex flex-col justify-center p-4 gap-5">
        {questionLabel}
        <TimerBar key={currentQuestion.questionId} totalSeconds={currentQuestion.timeLimitSeconds} paused={questionLocked} />

        {submitted ? (
          <div className="flex flex-col items-center gap-3">
            <div className="text-5xl">🔒</div>
            <p className="text-fg text-xl font-bold">Answer locked in!</p>
            <p className="text-fg-muted text-base italic">
              {inputValue.trim()}{unitText}
            </p>
            <p className="text-fg-muted text-sm mt-2">Waiting for results…</p>
          </div>
        ) : questionLocked ? (
          <div className="flex flex-col items-center gap-3 mt-4">
            {lockedMsg}
          </div>
        ) : (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (inRange) submit({ value: parsed });
            }}
            className="flex flex-col gap-4"
          >
            <p className="text-center text-fg-secondary text-lg">
              Between <span className="font-bold text-fg">{minText}</span> and{' '}
              <span className="font-bold text-fg">{maxText}</span>
              {unitText}
            </p>
            <input
              type="text"
              {...(needsMinus ? {} : { inputMode: 'decimal' as const })}
              autoComplete="off"
              value={inputValue}
              onChange={(e) => setInputValue(e.target.value)}
              placeholder="Your guess…"
              aria-label={`Your guess${unitText}`}
              aria-invalid={problem !== ''}
              aria-describedby="numeric-problem"
              autoFocus
              className="w-full rounded-xl px-4 py-4 text-fg text-xl bg-surface border-2 border-line-strong placeholder:text-fg-muted focus:outline-none focus:ring-2 focus:ring-focus"
            />
            <p id="numeric-problem" role="status" className="text-warning-text text-sm text-center min-h-5">
              {problem}
            </p>
            <button
              type="submit"
              disabled={!inRange}
              className="w-full rounded-2xl py-5 text-on-accent font-black text-2xl bg-accent hover:bg-accent-hover active:scale-95 transition-all disabled:opacity-40 disabled:cursor-not-allowed"
            >
              Submit
            </button>
          </form>
        )}
      </div>
    );
  }

  return (
    <div className="min-h-screen flex items-center justify-center p-6">
      <p className="text-fg-muted">Unsupported question type.</p>
    </div>
  );
}
