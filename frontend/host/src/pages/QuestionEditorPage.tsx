import { useEffect, useState } from 'react';
import { useParams, useNavigate, useLocation } from 'react-router-dom';
import { ArrowLeft, Plus, Trash2, ChevronUp, ChevronDown, Download, ImagePlus, X } from 'lucide-react';
import { api } from '../lib/api';
import { Button } from '../components/ui/button';
import { Input } from '../components/ui/input';
import { Card, CardContent, CardHeader } from '../components/ui/card';
import { ImagePicker } from '../components/ImagePicker';
import { ImageThumb } from '../components/ImageThumb';
import { buildNumericPayload, checkNumericFields, type NumericForm } from '../lib/numeric';
import { dropForeignConfigKeys } from '../lib/configKeys';
import { ImageLabelingEditor } from '../components/ImageLabelingEditor';
import {
  DEFAULT_POINTS,
  DEFAULT_TIME_LIMIT,
  MIN_TIME_LIMIT,
  emptyLabeling,
  labelingFromQuestion,
  labelingPayload,
  labelingProblem,
  type ImageStatus,
  type LabelingState,
} from '../lib/labeling';

const ALT_MAX = 255; // ALT_MAX_LEN in backend/app/schemas/image_refs.py

type QuestionType =
  | 'multiple_choice'
  | 'true_false'
  | 'fill_in_the_blank'
  | 'multi_select'
  | 'numeric_estimate'
  | 'image_labeling';
type GradingType = 'ACCURACY' | 'COMPLETENESS';

interface Question {
  id: number;
  type: QuestionType;
  grading_type: GradingType;
  prompt: string;
  config: Record<string, unknown>;
  answer_data: Record<string, unknown>;
  time_limit_seconds: number;
  points_value: number;
  order_index: number;
}

interface Game { id: number; title: string }

// ---- helpers for building config/answer_data per type ----

// One row per option: its text, points and image travel together, so adding,
// removing or dropping a blank row can't misalign the parallel lists the server
// stores (options, option_image_ids, answer_points).
interface McOption { text: string; points: number; imageId: string | null }

/** options, plus option_image_ids only when some option has an image. */
function optionsConfig(options: McOption[]): Record<string, unknown> {
  const config: Record<string, unknown> = { options: options.map((o) => o.text) };
  if (options.some((o) => o.imageId)) config.option_image_ids = options.map((o) => o.imageId);
  return config;
}

/** A row to save: it has text or an image (an image without text is refused by checkForm). */
const keptOption = (o: McOption) => Boolean(o.text.trim() || o.imageId);

function buildMcPayload(options: McOption[], _grading: GradingType) {
  return {
    config: optionsConfig(options),
    answer_data: { answer_points: options.map((o) => o.points) },
  };
}

function buildTfPayload(truePoints: number, falsePoints: number) {
  return {
    config: {},
    answer_data: { answer_points: { true: truePoints, false: falsePoints } },
  };
}

function buildMsPayload(options: McOption[]) {
  return {
    config: optionsConfig(options),
    answer_data: { answer_points: options.map((o) => o.points) },
  };
}

interface FibAnswer { text: string; points: number }

function buildFibPayload(answers: FibAnswer[], editDistance: number) {
  return {
    config: {},
    answer_data: {
      acceptedAnswers: answers.map((a) => a.text),
      answerPoints: answers.map((a) => a.points),
      editDistance,
    },
  };
}

// ---- QuestionForm subcomponent ----

interface FormState {
  type: QuestionType;
  grading: GradingType;
  prompt: string;
  timeLimitSeconds: number;
  pointsValue: number;
  // prompt image (T8): shown above the prompt on the host screen
  promptImageId: string | null;
  promptImageAlt: string;
  // multiple_choice
  mcOptions: McOption[];
  // true_false
  tfTruePoints: number;
  tfFalsePoints: number;
  // fill_in_the_blank
  fibAnswers: FibAnswer[];
  fibEditDistance: number;
  // multi_select
  msOptions: McOption[];
  // numeric_estimate
  numeric: NumericForm;
  // image_labeling (T7): the image, its spots with their correct labels, extra labels
  labeling: LabelingState;
  // The question's stored config and type (empty / null for a new question). A save keeps
  // the keys this editor does not manage (for example a prompt image), and a type change
  // drops the keys the new type does not use (see storedConfigFor). Every type saves this way.
  baseConfig: Record<string, unknown>;
  baseType: QuestionType | null;
}

const defaultForm = (): FormState => ({
  type: 'multiple_choice',
  grading: 'ACCURACY',
  prompt: '',
  timeLimitSeconds: 30,
  pointsValue: 1,
  promptImageId: null,
  promptImageAlt: '',
  mcOptions: [{ text: '', points: 1, imageId: null }, { text: '', points: 0, imageId: null }],
  tfTruePoints: 1,
  tfFalsePoints: 0,
  fibAnswers: [{ text: '', points: 1 }],
  fibEditDistance: 0,
  msOptions: [{ text: '', points: 1, imageId: null }, { text: '', points: 1, imageId: null }],
  numeric: { min: '0', max: '100', unit: '', target: '', full: '', partial: '', fraction: '0.5' },
  labeling: emptyLabeling(),
  baseConfig: {},
  baseType: null,
});

