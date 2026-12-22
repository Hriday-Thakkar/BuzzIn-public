# src/features/ai-authoring/

## Purpose

The "Generate with AI" feature (spec: `docs/plans/ai-quiz-authoring.md`), used by
`../../pages/AiAuthoringPage.tsx`. It lives in the Host app only; `config.ts` holds the
app-specific settings (course list, import endpoint, editor route).

## Contents

- **`types.ts`** — API and draft types, `TYPE_LABELS`.
- **`config.ts`** — app-specific settings. Save always posts to the EXISTING import endpoint
  (`/game/games/import?course_id=`).
- **`authoringApi.ts`** — `getAuthoringConfig`, `generate` (multipart; text, file or cached
  `source_id`), `regenerate`; both take an `AbortSignal`.
- **`questionModel.ts`** — pure helpers. The editor edits INPUTS (correct flags, target, tolerances);
  `fromForm` rebuilds `answer_data` with the same integer-split and clamp rules as the server, so an
  edited question stays valid. `buildBundle` emits only import-format fields.
- **`draftStorage.ts`** — `sessionStorage` mirror keyed by the user id in the JWT.
- **`GenerateForm.tsx`** (also the per-type "At least" minimums, mirrored from `GenerationOptions.min_per_type`;
  accepts .pdf/.pptx/.docx/.md/.txt), **`ReviewScreen.tsx`**, **`QuestionCard.tsx`**, **`ui.tsx`** — the screens.

## How it fits in

Backend: `/api/authoring/{config,generate,regenerate}`. Uses the semantic theme tokens (`frontend/shared/theme/`) and the same
`Button`/`Card`/`Input` primitives as the rest of the app, so it follows light and dark.

## Gotchas

- **`answer_data` is never hand-edited**; change `questionModel.ts` and the server's `build_question`
  together or edited questions and generated ones will disagree.
- **No `useBlocker`** (`BrowserRouter`): only `beforeunload` and the page's own Back/Discard confirm.
