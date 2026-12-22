import { useRef, useState } from 'react';
import type { KeyboardEvent } from 'react';
import { Sparkles } from 'lucide-react';
import { Button } from '../../components/ui/button';
import { Input } from '../../components/ui/input';
import { cn } from '../../lib/utils';
import { controlClass, ErrorBanner, Hint, Label } from './ui';
import { ALL_TYPES, TYPE_LABELS } from './types';
import type { AuthoringConfig, CourseOption, Options, QType } from './types';
import type { Source } from './authoringApi';

export interface FormValues {
  courseId: number | null;
  tab: 'text' | 'file';
  text: string;
  file: File | null;
  options: Options;
}

export const DEFAULT_OPTIONS: Options = {
  count: 10,
  setting: 'classroom',
  question_types: [...ALL_TYPES],
  difficulty: 'medium',
  grading_mode: 'ACCURACY',
  title_hint: null,
  min_per_type: {},
};

const ACCEPTED_EXT = ['.pdf', '.pptx', '.docx', '.md', '.markdown', '.txt'];
const ACCEPTED_TEXT = '.pdf, .pptx, .docx, .md or .txt';

/** Client-side checks that mirror the server's limits (the server stays the authority). */
export function validateForm(v: FormValues, cfg: AuthoringConfig): Record<string, string> {
  const e: Record<string, string> = {};
  const lim = cfg.limits;
  if (v.courseId === null) e.course = 'Choose a course.';
  if (v.tab === 'text') {
    const n = v.text.trim().length;
    if (n < lim.min_input_chars) e.source = `Paste at least ${lim.min_input_chars} characters of text.`;
    else if (v.text.length > lim.max_input_chars)
      e.source = `That is ${v.text.length.toLocaleString()} characters; the limit is ${lim.max_input_chars.toLocaleString()}.`;
  } else if (!v.file) {
    e.source = `Choose a ${ACCEPTED_TEXT} file.`;
  } else if (!ACCEPTED_EXT.some((x) => v.file!.name.toLowerCase().endsWith(x))) {
    e.source = `Unsupported file type. Upload a ${ACCEPTED_TEXT} file.`;
  } else if (v.file.size > lim.max_upload_bytes) {
    e.source = `That file is larger than ${Math.floor(lim.max_upload_bytes / 1048576)} MB.`;
  }
  if (!Number.isInteger(v.options.count) || v.options.count < 1 || v.options.count > lim.max_questions)
    e.count = `Choose between 1 and ${lim.max_questions} questions.`;
  if (v.options.question_types.length === 0) e.types = 'Choose at least one question type.';
  const mins = Object.values(v.options.min_per_type);
  if (mins.some((n) => !Number.isInteger(n) || (n as number) < 0))
    e.mix = 'Minimums must be whole numbers, 0 or more.';
  else if ((mins as number[]).reduce((a, b) => a + b, 0) > v.options.count)
    e.mix = 'The minimums add up to more than the number of questions.';
  return e;
}

export function toSource(v: FormValues): Source {
  return v.tab === 'file' && v.file ? { file: v.file } : { text: v.text };
}

interface Props {
  config: AuthoringConfig;
  courses: CourseOption[];
  values: FormValues;
  onChange: (v: FormValues) => void;
  onSubmit: () => void;
  disabled: boolean;
  error: string;
  lockedCourse?: boolean;
}

