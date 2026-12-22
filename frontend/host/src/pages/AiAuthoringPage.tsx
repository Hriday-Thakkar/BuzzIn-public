import { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { ArrowLeft, Ban } from 'lucide-react';
import { Button } from '../components/ui/button';
import { api } from '../lib/api';
import { editorPath, gamesPath, importPath, loadCourses } from '../features/ai-authoring/config';
import { generate, getAuthoringConfig, regenerate } from '../features/ai-authoring/authoringApi';
import { clearDraft, loadDraft, saveDraft } from '../features/ai-authoring/draftStorage';
import type { StoredDraft } from '../features/ai-authoring/draftStorage';
import GenerateForm, {
  DEFAULT_OPTIONS,
  toSource,
  validateForm,
} from '../features/ai-authoring/GenerateForm';
import type { FormValues } from '../features/ai-authoring/GenerateForm';
import ReviewScreen from '../features/ai-authoring/ReviewScreen';
import { buildBundle } from '../features/ai-authoring/questionModel';
import { ErrorBanner, InfoBanner, Pill } from '../features/ai-authoring/ui';
import type {
  ApiDraft,
  AuthoringConfig,
  CourseOption,
  Draft,
  DraftQuestion,
  Options,
  Usage,
} from '../features/ai-authoring/types';

let keyCounter = 0;
const newKey = () => `k${Date.now().toString(36)}${keyCounter++}`;

function toDraft(res: ApiDraft, previous?: Usage): Draft {
  const usage = previous
    ? {
        input_tokens: previous.input_tokens + res.usage.input_tokens,
        output_tokens: previous.output_tokens + res.usage.output_tokens,
        estimated_cost_usd: previous.estimated_cost_usd + res.usage.estimated_cost_usd,
      }
    : res.usage;
  return {
    ...res,
    usage,
    questions: res.questions.map((q) => ({ key: newKey(), question: q.question, meta: q.meta })),
  };
}

const isAbort = (err: unknown) => err instanceof DOMException && err.name === 'AbortError';
const message = (err: unknown, fallback: string) => (err instanceof Error ? err.message : fallback);

export default function AiAuthoringPage() {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const preselected = Number(params.get('course')) || null;

  const [config, setConfig] = useState<AuthoringConfig | null>(null);
  const [courses, setCourses] = useState<CourseOption[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [values, setValues] = useState<FormValues>({
    courseId: preselected,
    tab: 'text',
    text: '',
    file: null,
    options: DEFAULT_OPTIONS,
  });
  const [draft, setDraft] = useState<Draft | null>(null);
  // An unsaved draft left in this tab. Offered, never forced: opening the page means "new quiz".
  const [stored, setStored] = useState<StoredDraft | null>(null);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const abortRef = useRef<AbortController | null>(null);
  const savedRef = useRef(false);
  const headingRef = useRef<HTMLHeadingElement>(null);

  // Load config + courses, then restore an unsaved draft for this user, if any.
  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const [cfg, list] = await Promise.all([getAuthoringConfig(), loadCourses()]);
        if (!alive) return;
        setConfig(cfg);
        setCourses(list);
        setStored(loadDraft());
        if (list.length === 1) {
          setValues((v) => ({ ...v, courseId: v.courseId ?? list[0].id }));
        }
      } catch (err) {
        if (alive) setLoadError(message(err, 'Could not load AI authoring.'));
      } finally {
        if (alive) setLoading(false);
      }
    })();
    return () => {
      alive = false;
      abortRef.current?.abort();
    };
  }, []);

  // Mirror the draft to sessionStorage.
  useEffect(() => {
    if (draft && !savedRef.current) saveDraft({ draft, courseId: values.courseId, options: values.options });
  }, [draft, values.courseId, values.options]);

  // Warn before closing or reloading the tab with an unsaved draft.
  useEffect(() => {
    if (!draft) return;
    const handler = (e: BeforeUnloadEvent) => {
      if (savedRef.current) return;
      e.preventDefault();
      e.returnValue = '';
    };
    window.addEventListener('beforeunload', handler);
    return () => window.removeEventListener('beforeunload', handler);
  }, [draft]);

  // Move focus to the review heading when a draft first appears.
  const hasDraft = draft !== null;
  useEffect(() => {
    if (hasDraft) headingRef.current?.focus();
  }, [hasDraft]);

  const cleanOptions = useCallback(
    (o: Options): Options => ({ ...o, title_hint: o.title_hint?.trim() || null }),
    [],
  );

  async function runGenerate(sourceId?: string) {
    if (!config || values.courseId === null) return;
    const ac = new AbortController();
    abortRef.current = ac;
    setBusyKey(sourceId ? 'all' : 'generate');
    setError('');
    setNotice('');
    try {
      const res = await generate(
        values.courseId,
        cleanOptions(values.options),
        sourceId ? { sourceId } : toSource(values),
        ac.signal,
      );
      setDraft(toDraft(res, sourceId ? draft?.usage : undefined));
      setStored(null);
    } catch (err) {
      if (isAbort(err)) setNotice('Cancelled. The server may still finish the request in the background.');
      else setError(message(err, 'Generation failed.'));
    } finally {
      abortRef.current = null;
      setBusyKey(null);
    }
  }

  async function runRegenerate(key: string, feedback: string) {
    if (!draft || values.courseId === null) return;
    const index = draft.questions.findIndex((q) => q.key === key);
    if (index < 0) return;
    const ac = new AbortController();
    abortRef.current = ac;
    setBusyKey(key);
    setError('');
    setNotice('');
    try {
      const res = await regenerate(
        {
          source_id: draft.source_id,
          course_id: values.courseId,
          options: cleanOptions(values.options),
          question_index: index,
          current_question: draft.questions[index].question,
          feedback: feedback || undefined,
          existing_prompts: draft.questions.filter((q) => q.key !== key).map((q) => q.question.prompt),
        },
        ac.signal,
      );
      setDraft((d) =>
        d && {
          ...d,
          usage: {
            input_tokens: d.usage.input_tokens + res.usage.input_tokens,
            output_tokens: d.usage.output_tokens + res.usage.output_tokens,
            estimated_cost_usd: d.usage.estimated_cost_usd + res.usage.estimated_cost_usd,
          },
          questions: d.questions.map((q) =>
            q.key === key ? { key, question: res.question, meta: res.meta } : q,
          ),
        },
      );
    } catch (err) {
      if (!isAbort(err)) setError(message(err, 'Could not regenerate that question.'));
    } finally {
      abortRef.current = null;
      setBusyKey(null);
    }
  }

  function regenerateAll() {
    if (!draft) return;
    const edited = draft.questions.some((q) => q.edited);
    if (edited && !confirm('Regenerate all questions? Your edits to the current questions will be lost.')) return;
    void runGenerate(draft.source_id);
  }

  async function save() {
    if (!draft || values.courseId === null) return;
    setBusyKey('save');
    setError('');
    try {
      // Exactly what the Import JSON button does: a bundle file to the existing endpoint.
      const blob = new Blob([JSON.stringify(buildBundle(draft))], { type: 'application/json' });
      const form = new FormData();
      form.append('file', blob, 'ai-quiz.json');
      const result = await api.postForm<{ game_id: number }>(importPath(values.courseId), form);
      savedRef.current = true;
      clearDraft();
      navigate(editorPath(values.courseId, result.game_id), {
        state: { flash: `Saved “${draft.game.title.trim()}” with ${draft.questions.length} questions from AI.` },
      });
    } catch (err) {
      setError(message(err, 'Could not save the game.'));
      setBusyKey(null);
    }
  }

  function resumeStored() {
    if (!stored) return;
    setDraft(stored.draft);
    setValues((v) => ({ ...v, courseId: stored.courseId ?? v.courseId, options: stored.options }));
    setStored(null);
    setNotice('Restored your unsaved draft from this browser tab.');
  }

  function dropStored() {
    clearDraft();
    setStored(null);
  }

  function discard() {
    if (draft && !confirm('Discard this draft? It has not been saved.')) return;
    clearDraft();
    setDraft(null);
    setError('');
    setNotice('');
  }

  function goBack() {
    if (draft && !confirm('Leave without saving? Your draft stays in this browser tab until you discard it.')) return;
    navigate(gamesPath(values.courseId));
  }

  const updateQuestion = (item: DraftQuestion) =>
    setDraft((d) => d && { ...d, questions: d.questions.map((q) => (q.key === item.key ? item : q)) });

  const generating = busyKey === 'generate';

  return (
    <div className="p-4 sm:p-8 max-w-4xl">
      <button
        type="button"
        onClick={goBack}
        className="flex items-center gap-2 text-fg-secondary hover:text-fg text-sm mb-6 rounded focus:outline-none focus-visible:ring-2 focus-visible:ring-focus"
      >
        <ArrowLeft size={14} aria-hidden="true" /> Back to Games
      </button>

      <div className="flex flex-wrap items-center gap-3 mb-6">
        <h1 className="text-2xl font-bold text-fg">Generate a quiz with AI</h1>
        {config?.provider === 'mock' && <Pill>Demo mode (mock AI)</Pill>}
      </div>

      {loading ? (
        <p className="text-fg-secondary">Loading…</p>
      ) : loadError ? (
        <ErrorBanner>{loadError}</ErrorBanner>
      ) : !config || !config.enabled ? (
        <InfoBanner>AI quiz authoring is turned off on this server.</InfoBanner>
      ) : (
        <div className="space-y-4">
          {config.provider === 'mock' && !draft && (
            <InfoBanner>
              Demo mode: questions are built from your text by a simple built-in generator, not by Gemini. See the
              README to switch on the real model.
            </InfoBanner>
          )}
          {notice && <InfoBanner>{notice}</InfoBanner>}
          {draft ? (
            <ReviewScreen
              ref={headingRef}
              draft={draft}
              busyKey={busyKey}
              error={error}
              onGame={(patch) => setDraft((d) => d && { ...d, game: { ...d.game, ...patch } })}
              onQuestion={updateQuestion}
              onDelete={(key) =>
                setDraft((d) => d && { ...d, questions: d.questions.filter((q) => q.key !== key) })
              }
              onRegenerate={(key, fb) => void runRegenerate(key, fb)}
              onRegenerateAll={regenerateAll}
              onSave={() => void save()}
              onDiscard={discard}
            />
          ) : (
            <>
              {stored && (
                <div
                  role="region"
                  aria-label="Unsaved draft"
                  className="rounded-lg border border-accent-border bg-accent-soft px-4 py-3"
                >
                  <p className="text-sm text-fg font-medium">You have an unsaved AI draft in this tab.</p>
                  <p className="text-sm text-fg mt-1">
                    “{stored.draft.game.title}” with {stored.draft.questions.length} questions. Resume it, or start a
                    new quiz below (this removes the old draft).
                  </p>
                  <div className="flex flex-wrap gap-2 mt-3">
                    <Button type="button" size="sm" onClick={resumeStored} disabled={busyKey !== null}>
                      Resume draft
                    </Button>
                    <Button type="button" size="sm" variant="outline" onClick={dropStored} disabled={busyKey !== null}>
                      Discard it and start new
                    </Button>
                  </div>
                </div>
              )}
              <GenerateForm
                config={config}
                courses={courses}
                values={values}
                onChange={setValues}
                onSubmit={() => {
                  if (Object.keys(validateForm(values, config)).length === 0) void runGenerate();
                }}
                disabled={busyKey !== null}
                error={error}
              />
              {generating && (
                <div role="status" className="flex flex-wrap items-center gap-3 rounded-lg border border-line-strong bg-surface px-4 py-3">
                  <span className="text-sm text-fg">
                    Generating your draft… this can take up to a minute.
                  </span>
                  <Button type="button" variant="outline" size="sm" onClick={() => abortRef.current?.abort()}>
                    <Ban size={14} className="mr-1" aria-hidden="true" /> Cancel
                  </Button>
                </div>
              )}
            </>
          )}
        </div>
      )}
    </div>
  );
}