function questionToForm(q: Question): FormState {
  const base: FormState = {
    ...defaultForm(),
    type: q.type,
    grading: q.grading_type,
    prompt: q.prompt,
    timeLimitSeconds: q.time_limit_seconds,
    pointsValue: q.points_value,
    baseConfig: q.config,
    promptImageId: (q.config['prompt_image_id'] as string | null | undefined) ?? null,
    promptImageAlt: (q.config['prompt_image_alt'] as string | undefined) ?? '',
    baseType: q.type,
  };
  if (q.type === 'multiple_choice') {
    const opts = (q.config['options'] as string[]) ?? [];
    const pts = (q.answer_data['answer_points'] as number[]) ?? [];
    const imgs = (q.config['option_image_ids'] as (string | null)[]) ?? [];
    base.mcOptions = opts.map((text, i) => ({ text, points: pts[i] ?? 0, imageId: imgs[i] ?? null }));
  } else if (q.type === 'true_false') {
    const ap = q.answer_data['answer_points'] as { true: number; false: number } | undefined;
    base.tfTruePoints = ap?.true ?? 1;
    base.tfFalsePoints = ap?.false ?? 0;
  } else if (q.type === 'fill_in_the_blank') {
    const accepted = (q.answer_data['acceptedAnswers'] as string[]) ?? [];
    const pts = (q.answer_data['answerPoints'] as number[]) ?? [];
    base.fibAnswers = accepted.length
      ? accepted.map((text, i) => ({ text, points: pts[i] ?? 1 }))
      : [{ text: '', points: 1 }];
    base.fibEditDistance = (q.answer_data['editDistance'] as number) ?? 0;
  } else if (q.type === 'multi_select') {
    const opts = (q.config['options'] as string[]) ?? [];
    const pts = (q.answer_data['answer_points'] as number[]) ?? [];
    const imgs = (q.config['option_image_ids'] as (string | null)[]) ?? [];
    base.msOptions = opts.length
      ? opts.map((text, i) => ({ text, points: pts[i] ?? 1, imageId: imgs[i] ?? null }))
      : defaultForm().msOptions;
  } else if (q.type === 'image_labeling') {
    base.labeling = labelingFromQuestion(q.config, q.answer_data);
  } else if (q.type === 'numeric_estimate') {
    const text = (v: unknown) => (typeof v === 'number' ? String(v) : '');
    base.numeric = {
      min: text(q.config['min']),
      max: text(q.config['max']),
      unit: typeof q.config['unit'] === 'string' ? (q.config['unit'] as string) : '',
      target: text(q.answer_data['target']),
      full: text(q.answer_data['full_tolerance']),
      partial: text(q.answer_data['partial_tolerance']),
      fraction: text(q.answer_data['partial_fraction']),
    };
  }
  return base;
}

/**
 * The first problem with the form, for the author, or null. `labelingImage`: the
 * image_labeling image's status (its loaded size feeds the spacing check).
 */
function checkForm(form: FormState, labelingImage: ImageStatus): string | null {
  if (form.type === 'image_labeling') {
    if (form.timeLimitSeconds < MIN_TIME_LIMIT) {
      return `Image labeling needs at least ${MIN_TIME_LIMIT} seconds.`;
    }
    return labelingProblem(form.labeling, labelingImage);
  }
  const rows =
    form.type === 'multiple_choice' ? form.mcOptions : form.type === 'multi_select' ? form.msOptions : [];
  const i = rows.findIndex((o) => o.imageId && !o.text.trim());
  if (i >= 0) return `Option ${i + 1} has an image but no text. Every option needs text.`;
  if (form.promptImageId && !form.promptImageAlt.trim()) {
    return 'Describe the prompt image (alt text) for people who can\'t see it.';
  }
  if (form.promptImageAlt.trim().length > ALT_MAX) {
    return `The image description is too long (max ${ALT_MAX} characters).`;
  }
  if (form.type !== 'numeric_estimate') return null;
  return checkNumericFields({ ...form.numeric, accuracy: form.grading === 'ACCURACY' });
}

/**
 * The stored config a save starts from (docs/plans/image-support.md §12): all of it
 * when the type is unchanged, else only the keys the new type uses
 * (lib/configKeys.ts), without the option lists, which the form rebuilds.
 * Rebuilding config from scratch used to delete any key the form doesn't know
 * about, such as images, without an error. buildNumericPayload does the same.
 */
function storedConfigFor(form: FormState): Record<string, unknown> {
  const kept =
    form.baseType === form.type ? { ...form.baseConfig } : dropForeignConfigKeys(form.baseConfig, form.type);
  delete kept.options;
  delete kept.option_image_ids;
  return kept;
}

