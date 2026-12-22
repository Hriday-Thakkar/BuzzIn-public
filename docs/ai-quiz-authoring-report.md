# Buzzer Enhanced: what changed from the original

> **Note:** this report describes the standalone enhanced copy. In this repository the feature is merged with the final team version, where game management lives in the Host app only, so the **Generate with AI** button and page are in the Host app.

**Short version:** the original Buzzer (`buzzer-66`) has no AI. In `buzzer-enhanced` the only new
feature is **AI Quiz Authoring**. A host or admin gives it a PDF, a PowerPoint, a Word file, a text file, or pasted text. It
uses Gemini on Google Cloud Vertex AI to draft a quiz. The user reviews and edits the draft, and
saving creates an ordinary game. Nothing else about how the game runs has changed. Players, live
play, scoring, the database and all existing endpoints are untouched.

Everything below was found by diffing the two folders and by running the stack.

## 1. The feature, from the user's side

| Step | What the user sees |
|---|---|
| Entry point | A **Generate with AI** button on the Games page, in both the host app and the admin app. It opens a new page at `/games/generate`. |
| Give it material | Paste text, or upload a `.pdf`, `.pptx`, `.docx`, `.md` or `.txt` file (up to 5 MiB, 100 PDF pages or slides, 60,000 characters of text). |
| Choose options | Question count (default 10, max 30). Setting: **classroom** or **party**. Allowed types, each with an optional **At least N** box to guarantee a mix (for example at least 2 multi-select). Difficulty: easy, medium or hard. Grading mode: accuracy or completeness. An optional title hint. The target course. |
| Wait | A loading state with a **Cancel** button. A typical run takes 10 to 30 seconds. |
| Review the draft | One card per question, with a type badge, the prompt, the options (correct ones marked), a **confidence** label (high, medium or low), warnings, and a collapsible **Source excerpt** showing the line of your material the question came from. |
| Fix it | Per question: **Edit** (prompt, options, which are correct, numeric target and tolerance, accepted answers, points, time limit), **Regenerate** (with optional feedback such as "make it harder"), or **Delete**. For the whole draft: **Regenerate all**, and an editable title and description. |
| Save | **Save as game** creates a normal game in the chosen course and opens its question editor. Starting a room from it works as for any other game. |
| Start fresh | If you leave with an unsaved draft, coming back shows a **Resume draft** or **Discard it and start new** choice. The review screen has **Start over with a new quiz** at the top. |
| Cost | A footer line shows the model, the tokens used and an estimated cost. A typical 10 to 12 question generation from the 53-slide test PDF cost roughly $0.01. |

Question types it can generate: multiple choice, true/false, fill in the blank, multi-select and
numeric estimate. It does not generate image-labeling questions, because those need images.

## 2. How it was added (the architecture)

- **Two providers, chosen by `LLM_PROVIDER`.**
  - `vertex` calls Gemini (`gemini-3.5-flash-lite`) through the `google-genai` SDK. It signs in with
    your Google account (Application Default Credentials), so no API key is needed.
  - `mock` is free and needs no network. It builds questions straight from the text, so you can
    demo the whole flow without spending credit. It shows a **Demo mode (mock AI)** badge.
  - The code default is `mock`. If `vertex` is selected without a project id, the app logs a warning
    and starts in mock mode. It never switches silently during a request. If Vertex fails (not
    signed in, API disabled, quota, timeout), the user gets a clear error with the fix.
- **New backend endpoints**, under `/api/authoring`: `GET /config`, `POST /generate` and
  `POST /regenerate`. They require a login and a host or admin role. Players and guests get 403.
- **The draft lives only in the browser.** There is no new table and no migration. The extracted
  text is cached in Redis for 1 hour under a random id, so regenerating one question does not need
  a re-upload. Users can only use their own cached sources.
- **Saving reuses the existing import endpoints.** The reviewed draft is wrapped in the normal
  game JSON and posted exactly like the existing "Import JSON" button does. There is no second
  save path, so a generated game is validated by the same code as any other game.

## 3. Quality and safety controls

These matter because an AI will sometimes produce bad questions.

- **Every question is validated** with the same validator the import path uses. Invalid ones are
  never shown.