export default function GenerateForm({
  config,
  courses,
  values,
  onChange,
  onSubmit,
  disabled,
  error,
  lockedCourse,
}: Props) {
  const [showErrors, setShowErrors] = useState(false);
  const errors = validateForm(values, config);
  const fileRef = useRef<HTMLInputElement>(null);
  const tabRefs = [useRef<HTMLButtonElement>(null), useRef<HTMLButtonElement>(null)];
  const set = (patch: Partial<FormValues>) => onChange({ ...values, ...patch });
  const setOpt = (patch: Partial<Options>) => set({ options: { ...values.options, ...patch } });
  const vertex = config.provider === 'vertex';

  function onTabKey(e: KeyboardEvent<HTMLButtonElement>, from: 'text' | 'file') {
    let next: 'text' | 'file' | null = null;
    if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') next = from === 'text' ? 'file' : 'text';
    else if (e.key === 'Home') next = 'text';
    else if (e.key === 'End') next = 'file';
    if (!next) return;
    e.preventDefault();
    set({ tab: next });
    tabRefs[next === 'text' ? 0 : 1].current?.focus();
  }

  function toggleType(t: QType) {
    const has = values.options.question_types.includes(t);
    const { [t]: _dropped, ...keep } = values.options.min_per_type;
    setOpt({
      min_per_type: has ? keep : values.options.min_per_type,
      question_types: has
        ? values.options.question_types.filter((x) => x !== t)
        : ALL_TYPES.filter((x) => x === t || values.options.question_types.includes(x)),
    });
  }

  function submit(e: React.FormEvent) {
    e.preventDefault();
    setShowErrors(true);
    if (Object.keys(errors).length === 0) onSubmit();
  }

  const shown = (k: string) => (showErrors ? errors[k] : undefined);
  const tabClass = (active: boolean) =>
    cn(
      'px-4 py-2 text-sm font-medium rounded-t-lg border border-b-0 focus:outline-none focus-visible:ring-2 focus-visible:ring-focus',
      active
        ? 'bg-surface border-line-strong text-fg'
        : 'bg-transparent border-transparent text-fg-secondary hover:text-fg',
    );

  return (
    <form onSubmit={submit} className="space-y-6" noValidate aria-busy={disabled}>
      {error && <ErrorBanner>{error}</ErrorBanner>}

      <div>
        <Label htmlFor="ai-course">Course</Label>
        <select
          id="ai-course"
          className={controlClass}
          disabled={disabled || lockedCourse}
          value={values.courseId ?? ''}
          onChange={(e) => set({ courseId: e.target.value ? Number(e.target.value) : null })}
          aria-invalid={!!shown('course')}
          aria-describedby={shown('course') ? 'ai-course-err' : undefined}
        >
          <option value="">Select a course…</option>
          {courses.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name} — {c.semester}
            </option>
          ))}
        </select>
        {shown('course') && (
          <p id="ai-course-err" className="text-sm text-danger-text mt-1">
            {errors.course}
          </p>
        )}
        <Hint>The new game is created in this course when you save.</Hint>
      </div>

      <div>
        <p className="block text-sm font-medium text-fg mb-1" id="ai-source-label">
          Source material
        </p>
        <div role="tablist" aria-labelledby="ai-source-label" className="flex gap-1">
          <button
            ref={tabRefs[0]}
            type="button"
            role="tab"
            id="ai-tab-text"
            aria-selected={values.tab === 'text'}
            aria-controls="ai-panel"
            tabIndex={values.tab === 'text' ? 0 : -1}
            disabled={disabled}
            className={tabClass(values.tab === 'text')}
            onClick={() => set({ tab: 'text' })}
            onKeyDown={(e) => onTabKey(e, 'text')}
          >
            Paste text
          </button>
          <button
            ref={tabRefs[1]}
            type="button"
            role="tab"
            id="ai-tab-file"
            aria-selected={values.tab === 'file'}
            aria-controls="ai-panel"
            tabIndex={values.tab === 'file' ? 0 : -1}
            disabled={disabled}
            className={tabClass(values.tab === 'file')}
            onClick={() => set({ tab: 'file' })}
            onKeyDown={(e) => onTabKey(e, 'file')}
          >
            Upload file
          </button>
        </div>
        <div
          id="ai-panel"
          role="tabpanel"
          aria-labelledby={values.tab === 'text' ? 'ai-tab-text' : 'ai-tab-file'}
          className="rounded-b-lg rounded-tr-lg border border-line-strong bg-surface p-4"
        >
          {values.tab === 'text' ? (
            <>
              <label htmlFor="ai-text" className="sr-only">
                Source text
              </label>
              <textarea
                id="ai-text"
                rows={10}
                className={cn(controlClass, 'resize-y')}
                placeholder="Paste a chapter, lecture notes or an article…"
                value={values.text}
                disabled={disabled}
                onChange={(e) => set({ text: e.target.value })}
                aria-invalid={!!shown('source')}
                aria-describedby="ai-source-hint"
              />
              <p className="text-xs text-fg-muted mt-1" aria-live="polite">
                {values.text.length.toLocaleString()} / {config.limits.max_input_chars.toLocaleString()}{' '}
                characters
              </p>
            </>
          ) : (
            <>
              <input
                ref={fileRef}
                id="ai-file"
                type="file"
                accept=".pdf,.pptx,.docx,.md,.markdown,.txt,application/pdf,application/vnd.openxmlformats-officedocument.presentationml.presentation,application/vnd.openxmlformats-officedocument.wordprocessingml.document,text/plain,text/markdown"
                disabled={disabled}
                className="block w-full text-sm text-fg file:mr-3 file:rounded-lg file:border-0 file:bg-raised file:px-3 file:py-2 file:text-fg hover:file:bg-accent-soft focus:outline-none focus-visible:ring-2 focus-visible:ring-focus rounded-lg"
                aria-label="Source file"
                aria-describedby="ai-source-hint"
                onChange={(e) => set({ file: e.target.files?.[0] ?? null })}
              />
              {values.file && (
                <p className="text-xs text-fg-secondary mt-2">
                  {values.file.name} · {(values.file.size / 1024).toFixed(0)} KB
                </p>
              )}
            </>
          )}
          <p id="ai-source-hint" className="text-xs text-fg-muted mt-2">
            {values.tab === 'text'
              ? 'At least '
              : `${ACCEPTED_TEXT}, up to ${Math.floor(config.limits.max_upload_bytes / 1048576)} MB and ${config.limits.max_pdf_pages} PDF pages or slides. Scanned (image-only) PDFs are not supported. `}
            {values.tab === 'text' ? `${config.limits.min_input_chars} characters.` : ''}
          </p>
          {shown('source') && (
            <p role="alert" className="text-sm text-danger-text mt-2">
              {errors.source}
            </p>
          )}
        </div>
        {vertex && (
          <Hint>The text you provide is sent to Google Cloud (Vertex AI) to generate the questions.</Hint>
        )}
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
        <div>
          <Label htmlFor="ai-count">Number of questions</Label>
          <Input
            id="ai-count"
            type="number"
            inputMode="numeric"
            min={1}
            max={config.limits.max_questions}
            value={Number.isNaN(values.options.count) ? '' : values.options.count}
            disabled={disabled}
            onChange={(e) => setOpt({ count: e.target.value === '' ? NaN : Number(e.target.value) })}
            aria-invalid={!!shown('count')}
          />
          {shown('count') ? (
            <p className="text-sm text-danger-text mt-1">{errors.count}</p>
          ) : (
            <Hint>Up to {config.limits.max_questions}.</Hint>
          )}
        </div>
        <div>
          <Label htmlFor="ai-difficulty">Difficulty</Label>
          <select
            id="ai-difficulty"
            className={controlClass}
            disabled={disabled}
            value={values.options.difficulty}
            onChange={(e) => setOpt({ difficulty: e.target.value as Options['difficulty'] })}
          >
            <option value="easy">Easy</option>
            <option value="medium">Medium</option>
            <option value="hard">Hard</option>
          </select>
        </div>
        <div>
          <Label htmlFor="ai-setting">Setting</Label>
          <select
            id="ai-setting"
            className={controlClass}
            disabled={disabled}
            value={values.options.setting}
            onChange={(e) => setOpt({ setting: e.target.value as Options['setting'] })}
          >
            <option value="classroom">Classroom (every question must quote your text)</option>
            <option value="party">Party (fun; quoting your text is optional)</option>
          </select>
        </div>
        <div>
          <Label htmlFor="ai-grading">Grading mode</Label>
          <select
            id="ai-grading"
            className={controlClass}
            disabled={disabled}
            value={values.options.grading_mode}
            onChange={(e) => setOpt({ grading_mode: e.target.value as Options['grading_mode'] })}
          >
            <option value="ACCURACY">Accuracy (correct answers score points)</option>
            <option value="COMPLETENESS">Completeness (any answer scores)</option>
          </select>
        </div>
      </div>

      <fieldset>
        <legend className="block text-sm font-medium text-fg mb-1">Question types</legend>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-x-6 gap-y-1">
          {ALL_TYPES.map((t) => {
            const on = values.options.question_types.includes(t);
            return (
              <div key={t} className="flex items-center justify-between gap-3 min-h-[2.25rem]">
                <label className="flex items-center gap-2 text-sm text-fg">
                  <input
                    type="checkbox"
                    className="h-4 w-4 rounded border-line-strong bg-surface accent-accent focus:outline-none focus-visible:ring-2 focus-visible:ring-focus"
                    checked={on}
                    disabled={disabled}
                    onChange={() => toggleType(t)}
                  />
                  {TYPE_LABELS[t]}
                </label>
                {on && (
                  <label className="flex items-center gap-2 text-xs text-fg-secondary">
                    At least
                    <input
                      type="number"
                      inputMode="numeric"
                      min={0}
                      max={values.options.count}
                      className="w-16 rounded-lg border border-line-strong bg-surface px-2 py-1 text-sm text-fg focus:outline-none focus-visible:ring-2 focus-visible:ring-focus"
                      aria-label={`Minimum number of ${TYPE_LABELS[t]} questions`}
                      value={values.options.min_per_type[t] || ''}
                      placeholder="0"
                      disabled={disabled}
                      onChange={(e) =>
                        setOpt({
                          min_per_type: {
                            ...values.options.min_per_type,
                            [t]: e.target.value === '' ? 0 : Number(e.target.value),
                          },
                        })
                      }
                    />
                  </label>
                )}
              </div>
            );
          })}
        </div>
        {shown('types') && <p className="text-sm text-danger-text mt-1">{errors.types}</p>}
        {shown('mix') && <p className="text-sm text-danger-text mt-1">{errors.mix}</p>}
        <Hint>
          Optional: set "At least" to guarantee a mix; the rest is left to the AI. Image questions are not
          supported.
        </Hint>
      </fieldset>

      <div>
        <Label htmlFor="ai-title">Title hint (optional)</Label>
        <Input
          id="ai-title"
          maxLength={120}
          placeholder="e.g. Week 3 review"
          value={values.options.title_hint ?? ''}
          disabled={disabled}
          onChange={(e) => setOpt({ title_hint: e.target.value || null })}
        />
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <Button type="submit" disabled={disabled}>
          <Sparkles size={16} className="mr-2" aria-hidden="true" />
          Generate draft
        </Button>
        <p className="text-xs text-fg-muted">
          You review and edit everything before it becomes a game. Limit: {config.limits.requests_per_hour}{' '}
          generations per hour.
        </p>
      </div>
    </form>
  );
}
