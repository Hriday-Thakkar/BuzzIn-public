import { forwardRef } from 'react';
import { RefreshCw, Save, Undo2 } from 'lucide-react';
import { Button } from '../../components/ui/button';
import { Input } from '../../components/ui/input';
import QuestionCard from './QuestionCard';
import { controlClass, ErrorBanner, InfoBanner, Label } from './ui';
import { validateGame, validateQuestion } from './questionModel';
import type { Draft, DraftQuestion } from './types';

interface Props {
  draft: Draft;
  /** The key of the question being regenerated, 'all', 'save', or null when idle. */
  busyKey: string | null;
  error: string;
  onGame: (patch: Partial<Draft['game']>) => void;
  onQuestion: (item: DraftQuestion) => void;
  onDelete: (key: string) => void;
  onRegenerate: (key: string, feedback: string) => void;
  onRegenerateAll: () => void;
  onSave: () => void;
  onDiscard: () => void;
}

const ReviewScreen = forwardRef<HTMLHeadingElement, Props>(function ReviewScreen(
  { draft, busyKey, error, onGame, onQuestion, onDelete, onRegenerate, onRegenerateAll, onSave, onDiscard },
  headingRef,
) {
  const busy = busyKey !== null;
  const gameErrors = validateGame(draft.game);
  const invalid = draft.questions.filter((q) => validateQuestion(q.question).length > 0).length;
  const canSave = !busy && draft.questions.length > 0 && gameErrors.length === 0 && invalid === 0;
  const tokens = draft.usage.input_tokens + draft.usage.output_tokens;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 ref={headingRef} tabIndex={-1} className="text-xl font-bold text-fg focus:outline-none">
            Review your draft
          </h2>
          <p className="text-sm text-fg-secondary mt-1">
            {draft.questions.length} of {draft.requested} requested questions. Nothing is saved until you click
            “Save as game”.
          </p>
        </div>
        <Button type="button" variant="outline" size="sm" onClick={onDiscard} disabled={busy}>
          <Undo2 size={14} className="mr-1" aria-hidden="true" />
          Start over with a new quiz
        </Button>
      </div>

      {error && <ErrorBanner>{error}</ErrorBanner>}
      {draft.notes.length > 0 && (
        <InfoBanner>
          <ul className="list-disc pl-5 space-y-0.5">
            {draft.notes.map((n) => (
              <li key={n}>{n}</li>
            ))}
          </ul>
        </InfoBanner>
      )}

      <section aria-label="Game details" className="rounded-xl border border-line bg-surface p-4 sm:p-5 space-y-3">
        <div>
          <Label htmlFor="ai-game-title">Game title</Label>
          <Input
            id="ai-game-title"
            value={draft.game.title}
            maxLength={255}
            disabled={busy}
            onChange={(e) => onGame({ title: e.target.value })}
          />
        </div>
        <div>
          <Label htmlFor="ai-game-desc">Description</Label>
          <textarea
            id="ai-game-desc"
            rows={2}
            maxLength={5000}
            className={controlClass}
            value={draft.game.description}
            disabled={busy}
            onChange={(e) => onGame({ description: e.target.value })}
          />
        </div>
        <div className="max-w-[10rem]">
          <Label htmlFor="ai-game-max">Max players</Label>
          <Input
            id="ai-game-max"
            type="number"
            min={1}
            max={500}
            value={draft.game.max_players}
            disabled={busy}
            onChange={(e) => onGame({ max_players: Math.min(500, Math.max(1, Number(e.target.value) || 1)) })}
          />
        </div>
      </section>

      <ol className="space-y-4" aria-label="Draft questions">
        {draft.questions.map((item, i) => (
          <QuestionCard
            key={item.key}
            index={i}
            item={item}
            busy={busy}
            regenerating={busyKey === item.key}
            onChange={onQuestion}
            onDelete={() => onDelete(item.key)}
            onRegenerate={(fb) => onRegenerate(item.key, fb)}
          />
        ))}
      </ol>
      {draft.questions.length === 0 && (
        <InfoBanner>All questions were deleted. Regenerate to get a new draft.</InfoBanner>
      )}

      {(gameErrors.length > 0 || invalid > 0) && (
        <ErrorBanner>
          {[...gameErrors, ...(invalid ? [`${invalid} question(s) need fixing before you can save (marked in red).`] : [])].join(' ')}
        </ErrorBanner>
      )}

      <div className="flex flex-wrap items-center gap-3">
        <Button type="button" onClick={onSave} disabled={!canSave}>
          <Save size={16} className="mr-2" aria-hidden="true" />
          {busyKey === 'save' ? 'Saving…' : 'Save as game'}
        </Button>
        <Button type="button" variant="outline" onClick={onRegenerateAll} disabled={busy}>
          <RefreshCw size={16} className="mr-2" aria-hidden="true" />
          {busyKey === 'all' ? 'Regenerating…' : 'Regenerate all'}
        </Button>
        <Button type="button" variant="ghost" onClick={onDiscard} disabled={busy}>
          <Undo2 size={16} className="mr-2" aria-hidden="true" />
          Discard draft
        </Button>
      </div>

      <p className="text-xs text-fg-muted border-t border-line pt-3">
        {draft.provider === 'mock'
          ? 'Demo mode: the built-in mock AI wrote these questions. No Google Cloud call was made and no tokens were used.'
          : `Model ${draft.model} · ${tokens.toLocaleString()} tokens used · estimated cost $${draft.usage.estimated_cost_usd.toFixed(4)} (an estimate from list prices)`}
      </p>
    </div>
  );
});

export default ReviewScreen;