- **Grounding.** In classroom mode, each question must carry a quote that appears word for word in
  your material. Questions with a missing or fake quote are dropped. In party mode a missing quote
  is allowed, but the question is marked low confidence with a warning.
- **Repair loop.** If too few valid questions survive, the system asks the model again for only the
  missing count, up to 2 extra rounds (3 model calls in total). It never pads with invalid
  questions. If it still falls short, it says so, for example "7 of 10 requested questions could be
  generated and verified."
- **Extra guards**, added after testing on a real 53-slide actuarial lecture PDF:
  - drops fill-in questions whose answer appears in the question text;
  - drops fill-in questions whose answer is a formula or Greek-letter expression nobody can type on a phone;
  - drops reworded copies of a question about the same passage;
  - in classroom mode, drops numeric questions whose target number isn't in their own quote.
- **Prompt-injection defence.** Your material goes into a clearly marked data block, the closing
  marker is escaped if it appears in the text, and the instructions say the material is data and
  never instructions.
- **Abuse and cost controls.**
  - 20 generations per user per hour, counted in Redis.
  - 3 generations at once across the server, and 1 at a time per user.
  - A 60-second timeout per model call, and input size limits.
  - Generation is cancelled if the browser disconnects.
  - Logs hold ids, counts and token usage only. They never hold your text, prompts or answers, and
    never a project id or credential.
- **Text extraction.** Binary files are rejected, and so are encrypted or image-only PDFs. There is
  no URL fetching, so there is no way to make the server request an outside address.
  PowerPoint and Word files are read with the standard library only. The unzip is size-bounded
  (zip-bomb safe), and XML that declares entities is refused. Old `.ppt` and `.doc` files and
  password-protected Office files are rejected with a clear message.
- **Required mix.** "At least N of this type" is enforced by the pipeline, not just requested in
  the prompt. Slots stay reserved for a type that is still short, and the follow-up request asks
  only for the missing types. If the source cannot support a minimum, the draft is still filled
  with other questions and the review screen says which minimum was missed.

## 4. What changed in the codebase

**Modified existing files (small, additive):**

| File | Change |
|---|---|
| `backend/app/main.py` | Registers the new router and logs the provider status at startup. |
| `backend/app/config.py` | 14 new settings (`LLM_PROVIDER`, `LLM_MODEL`, the limits, and so on). |
| `backend/requirements.txt` | Adds `google-genai` and `pypdf`. |
| `docker-compose.yml` | Mounts your gcloud sign-in folder read-only into the backend. |
| `nginx/nginx.dev.conf` | A longer timeout and a larger body limit for `/api/authoring/` only. |
| `.env.template`, `README.md` | Documents the new settings, the two run modes, and the sign-in step. |
| host and admin `App.tsx` | Adds the `/games/generate` route. |
| host and admin `GamesPage.tsx` | Adds the **Generate with AI** button. |
| host and admin `QuestionEditorPage.tsx` | Shows a "saved" message after a generated game is saved. |
| host and admin `lib/api.ts` | `post` and `postForm` accept an abort signal, so Cancel works. |
| 13 `CLAUDE.md` files | Context files updated, as the repo's own rules require. |

**New files:**

| Area | What |
|---|---|
| Backend | `routers/ai_authoring.py` and the `services/ai_authoring/` package: `provider`, `mock_provider`, `vertex_provider`, `extraction`, `prompt`, `pipeline`, `schemas`, `service`, `rate_limit`, `source_store`, `cost`, `errors`. About 2,000 lines. |
| Frontend | `pages/AiAuthoringPage.tsx` and the `features/ai-authoring/` folder (form, review screen, question card, draft storage and so on), duplicated in host and admin as the repo already does for shared code. |
| Run modes | `docker-compose.mock.yml` (forces the free mock mode) and an empty `.gcloud-not-set-up/` folder so the compose mount always resolves. |
| Smoke test | `backend/scripts/ai_smoke_test.py`: generates 3 questions, then prints the provider, model, token counts, estimated cost and PASS or FAIL. It prints no secrets. |
| Docs | `docs/plans/ai-quiz-authoring.md` (the spec, with a revision log from its review) and 10 screenshots in `docs/ui/ai-authoring/`. |

**Not changed:** the player app, the Socket.io gateway, the database schema (no migration), and
every existing endpoint's behaviour. No existing test, doc or sample game was edited or removed.