function formToPayload(form: FormState) {
  let config: Record<string, unknown> = {};
  let answer_data: Record<string, unknown> = {};
  if (form.type === 'multiple_choice') {
    // Drop blank rows, as multi_select does: the server rejects blank option text.
    const p = buildMcPayload(form.mcOptions.filter(keptOption), form.grading);
    config = { ...storedConfigFor(form), ...p.config };
    answer_data = p.answer_data;
  } else if (form.type === 'true_false') {
    const p = buildTfPayload(form.tfTruePoints, form.tfFalsePoints);
    config = { ...storedConfigFor(form), ...p.config };
    answer_data = p.answer_data;
  } else if (form.type === 'multi_select') {
    const p = buildMsPayload(form.msOptions.filter(keptOption));
    config = { ...storedConfigFor(form), ...p.config };
    answer_data = p.answer_data;
  } else if (form.type === 'image_labeling') {
    const p = labelingPayload(form.labeling);
    config = { ...storedConfigFor(form), ...p.config };
    answer_data = p.answer_data;
  } else if (form.type === 'numeric_estimate') {
    // Built from the stored config (see lib/numeric.ts), not from scratch.
    const p = buildNumericPayload(
      form.numeric,
      form.grading === 'ACCURACY',
      form.baseConfig,
      form.baseType,
    );
    config = p.config;
    answer_data = p.answer_data;
  } else {
    const p = buildFibPayload(form.fibAnswers.filter((a) => a.text.trim()), form.fibEditDistance);
    config = { ...storedConfigFor(form), ...p.config };
    answer_data = p.answer_data;
  }
  // The prompt image and its alt are managed here: set both, or remove both. An
  // image_labeling question has no prompt image (its image is the canvas).
  if (form.promptImageId && form.type !== 'image_labeling') {
    config.prompt_image_id = form.promptImageId;
    config.prompt_image_alt = form.promptImageAlt.trim();
  } else {
    delete config.prompt_image_id;
    delete config.prompt_image_alt;
  }
  const points_value =
    form.grading === 'COMPLETENESS' || form.type === 'numeric_estimate' || form.type === 'image_labeling'
      ? form.pointsValue
      : form.type === 'multiple_choice'
      ? Math.max(0, ...form.mcOptions.filter(keptOption).map((o) => o.points))
      : form.type === 'true_false'
      ? Math.max(form.tfTruePoints, form.tfFalsePoints)
      : form.type === 'multi_select'
      ? form.msOptions.reduce((sum, o) => sum + (o.points > 0 ? o.points : 0), 0)
      : Math.max(0, ...form.fibAnswers.map((a) => a.points));
  return {
    type: form.type,
    grading_type: form.grading,
    prompt: form.prompt,
    config,
    answer_data,
    time_limit_seconds: form.timeLimitSeconds,
    points_value,
  };
}

/** An option row's image: a thumbnail to change it plus remove, or an "add image" button. */
function OptionImage({
  imageId,
  label,
  onChoose,
  onRemove,
}: {
  imageId: string | null;
  label: string;
  onChoose: () => void;
  onRemove: () => void;
}) {
  if (!imageId) {
    return (
      <Button type="button" variant="ghost" size="sm" onClick={onChoose} aria-label={`Add an image to ${label}`} title="Add image">
        <ImagePlus size={14} />
      </Button>
    );
  }
  return (
    <div className="flex items-center gap-1 shrink-0">
      <button
        type="button"
        onClick={onChoose}
        title="Change image"
        aria-label={`Change the image on ${label}`}
        className="rounded overflow-hidden border border-line-strong focus:outline-none focus:ring-2 focus:ring-focus"
      >
        <ImageThumb id={imageId} alt="" className="w-9 h-9" />
      </button>
      <button
        type="button"
        onClick={onRemove}
        aria-label={`Remove the image from ${label}`}
        className="text-fg-muted hover:text-fg"
      >
        <X size={12} />
      </button>
    </div>
  );
}

type PickTarget = { kind: 'prompt' } | { kind: 'option'; list: 'mcOptions' | 'msOptions'; index: number };

