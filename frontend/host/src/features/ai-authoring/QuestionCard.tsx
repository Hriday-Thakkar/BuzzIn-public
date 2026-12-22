import { useState } from 'react';
import { Check, Pencil, RefreshCw, Trash2, Plus, X } from 'lucide-react';
import { Button } from '../../components/ui/button';
import { Input } from '../../components/ui/input';
import { cn } from '../../lib/utils';
import { describeAnswer, fromForm, isParticipation, toForm, validateQuestion } from './questionModel';
import type { EditForm } from './questionModel';
import { ConfidenceBadge, controlClass, Hint, Label, Pill } from './ui';
import { TYPE_LABELS } from './types';
import type { DraftQuestion } from './types';

interface Props {
  index: number;
  item: DraftQuestion;
  /** Some request is running, so every action on every card is disabled. */
  busy: boolean;
  /** This card's replacement is the request that is running. */
  regenerating: boolean;
  onChange: (item: DraftQuestion) => void;
  onDelete: () => void;
  onRegenerate: (feedback: string) => void;
}

export default function QuestionCard({
  index,
  item,
  busy,
  regenerating,
  onChange,
  onDelete,
  onRegenerate,
}: Props) {
  const q = item.question;
  const [mode, setMode] = useState<'view' | 'edit' | 'regen'>('view');
  const [form, setForm] = useState<EditForm>(() => toForm(q));
  const [errors, setErrors] = useState<string[]>([]);
  const [feedback, setFeedback] = useState('');
  const id = `q${item.key}`;
  const problems = validateQuestion(q);
  const accuracy = !isParticipation(q);
  const patch = (p: Partial<EditForm>) => setForm((f) => ({ ...f, ...p }));

  function startEdit() {
    setForm(toForm(q));
    setErrors([]);
    setMode('edit');
  }

  function apply() {
    const out = fromForm(q, form);
    if (!out.question) {
      setErrors(out.errors);
      return;
    }
    onChange({ ...item, question: out.question, edited: true });
    setMode('view');
  }

  function setOptionText(i: number, text: string) {
    patch({ options: form.options.map((o, j) => (j === i ? text : o)) });
  }
  function addOption() {
    if (form.options.length < 6) patch({ options: [...form.options, ''] });
  }
  function removeOption(i: number) {
    if (form.options.length <= 2) return;
    patch({
      options: form.options.filter((_, j) => j !== i),
      correct: form.correct.filter((c) => c !== i).map((c) => (c > i ? c - 1 : c)),
    });
  }
  function toggleCorrect(i: number) {
    if (q.type === 'multiple_choice') patch({ correct: [i] });
    else patch({ correct: form.correct.includes(i) ? form.correct.filter((c) => c !== i) : [...form.correct, i] });
  }

  const options = Array.isArray(q.config.options) ? (q.config.options as string[]) : [];
  const correctSet = new Set(toForm(q).correct);

  return (
    <li
      className={cn(
        'rounded-xl border bg-surface p-4 sm:p-5',
        problems.length ? 'border-danger-border' : 'border-line',
        regenerating && 'opacity-70',
      )}
      aria-busy={regenerating}
      aria-labelledby={`${id}-title`}
    >
      <div className="flex flex-wrap items-center gap-2 mb-2">
        <h3 id={`${id}-title`} className="text-sm font-semibold text-fg">
          Question {index + 1}
        </h3>
        <Pill>{TYPE_LABELS[q.type]}</Pill>
        <ConfidenceBadge confidence={item.meta.confidence} />
        {item.edited && <Pill>edited</Pill>}
        <span className="text-xs text-fg-secondary sm:ml-auto">
          {q.points_value} pts · {q.time_limit_seconds}s
        </span>
      </div>

      {regenerating && (
        <p role="status" className="text-sm text-fg-secondary mb-2">
          Writing a replacement…
        </p>
      )}

      {mode === 'edit' ? (
        <div className="space-y-4">
          <div>
            <Label htmlFor={`${id}-prompt`}>Question</Label>
            <textarea
              id={`${id}-prompt`}
              rows={3}
              className={cn(controlClass, 'resize-y')}
              value={form.prompt}
              onChange={(e) => patch({ prompt: e.target.value })}
            />
          </div>

          {(q.type === 'multiple_choice' || q.type === 'multi_select') && (
            <fieldset>
              <legend className="text-sm font-medium text-fg mb-1">
                Answer options{accuracy ? (q.type === 'multiple_choice' ? ' (pick the correct one)' : ' (tick all correct ones)') : ''}
              </legend>
              <div className="space-y-2">
                {form.options.map((opt, i) => (
                  <div key={i} className="flex items-center gap-2">
                    {accuracy && (
                      <input
                        type={q.type === 'multiple_choice' ? 'radio' : 'checkbox'}
                        name={`${id}-correct`}
                        className="h-4 w-4 shrink-0 accent-accent focus:outline-none focus-visible:ring-2 focus-visible:ring-focus"
                        checked={form.correct.includes(i)}
                        onChange={() => toggleCorrect(i)}
                        aria-label={`Option ${i + 1} is correct`}
                      />
                    )}
                    <Input
                      value={opt}
                      onChange={(e) => setOptionText(i, e.target.value)}
                      aria-label={`Option ${i + 1} text`}
                    />
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      disabled={form.options.length <= 2}
                      onClick={() => removeOption(i)}
                      aria-label={`Remove option ${i + 1}`}
                    >
                      <X size={14} aria-hidden="true" />
                    </Button>
                  </div>
                ))}
              </div>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="mt-2"
                disabled={form.options.length >= 6}
                onClick={addOption}
              >
                <Plus size={14} className="mr-1" aria-hidden="true" /> Add option
              </Button>
            </fieldset>
          )}

          {q.type === 'true_false' && accuracy && (
            <fieldset>
              <legend className="text-sm font-medium text-fg mb-1">Correct answer</legend>
              <div className="flex gap-4 text-sm text-fg">
                {[true, false].map((v) => (
                  <label key={String(v)} className="flex items-center gap-2">
                    <input
                      type="radio"
                      name={`${id}-tf`}
                      className="h-4 w-4 accent-accent"
                      checked={form.tf === v}
                      onChange={() => patch({ tf: v })}
                    />
                    {v ? 'True' : 'False'}
                  </label>
                ))}
              </div>
            </fieldset>
          )}

          {q.type === 'fill_in_the_blank' && accuracy && (
            <fieldset>
              <legend className="text-sm font-medium text-fg mb-1">Accepted answers</legend>
              <div className="space-y-2">
                {(form.accepted.length ? form.accepted : ['']).map((a, i) => (
                  <div key={i} className="flex items-center gap-2">
                    <Input
                      value={a}
                      aria-label={`Accepted answer ${i + 1}`}
                      onChange={(e) =>
                        patch({
                          accepted: (form.accepted.length ? form.accepted : ['']).map((x, j) =>
                            j === i ? e.target.value : x,
                          ),
                        })
                      }
                    />
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      disabled={form.accepted.length <= 1}
                      onClick={() => patch({ accepted: form.accepted.filter((_, j) => j !== i) })}
                      aria-label={`Remove accepted answer ${i + 1}`}
                    >
                      <X size={14} aria-hidden="true" />
                    </Button>
                  </div>
                ))}
              </div>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="mt-2"
                disabled={form.accepted.length >= 5}
                onClick={() => patch({ accepted: [...form.accepted, ''] })}
              >
                <Plus size={14} className="mr-1" aria-hidden="true" /> Add accepted answer
              </Button>
            </fieldset>
          )}

          {q.type === 'numeric_estimate' && (
            <div className="grid grid-cols-2 sm:grid-cols-3 gap-3">
              {(
                [
                  ['min', 'Range minimum'],
                  ['max', 'Range maximum'],
                  ['unit', 'Unit (optional)'],
                  ...(accuracy
                    ? ([
                        ['target', 'Target'],
                        ['full', 'Full points within ±'],
                        ['partial', 'Partial points within ±'],
                      ] as const)
                    : []),
                ] as const
              ).map(([key, label]) => (
                <div key={key}>
                  <Label htmlFor={`${id}-${key}`}>{label}</Label>
                  <Input
                    id={`${id}-${key}`}
                    inputMode={key === 'unit' ? 'text' : 'decimal'}
                    value={form[key]}
                    onChange={(e) => patch({ [key]: e.target.value } as Partial<EditForm>)}
                  />
                </div>
              ))}
              {accuracy && <Hint>Leave "partial" empty for no partial credit.</Hint>}
            </div>
          )}

          <div className="grid grid-cols-2 gap-3 max-w-sm">
            <div>
              <Label htmlFor={`${id}-points`}>Points</Label>
              <Input
                id={`${id}-points`}
                inputMode="numeric"
                value={form.points}
                onChange={(e) => patch({ points: e.target.value })}
              />
            </div>
            <div>
              <Label htmlFor={`${id}-time`}>Time limit (seconds)</Label>
              <Input
                id={`${id}-time`}
                inputMode="numeric"
                value={form.time}
                onChange={(e) => patch({ time: e.target.value })}
              />
            </div>
          </div>

          {errors.length > 0 && (
            <ul role="alert" className="list-disc pl-5 text-sm text-danger-text space-y-0.5">
              {errors.map((e) => (
                <li key={e}>{e}</li>
              ))}
            </ul>
          )}
          <div className="flex gap-2">
            <Button type="button" size="sm" onClick={apply}>
              <Check size={14} className="mr-1" aria-hidden="true" /> Apply changes
            </Button>
            <Button type="button" size="sm" variant="ghost" onClick={() => setMode('view')}>
              Cancel
            </Button>
          </div>
        </div>
      ) : (
        <>
          <p className="text-fg whitespace-pre-wrap break-words">{q.prompt}</p>

          {options.length > 0 && (
            <ul className="mt-3 space-y-1.5">
              {options.map((opt, i) => {
                const right = accuracy && correctSet.has(i);
                return (
                  <li
                    key={i}
                    className={cn(
                      'flex items-start gap-2 rounded-lg border px-3 py-2 text-sm',
                      right
                        ? 'border-success-border bg-success-soft text-success-text'
                        : 'border-line bg-canvas text-fg',
                    )}
                  >
                    {right ? (
                      <>
                        <Check size={14} className="mt-0.5 shrink-0 text-success-text" aria-hidden="true" />
                        <span className="sr-only">Correct: </span>
                      </>
                    ) : (
                      <span className="w-3.5 shrink-0" aria-hidden="true" />
                    )}
                    <span className="break-words min-w-0">{opt}</span>
                  </li>
                );
              })}
            </ul>
          )}
          {describeAnswer(q) && <p className="mt-3 text-sm text-fg">{describeAnswer(q)}</p>}
          {!accuracy && options.length > 0 && (
            <p className="mt-3 text-sm text-fg-secondary">Participation question: every answer earns full points.</p>
          )}

          {problems.length > 0 && (
            <ul role="alert" className="mt-3 list-disc pl-5 text-sm text-danger-text">
              {problems.map((p) => (
                <li key={p}>{p}</li>
              ))}
            </ul>
          )}
          {item.meta.warnings.length > 0 && (
            <ul className="mt-3 list-disc pl-5 text-sm text-warning-text space-y-0.5">
              {item.meta.warnings.map((w) => (
                <li key={w}>{w}</li>
              ))}
            </ul>
          )}
          {item.meta.source_excerpt && (
            <details className="mt-3 text-sm">
              <summary className="cursor-pointer text-fg rounded focus:outline-none focus-visible:ring-2 focus-visible:ring-focus">
                Source excerpt
              </summary>
              <blockquote className="mt-2 border-l-2 border-line-strong pl-3 text-fg-secondary break-words">
                {item.meta.source_excerpt}
              </blockquote>
            </details>
          )}

          {mode === 'regen' && (
            <div className="mt-3 rounded-lg border border-line-strong bg-canvas p-3 space-y-2">
              <Label htmlFor={`${id}-fb`}>What should change? (optional)</Label>
              <textarea
                id={`${id}-fb`}
                rows={2}
                maxLength={500}
                className={cn(controlClass, 'resize-y')}
                placeholder="e.g. Make it harder, or ask about the dates instead"
                value={feedback}
                onChange={(e) => setFeedback(e.target.value)}
              />
              <div className="flex gap-2">
                <Button
                  type="button"
                  size="sm"
                  disabled={busy}
                  onClick={() => {
                    setMode('view');
                    onRegenerate(feedback.trim());
                    setFeedback('');
                  }}
                >
                  <RefreshCw size={14} className="mr-1" aria-hidden="true" /> Regenerate this question
                </Button>
                <Button type="button" size="sm" variant="ghost" onClick={() => setMode('view')}>
                  Cancel
                </Button>
              </div>
            </div>
          )}

          <div className="mt-4 flex flex-wrap gap-2">
            <Button type="button" size="sm" variant="outline" disabled={busy} onClick={startEdit}>
              <Pencil size={14} className="mr-1" aria-hidden="true" /> Edit
            </Button>
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={busy}
              onClick={() => setMode(mode === 'regen' ? 'view' : 'regen')}
              aria-expanded={mode === 'regen'}
            >
              <RefreshCw size={14} className="mr-1" aria-hidden="true" /> Regenerate
            </Button>
            <Button type="button" size="sm" variant="destructive" disabled={busy} onClick={onDelete}>
              <Trash2 size={14} className="mr-1" aria-hidden="true" /> Delete
            </Button>
          </div>
        </>
      )}
    </li>
  );
}