## 5. Test numbers

| Suite | Original | Enhanced |
|---|---|---|
| Unit tests | 251 passed | **404 passed** (153 new, covering prompts, extraction including Office files, limits, the pipeline, per-type minimums and the Vertex provider with fake clients) |
| AI integration tests (mock stack) | none | 59 passed, 1 skipped (the live test, which only runs with `RUN_LIVE_AI=1`). Re-run together with the host-endpoint and numeric-estimate suites: 110 passed. |
| Live Gemini | none | Smoke test passed. The live integration test passed (1 test). A 5-question run, a 53-slide PDF run and a browser run through the UI all worked, and the saved game started a room. |
| Lint and types | passing | `ruff check`, `ruff format --check` and `tsc --noEmit` clean (host and admin re-run after the last UI fix) |
| Browser end-to-end | none | Passed in mock mode, including keyboard tab navigation, a narrow phone-width layout, and an accessibility scan with no violations |

## 6. Known limits (read before relying on it)

- **Review every card.** In the last real run, one question was arguably ambiguous: it asked which
  method estimates liabilities "directly using earned premiums and expected loss ratios", and the
  draft marked one method correct when a second also fits. That is what the review screen is for.
- **The type mix varies unless you set it.** All five types are on by default and the model picks
  the spread. Use the **At least** boxes to guarantee a minimum. A minimum the source cannot support
  (for example numeric questions from a deck with few numbers) is reported, not faked: on the
  53-slide test deck, asking for 2 numeric questions gave 1 and a note saying so.
- **Formula-heavy slides produce fewer fill-ins**, because formula answers are dropped on purpose.
- **Dark theme only.** The semantic light/dark theme isn't on this branch, so the new pages use the
  existing slate and indigo classes and look like the rest of the app. Light-theme screenshots
  don't exist.
- **16 failures and 2 errors in older integration tests** (`test_image_labeling.py`,
  `test_images.py`, `test_migration_course_scoping.py`). They connect straight to MySQL from the
  host and hit a MySQL 8 authentication error. They are unrelated to AI authoring. I couldn't
  re-run them on a clean original because git writes were off limits.
- **Real Gemini calls spend Google Cloud credit.** About 20 calls were used for verification, at
  roughly $0.003 to $0.014 each.
- **Everything is uncommitted** on the branch `docs/add-workflow-rules`. The ai_log hook added one
  commit (`373cbfb`) on its own, and I made no git writes.

## 7. Possible future improvements

- **Image questions.** Generate or pull images so image-labeling questions can be drafted too.
  They are left out today because they need images.
- **More input sources.** Scanned PDFs (OCR), speaker notes and headers from Office files, and
  importing from a URL or a Google Doc. URL fetching was left out on purpose and would need an
  SSRF-safe design first.
- **Drafts that follow the user.** Today a draft lives in one browser tab. Saving drafts on the
  server would allow resuming on another device, and sharing a draft with a co-host to review.
- **Background generation.** Run large jobs in the background with progress and a notification, so
  a long document doesn't hold a request open.
- **Streaming results.** Show questions as they are produced instead of all at once.
- **A second check on answers.** Have a second model pass verify each correct answer against its
  source quote, to catch ambiguous questions like the one noted above. Today only the quote is verified.
- **Better handling of math-heavy material.** Render formulas properly and allow formula answers in
  a typeable form, instead of dropping those questions.
- **Light theme.** Convert the new pages to the shared semantic theme once it is merged, and add
  light-theme screenshots.
- **Usage controls for admins.** Per-course or per-user budgets, a usage dashboard, and a choice of
  model per course.
- **Reuse and sharing.** Save generated quizzes to a shared library, and keep the source quote and
  confidence with the saved game so edits can be traced.

## 8. How to try it

```bash
# Real Gemini (sign in once on your machine; GOOGLE_CLOUD_PROJECT must be in .env)
gcloud auth application-default login
docker compose up -d --build
docker compose exec backend python scripts/ai_smoke_test.py   # should print PASS

# Free demo mode, no Google account
docker compose -f docker-compose.yml -f docker-compose.mock.yml up -d --build
```

Then open `http://localhost:8080/admin/` (or `/host/`), go to **Games**, and click **Generate with
AI**. Mock mode makes questions straight from your text, so use real mode to judge quality.