function QuestionForm({
  courseId,
  initial,
  onSave,
  onCancel,
  saving,
}: {
  courseId: string;
  initial: FormState;
  onSave: (payload: ReturnType<typeof formToPayload>) => void;
  onCancel: () => void;
  saving: boolean;
}) {
  const [form, setForm] = useState<FormState>(initial);
  const [clientError, setClientError] = useState('');
  const [picking, setPicking] = useState<PickTarget | null>(null);
  const [labelingImage, setLabelingImage] = useState<ImageStatus>('loading');

  function setOptionImage(list: 'mcOptions' | 'msOptions', index: number, imageId: string | null) {
    setForm((prev) => ({
      ...prev,
      [list]: prev[list].map((o, j) => (j === index ? { ...o, imageId } : o)),
    }));
  }

  function picked(imageId: string | null) {
    if (picking?.kind === 'prompt') {
      // Removing the image removes its description too (the server refuses an orphan alt).
      setForm((prev) => ({ ...prev, promptImageId: imageId, promptImageAlt: imageId ? prev.promptImageAlt : '' }));
    } else if (picking) {
      setOptionImage(picking.list, picking.index, imageId);
    }
    setPicking(null);
  }

  function save() {
    const problem = checkForm(form, labelingImage);
    setClientError(problem ?? '');
    if (problem) return;
    onSave(formToPayload(form));
  }

  function setNumeric<K extends keyof NumericForm>(key: K, value: string) {
    setForm((prev) => ({ ...prev, numeric: { ...prev.numeric, [key]: value } }));
  }

  function set<K extends keyof FormState>(key: K, value: FormState[K]) {
    setForm((prev) => ({ ...prev, [key]: value }));
  }

  return (
    <div className="space-y-4">
      {/* Type + grading */}
      <div className="flex gap-3">
        <div className="flex-1">
          <label className="block text-xs text-fg-muted mb-1">Question type</label>
          <select
            className="w-full rounded-lg border border-line-strong bg-surface px-3 py-2 text-fg text-sm"
            value={form.type}
            onChange={(e) => {
              const type = e.target.value as QuestionType;
              setForm((prev) => ({
                ...prev,
                type,
                // image_labeling needs at least 20 s and defaults to 60 (placing labels takes time)
                // (a new question still on the form's default time counts as unset)
                timeLimitSeconds:
                  type === 'image_labeling' &&
                  (prev.timeLimitSeconds < MIN_TIME_LIMIT ||
                    (prev.baseType === null && prev.timeLimitSeconds === defaultForm().timeLimitSeconds))
                    ? DEFAULT_TIME_LIMIT
                    : prev.timeLimitSeconds,
                // its points are split across the spots, so the 1-point default would be fractions
                pointsValue: type === 'image_labeling' && prev.pointsValue === 1 ? DEFAULT_POINTS : prev.pointsValue,
              }));
            }}
          >
            <option value="multiple_choice">Multiple Choice</option>
            <option value="true_false">True / False</option>
            <option value="fill_in_the_blank">Fill in the Blank</option>
            <option value="multi_select">Multi-Select (Select All That Apply)</option>
            <option value="numeric_estimate">Numeric Estimate (closest guess wins points)</option>
            <option value="image_labeling">Image Labeling (place labels on a picture)</option>
          </select>
        </div>
        <div className="flex-1">
          <label className="block text-xs text-fg-muted mb-1">Grading</label>
          <select
            className="w-full rounded-lg border border-line-strong bg-surface px-3 py-2 text-fg text-sm"
            value={form.grading}
            onChange={(e) => set('grading', e.target.value as GradingType)}
          >
            <option value="ACCURACY">Accuracy</option>
            <option value="COMPLETENESS">Completeness</option>
          </select>
        </div>
      </div>

      {/* Prompt */}
      <div>
        <label className="block text-xs text-fg-muted mb-1">Prompt</label>
        <textarea
          className="w-full rounded-lg border border-line-strong bg-surface px-3 py-2 text-fg placeholder-fg-muted focus:outline-none focus:ring-2 focus:ring-focus resize-none text-sm"
          rows={3}
          placeholder="Question text…"
          value={form.prompt}
          onChange={(e) => set('prompt', e.target.value)}
          required
        />
      </div>

      {/* Prompt image (T8): shown above the prompt on the host screen. Not on
          image_labeling, whose image is the picture players label. */}
      {form.type !== 'image_labeling' && (
      <div>
        <label className="block text-xs text-fg-muted mb-1">Prompt image (optional)</label>
        {form.promptImageId ? (
          <div className="flex gap-3 items-start">
            <ImageThumb
              id={form.promptImageId}
              alt={form.promptImageAlt}
              className="w-28 h-20 rounded border border-line-strong"
            />
            <div className="flex-1 space-y-2">
              <Input
                placeholder="Image description (alt text), required"
                aria-label="Image description (alt text)"
                value={form.promptImageAlt}
                maxLength={ALT_MAX}
                onChange={(e) => set('promptImageAlt', e.target.value)}
                className="text-sm"
              />
              <div className="flex gap-2">
                <Button type="button" variant="outline" size="sm" onClick={() => setPicking({ kind: 'prompt' })}>
                  Change image
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => setForm((prev) => ({ ...prev, promptImageId: null, promptImageAlt: '' }))}
                >
                  Remove image
                </Button>
              </div>
            </div>
          </div>
        ) : (
          <Button type="button" variant="outline" size="sm" onClick={() => setPicking({ kind: 'prompt' })}>
            <ImagePlus size={14} className="mr-1" /> Add image
          </Button>
        )}
      </div>
      )}

      {/* Type-specific */}
      {form.type === 'image_labeling' && (
        <ImageLabelingEditor
          courseId={courseId}
          value={form.labeling}
          onChange={(labeling) => set('labeling', labeling)}
          imageStatus={labelingImage}
          onImageStatus={setLabelingImage}
        />
      )}
      {form.type === 'multiple_choice' && (
        <div>
          <label className="block text-xs text-fg-muted mb-2">Options</label>
          {form.grading === 'ACCURACY' && (
            <div className="flex gap-2 mb-1 px-0.5">
              <span className="flex-1 text-xs text-fg-muted">Answer text</span>
              <span className="w-24 text-xs text-fg-muted">Points</span>
              {form.mcOptions.length > 2 && <span className="w-7" />}
            </div>
          )}
          <div className="space-y-2">
            {form.mcOptions.map((opt, i) => (
              <div key={i} className="flex gap-2 items-center">
                <OptionImage
                  imageId={opt.imageId}
                  label={`option ${i + 1}`}
                  onChoose={() => setPicking({ kind: 'option', list: 'mcOptions', index: i })}
                  onRemove={() => setOptionImage('mcOptions', i, null)}
                />
                <Input
                  placeholder={`Option ${i + 1}`}
                  value={opt.text}
                  onChange={(e) => {
                    const opts = [...form.mcOptions];
                    opts[i] = { ...opts[i], text: e.target.value };
                    set('mcOptions', opts);
                  }}
                  className="flex-1 text-sm"
                />
                {form.grading === 'ACCURACY' && (
                  <Input
                    type="number"
                    placeholder="pts"
                    value={opt.points}
                    onChange={(e) => {
                      const opts = [...form.mcOptions];
                      opts[i] = { ...opts[i], points: Number(e.target.value) };
                      set('mcOptions', opts);
                    }}
                    className="w-24 text-sm"
                    min="0"
                    step="any"
                  />
                )}
                {form.mcOptions.length > 2 && (
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={() => set('mcOptions', form.mcOptions.filter((_, j) => j !== i))}
                  >
                    <Trash2 size={12} />
                  </Button>
                )}
              </div>
            ))}
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => set('mcOptions', [...form.mcOptions, { text: '', points: 0, imageId: null }])}
            >
              <Plus size={12} className="mr-1" /> Add option
            </Button>
          </div>
        </div>
      )}

      {form.type === 'multi_select' && (
        <div>
          <label className="block text-xs text-fg-muted mb-2">Options</label>
          {form.grading === 'ACCURACY' && (
            <div className="flex gap-2 mb-1 px-0.5">
              <span className="flex-1 text-xs text-fg-muted">Answer text</span>
              <span className="w-24 text-xs text-fg-muted">Points (neg = penalty)</span>
              {form.msOptions.length > 2 && <span className="w-7" />}
            </div>
          )}
          <div className="space-y-2">
            {form.msOptions.map((opt, i) => (
              <div key={i} className="flex gap-2 items-center">
                <OptionImage
                  imageId={opt.imageId}
                  label={`option ${i + 1}`}
                  onChoose={() => setPicking({ kind: 'option', list: 'msOptions', index: i })}
                  onRemove={() => setOptionImage('msOptions', i, null)}
                />
                <Input
                  placeholder={`Option ${i + 1}`}
                  value={opt.text}
                  onChange={(e) => {
                    const opts = [...form.msOptions];
                    opts[i] = { ...opts[i], text: e.target.value };
                    set('msOptions', opts);
                  }}
                  className="flex-1 text-sm"
                />
                {form.grading === 'ACCURACY' && (
                  <Input
                    type="number"
                    placeholder="pts"
                    value={opt.points}
                    onChange={(e) => {
                      const opts = [...form.msOptions];
                      opts[i] = { ...opts[i], points: Number(e.target.value) };
                      set('msOptions', opts);
                    }}
                    className="w-24 text-sm"
                    step="any"
                  />
                )}
                {form.msOptions.length > 2 && (
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={() => set('msOptions', form.msOptions.filter((_, j) => j !== i))}
                  >
                    <Trash2 size={12} />
                  </Button>
                )}
              </div>
            ))}
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => set('msOptions', [...form.msOptions, { text: '', points: 1, imageId: null }])}
            >
              <Plus size={12} className="mr-1" /> Add option
            </Button>
          </div>
          {form.grading === 'ACCURACY' && (
            <p className="text-fg-muted text-xs mt-1">
              Correct options: positive pts. Distractors: negative pts (penalty). Score = sum of selected, capped at 0.
            </p>
          )}
        </div>
      )}

      {form.type === 'true_false' && form.grading === 'ACCURACY' && (
        <div>
          <label className="block text-xs text-fg-muted mb-2">Points per answer</label>
          <div className="flex gap-4">
            <div>
              <span className="text-fg-secondary text-sm">True:</span>
              <Input
                type="number"
                value={form.tfTruePoints}
                onChange={(e) => set('tfTruePoints', Number(e.target.value))}
                className="w-28 mt-1 text-sm"
                min="0"
                step="any"
              />
            </div>
            <div>
              <span className="text-fg-secondary text-sm">False:</span>
              <Input
                type="number"
                value={form.tfFalsePoints}
                onChange={(e) => set('tfFalsePoints', Number(e.target.value))}
                className="w-28 mt-1 text-sm"
                min="0"
                step="any"
              />
            </div>
          </div>
        </div>
      )}

      {form.type === 'fill_in_the_blank' && form.grading === 'ACCURACY' && (
        <div className="space-y-3">
          <div>
            <label className="block text-xs text-fg-muted mb-2">Accepted answers</label>
            <div className="flex gap-2 mb-1 px-0.5">
              <span className="flex-1 text-xs text-fg-muted">Answer text</span>
              <span className="w-24 text-xs text-fg-muted">Points</span>
              {form.fibAnswers.length > 1 && <span className="w-7" />}
            </div>
            <div className="space-y-2">
              {form.fibAnswers.map((ans, i) => (
                <div key={i} className="flex gap-2 items-center">
                  <Input
                    placeholder={`Answer ${i + 1}`}
                    value={ans.text}
                    onChange={(e) => {
                      const answers = [...form.fibAnswers];
                      answers[i] = { ...answers[i], text: e.target.value };
                      set('fibAnswers', answers);
                    }}
                    className="flex-1 text-sm"
                  />
                  <Input
                    type="number"
                    placeholder="pts"
                    value={ans.points}
                    onChange={(e) => {
                      const answers = [...form.fibAnswers];
                      answers[i] = { ...answers[i], points: Number(e.target.value) };
                      set('fibAnswers', answers);
                    }}
                    className="w-24 text-sm"
                    min="0"
                    step="any"
                  />
                  {form.fibAnswers.length > 1 && (
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      onClick={() => set('fibAnswers', form.fibAnswers.filter((_, j) => j !== i))}
                    >
                      <Trash2 size={12} />
                    </Button>
                  )}
                </div>
              ))}
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => set('fibAnswers', [...form.fibAnswers, { text: '', points: 1 }])}
              >
                <Plus size={12} className="mr-1" /> Add answer
              </Button>
            </div>
          </div>
          <div>
            <label className="block text-xs text-fg-muted mb-1">Edit distance tolerance (fuzzy match)</label>
            <Input
              type="number"
              value={form.fibEditDistance}
              onChange={(e) => set('fibEditDistance', Number(e.target.value))}
              className="w-28 text-sm"
              min="0"
            />
          </div>
        </div>
      )}

      {form.type === 'numeric_estimate' && (
        <div className="space-y-3">
          <div className="flex gap-3">
            <div>
              <label className="block text-xs text-fg-muted mb-1">Minimum</label>
              <Input
                value={form.numeric.min}
                onChange={(e) => setNumeric('min', e.target.value)}
                className="w-32 text-sm"
                inputMode="decimal"
              />
            </div>
            <div>
              <label className="block text-xs text-fg-muted mb-1">Maximum</label>
              <Input
                value={form.numeric.max}
                onChange={(e) => setNumeric('max', e.target.value)}
                className="w-32 text-sm"
                inputMode="decimal"
              />
            </div>
            <div>
              <label className="block text-xs text-fg-muted mb-1">Unit (optional)</label>
              <Input
                value={form.numeric.unit}
                onChange={(e) => setNumeric('unit', e.target.value)}
                className="w-32 text-sm"
                placeholder="e.g. m, °C, years"
                maxLength={40}
              />
            </div>
          </div>
          <p className="text-fg-muted text-xs">
            Players type one number between the minimum and maximum.
            {form.grading === 'COMPLETENESS' && ' Any number in that range earns full points.'}
          </p>

          {form.grading === 'ACCURACY' && (
            <>
              <div className="flex gap-3">
                <div>
                  <label className="block text-xs text-fg-muted mb-1">Correct answer (target)</label>
                  <Input
                    value={form.numeric.target}
                    onChange={(e) => setNumeric('target', e.target.value)}
                    className="w-32 text-sm"
                    inputMode="decimal"
                  />
                </div>
                <div>
                  <label className="block text-xs text-fg-muted mb-1">Full credit within ±</label>
                  <Input
                    value={form.numeric.full}
                    onChange={(e) => setNumeric('full', e.target.value)}
                    className="w-32 text-sm"
                    inputMode="decimal"
                    placeholder="0 = exact"
                  />
                </div>
              </div>
              <div className="flex gap-3">
                <div>
                  <label className="block text-xs text-fg-muted mb-1">Partial credit within ± (optional)</label>
                  <Input
                    value={form.numeric.partial}
                    onChange={(e) => setNumeric('partial', e.target.value)}
                    className="w-32 text-sm"
                    inputMode="decimal"
                  />
                </div>
                <div>
                  <label className="block text-xs text-fg-muted mb-1">Fraction of points (0 to 1)</label>
                  <Input
                    value={form.numeric.fraction}
                    onChange={(e) => setNumeric('fraction', e.target.value)}
                    className="w-32 text-sm"
                    inputMode="decimal"
                  />
                </div>
              </div>
              <p className="text-fg-muted text-xs">
                A guess within the full-credit tolerance of the target earns all the points. Optionally, a
                guess inside a wider partial-credit tolerance earns that fraction of them. Use a dot for
                decimals.
              </p>
            </>
          )}
        </div>
      )}

      {/* Time + points */}
      <div className="flex gap-4">
        <div>
          <label className="block text-xs text-fg-muted mb-1">Time limit (seconds)</label>
          <Input
            type="number"
            value={form.timeLimitSeconds}
            onChange={(e) => set('timeLimitSeconds', Number(e.target.value))}
            className="w-28 text-sm"
            min={form.type === 'image_labeling' ? MIN_TIME_LIMIT : 2}
            max="300"
          />
        </div>
        {(form.grading === 'COMPLETENESS' || form.type === 'numeric_estimate' || form.type === 'image_labeling') && (
          <div>
            <label className="block text-xs text-fg-muted mb-1">Points value</label>
            <Input
              type="number"
              value={form.pointsValue}
              onChange={(e) => set('pointsValue', Number(e.target.value))}
              className="w-28 text-sm"
              min="0"
              max="100000"
              step="any"
            />
          </div>
        )}
      </div>

      {clientError && <p className="text-danger-text text-sm">{clientError}</p>}

      <div className="flex gap-3">
        <Button type="button" onClick={save} disabled={saving}>
          {saving ? 'Saving…' : 'Save Question'}
        </Button>
        <Button type="button" variant="ghost" onClick={onCancel}>Cancel</Button>
      </div>

      {picking && (
        <ImagePicker
          courseId={courseId}
          title={picking.kind === 'prompt' ? 'Prompt image' : `Image for option ${picking.index + 1}`}
          selectedId={
            picking.kind === 'prompt' ? form.promptImageId : form[picking.list][picking.index]?.imageId ?? null
          }
          onPick={picked}
          onClose={() => setPicking(null)}
        />
      )}
    </div>
  );
}

// ---- Main page ----

export default function QuestionEditorPage() {
  const { courseId, gameId } = useParams<{ courseId: string; gameId: string }>();
  const navigate = useNavigate();
  // A success message passed along by the AI authoring page after it saves a game.
  const flash = (useLocation().state as { flash?: string } | null)?.flash;
  const [game, setGame] = useState<Game | null>(null);
  const [questions, setQuestions] = useState<Question[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [showAddForm, setShowAddForm] = useState(false);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [saving, setSaving] = useState(false);
  const [downloading, setDownloading] = useState(false);

  async function load() {
    try {
      const [g, qs] = await Promise.all([
        api.get<Game>(`/game/games/${gameId}`),
        api.get<Question[]>(`/game/games/${gameId}/questions`),
      ]);
      setGame(g);
      setQuestions(qs);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load');
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => { void load(); }, [gameId]);

  async function addQuestion(payload: ReturnType<typeof formToPayload>) {
    setSaving(true);
    setError('');
    try {
      await api.post(`/game/games/${gameId}/questions`, payload);
      setShowAddForm(false);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to save question');
    } finally {
      setSaving(false);
    }
  }

  async function updateQuestion(id: number, payload: ReturnType<typeof formToPayload>) {
    setSaving(true);
    setError('');
    try {
      await api.put(`/game/games/${gameId}/questions/${id}`, payload);
      setEditingId(null);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to update question');
    } finally {
      setSaving(false);
    }
  }

  async function deleteQuestion(id: number) {
    if (!confirm('Delete this question?')) return;
    try {
      await api.delete(`/game/games/${gameId}/questions/${id}`);
      setQuestions((prev) => prev.filter((q) => q.id !== id));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to delete question');
    }
  }

  async function moveQuestion(index: number, direction: -1 | 1) {
    const newOrder = [...questions];
    const target = index + direction;
    if (target < 0 || target >= newOrder.length) return;
    [newOrder[index], newOrder[target]] = [newOrder[target], newOrder[index]];
    try {
      await api.post(`/game/games/${gameId}/questions/reorder`, {
        order: newOrder.map((q) => q.id),
      });
      setQuestions(newOrder);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to reorder');
    }
  }

  async function handleExport() {
    setDownloading(true);
    setError('');
    try {
      await api.download(`/game/games/${gameId}/export`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Export failed');
    } finally {
      setDownloading(false);
    }
  }

  const typeLabel: Record<QuestionType, string> = {
    multiple_choice: 'MC',
    true_false: 'T/F',
    fill_in_the_blank: 'Fill',
    multi_select: 'Multi',
    numeric_estimate: 'Estimate',
    image_labeling: 'Image Labeling',
  };

  if (loading) return <div className="p-8 text-fg-muted">Loading…</div>;

  return (
    <div className="p-8 max-w-4xl space-y-6">
      <div className="flex items-start justify-between">
        <div>
          <button
            onClick={() => navigate(`/courses/${courseId}/games`)}
            className="flex items-center gap-2 text-fg-muted hover:text-fg text-sm mb-2"
          >
            <ArrowLeft size={14} /> Back to Games
          </button>
          <h2 className="text-2xl font-bold text-fg">{game?.title}</h2>
          <p className="text-fg-muted text-sm mt-0.5">{questions.length} question{questions.length !== 1 ? 's' : ''}</p>
        </div>
        <div className="flex gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => void handleExport()}
            disabled={downloading}
          >
            <Download size={14} className="mr-1" />
            {downloading ? 'Exporting…' : 'Export JSON'}
          </Button>
          <Button size="sm" onClick={() => { setShowAddForm(true); setEditingId(null); }}>
            <Plus size={14} className="mr-1" /> Add Question
          </Button>
        </div>
      </div>

      {flash && (
        <p role="status" className="rounded-lg border border-success-border bg-success-soft px-4 py-3 text-sm text-success-text">
          {flash}
        </p>
      )}
      {error && <p className="text-danger-text text-sm">{error}</p>}

      {/* Add question form */}
      {showAddForm && (
        <Card>
          <CardHeader><h3 className="font-semibold text-fg">New Question</h3></CardHeader>
          <CardContent>
            <QuestionForm
              courseId={courseId!}
              initial={defaultForm()}
              onSave={(payload) => void addQuestion(payload)}
              onCancel={() => setShowAddForm(false)}
              saving={saving}
            />
          </CardContent>
        </Card>
      )}

      {/* Question list */}
      {questions.length === 0 && !showAddForm && (
        <p className="text-fg-muted">No questions yet. Add one above.</p>
      )}

      <div className="space-y-4">
        {questions.map((q, i) => (
          <Card key={q.id}>
            {editingId === q.id ? (
              <>
                <CardHeader>
                  <h3 className="font-semibold text-fg">Edit Question {i + 1}</h3>
                </CardHeader>
                <CardContent>
                  <QuestionForm
                    courseId={courseId!}
                    initial={questionToForm(q)}
                    onSave={(payload) => void updateQuestion(q.id, payload)}
                    onCancel={() => setEditingId(null)}
                    saving={saving}
                  />
                </CardContent>
              </>
            ) : (
              <div className="flex items-start gap-4 px-6 py-4">
                {/* Reorder buttons */}
                <div className="flex flex-col gap-1 mt-1">
                  <button
                    onClick={() => void moveQuestion(i, -1)}
                    disabled={i === 0}
                    className="text-fg-muted hover:text-fg disabled:opacity-20"
                  >
                    <ChevronUp size={16} />
                  </button>
                  <button
                    onClick={() => void moveQuestion(i, 1)}
                    disabled={i === questions.length - 1}
                    className="text-fg-muted hover:text-fg disabled:opacity-20"
                  >
                    <ChevronDown size={16} />
                  </button>
                </div>

                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-2 mb-1">
                    <span className="text-fg-muted text-xs font-mono">Q{i + 1}</span>
                    <span className="px-1.5 py-0.5 rounded text-xs bg-raised text-fg-secondary">
                      {typeLabel[q.type]}
                    </span>
                    <span className="px-1.5 py-0.5 rounded text-xs bg-raised text-fg-secondary">
                      {q.grading_type}
                    </span>
                    <span className="text-fg-muted text-xs">{q.time_limit_seconds}s · {q.points_value}pts</span>
                  </div>
                  <p className="text-fg text-sm leading-relaxed">{q.prompt}</p>

                  {q.type === 'multiple_choice' && (
                    <div className="mt-2 space-y-1">
                      {((q.config['options'] as string[]) ?? []).map((opt, oi) => {
                        const pts = ((q.answer_data['answer_points'] as number[]) ?? [])[oi] ?? 0;
                        return (
                          <div key={oi} className="flex items-center gap-2 text-xs">
                            <span className={pts > 0 ? 'text-success-text' : 'text-fg-muted'}>
                              {pts > 0 ? '✓' : '○'}
                            </span>
                            <span className={pts > 0 ? 'text-fg' : 'text-fg-muted'}>{opt}</span>
                            {pts > 0 && <span className="text-fg-muted">({pts}pts)</span>}
                          </div>
                        );
                      })}
                    </div>
                  )}

                  {q.type === 'true_false' && (
                    <div className="mt-2 flex gap-4 text-xs">
                      {(['true', 'false'] as const).map((k) => {
                        const pts = (q.answer_data['answer_points'] as Record<string, number>)?.[k] ?? 0;
                        return (
                          <span key={k} className={pts > 0 ? 'text-success-text' : 'text-fg-muted'}>
                            {k.charAt(0).toUpperCase() + k.slice(1)}: {pts}pts
                          </span>
                        );
                      })}
                    </div>
                  )}

                  {q.type === 'fill_in_the_blank' && (
                    <div className="mt-2 text-xs text-fg-muted">
                      Accepted: {((q.answer_data['acceptedAnswers'] as string[]) ?? []).join(', ')}
                      {(q.answer_data['editDistance'] as number) > 0 && (
                        <span className="ml-2 text-fg-muted">(±{q.answer_data['editDistance'] as number} edit distance)</span>
                      )}
                    </div>
                  )}

                  {q.type === 'numeric_estimate' && (
                    <div className="mt-2 text-xs text-fg-muted">
                      Range {String(q.config['min'])} to {String(q.config['max'])}
                      {typeof q.config['unit'] === 'string' && q.config['unit'] ? ` ${q.config['unit']}` : ''}
                      {q.grading_type === 'ACCURACY' && (
                        <span className="ml-2 text-fg-secondary">
                          · Answer {String(q.answer_data['target'])} (full credit ±{String(q.answer_data['full_tolerance'])}
                          {q.answer_data['partial_tolerance'] !== undefined &&
                            `, partial ±${String(q.answer_data['partial_tolerance'])} for ${String(q.answer_data['partial_fraction'])} of the points`}
                          )
                        </span>
                      )}
                    </div>
                  )}

                  {q.type === 'image_labeling' && (
                    <p className="mt-2 text-xs text-fg-muted">
                      {((q.config['spots'] as unknown[]) ?? []).length} spots,{' '}
                      {((q.config['labels'] as unknown[]) ?? []).length} labels
                    </p>
                  )}

                  {q.type === 'multi_select' && (
                    <div className="mt-2 space-y-1">
                      {((q.config['options'] as string[]) ?? []).map((opt, oi) => {
                        const pts = ((q.answer_data['answer_points'] as number[]) ?? [])[oi] ?? 0;
                        const isCorrect = pts > 0;
                        return (
                          <div key={oi} className="flex items-center gap-2 text-xs">
                            <span className={isCorrect ? 'text-success-text' : pts < 0 ? 'text-danger-text' : 'text-fg-muted'}>
                              {isCorrect ? '✓' : pts < 0 ? '−' : '○'}
                            </span>
                            <span className={isCorrect ? 'text-fg' : 'text-fg-muted'}>{opt}</span>
                            {pts !== 0 && <span className="text-fg-muted">({pts > 0 ? '+' : ''}{pts}pts)</span>}
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>

                <div className="flex gap-1 shrink-0">
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => { setEditingId(q.id); setShowAddForm(false); }}
                  >
                    Edit
                  </Button>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => void deleteQuestion(q.id)}
                  >
                    <Trash2 size={14} />
                  </Button>
                </div>
              </div>
            )}
          </Card>
        ))}
      </div>
    </div>
  );
}
