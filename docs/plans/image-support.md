# Image Support in Questions (T8)

Owner: Partner 2 (amiah). Status: design, not yet implemented. Requirements: `instructions.md` §T8.
Related: §T7 (canvas question type; its doc builds on the canvas contract in this one) and
`docs/plans/host-admin-restructure.md` (T4: course-scoped games and the Host management shell).

> **Note for implementers: the context docs lag the code here.** On `main`, the context docs for
> `backend/app/routers/`, `backend/app/services/` (and `backend/app/schemas/`, until the
> `docs/sync-models-schemas-context` MR merges) still describe question CRUD and game import/export
> as living in `routers/admin.py` (e.g. `_SUPPORTED_IMPORT_VERSION`). Since T4 MR2 they live in
> `services/game_service.py`: `create_question`, `update_question`, `export_game_bundle`,
> `create_game_with_questions`, `assert_game_not_live`, `_sanitize_prompt`, `GAME_BUNDLE_VERSION`.
> **Trust the code.** Likewise, `postForm` and `downloadFetch` exist in the Host app's
> `src/lib/api.ts` only after T4 MR3 merges.

## 1. Problem

Questions today are text only. T8 requires that images can be:
1. **uploaded** through the admin or host interface and **stored entirely in the database** (not on
   disk, not in a file store);
2. shown in a **question prompt** alongside its text;
3. used as **question options** (e.g. multiple choice where the choices are pictures);
4. **placed on a canvas-type question** (T7), e.g. "click the right region of this image";
5. **viewed, replaced, and deleted** through the interface.

"Image support" is therefore not just a file upload. It touches storage, validation, serving,
question structure, gameplay on three apps, the session report, export/import, authoring UI and
authorization.

## 2. Scope

**In scope:**
- the image library: storage, upload, list, replace, delete;
- serving images to browsers;
- image references in questions (prompt image, option images, and the image side of canvas
  questions);
- rendering on the host and player during play and on the recap screens;
- images in the session report and in game export/import;
- editor support in the Host app;
- making existing editors safe for image questions;
- the structural-validation fix for question updates, which image references depend on;
- tests (T5).

**Out of scope:**
- the canvas question type's interaction, answer regions and scoring (T7, which builds on §10);
- theming of the new UI (T9, also Partner 2);
- an Admin-app image page (see §20, "admin interface");
- recovering the player's results screen after a refresh (pre-existing; see §12, "Refresh and
  reconnect");
- client-side telemetry (the repo has none).

## 3. Current Architecture

All verified against source on `main`.

- **Questions** (`backend/app/models/game.py`): `Question.config` and `Question.answer_data` are
  free-form JSON. Structure is enforced only by `QuestionCreate.validate_structure`
  (`backend/app/schemas/admin.py`). `QuestionUpdate` has **none** of that validation, so a `PUT`
  can save a question in a shape that crashes scoring (schemas gotcha 1).
- **Question CRUD** is shared by the admin and host routers through `services/game_service.py`
  (`create_question`, `update_question`, …). Access goes through
  `assert_host_can_use_course` / `assert_host_can_use_game` (ADMIN bypasses both), plus the
  live-session guard `assert_game_not_live` (409).
- **Prompts** pass through `game_service._sanitize_prompt` (`bleach`, only `b`/`i`/`br`/`u`
  allowed), so an `<img>` in a prompt is silently removed. Images can't be inline HTML.
- **Options:** `config.options` is a list of strings, and **14 files** read it as strings:
  - `websocket/gateway.py`, `services/report_service.py`, `schemas/admin.py`;
  - the question/results/game-over pages in all three frontends;
  - `scripts/seed_demo.py`, `scripts/simulate_players.py`, `scripts/smoke_test_websocket.py`;
  - `tests/integration/engine/scoring.py` and
    `tests/integration/scenarios/{all_question_types,edge_cases}.py`.
- **Gameplay payloads:**
  - `_question_payload` (`websocket/gateway.py`) sends `q.config` as-is in `new_question`;
  - `question_results` carries no config;
  - the game-over summaries (`get_player_question_summary` / `get_host_question_summary`)
    return each question's full config.
- **Asset/file handling:** none exists. The only uploads today are game JSON import and the
  roster (sent as rows). There's no binary storage and no image library.
- **Auth for browser-loaded resources:** browsers send no `Authorization` header with
  `<img src>`, and the backend's `access_token` cookie fallback is never set
  (`backend/app/common/CLAUDE.md`). All three apps send a Bearer token from `localStorage` on
  fetches only.
- **Process model:** one uvicorn process serves HTTP and every live Socket.io room
  (`backend/app/main.py`, `asgi_app`). The DB pool is SQLAlchemy's default, 5 + 10 overflow
  (`backend/app/database.py`). Redis is capped at 512 MB.
- **Request limits:** `nginx/nginx.dev.conf` sets no `client_max_body_size`, so Nginx rejects
  bodies over its 1 MB default with a 413.
- **Errors:** `BuzzerError` subclasses become `{"error", "message"}`; Pydantic 422s become
  `{"error": "VALIDATION_ERROR", "detail": [...]}`. All three frontend `api.ts` clients read only
  `detail`, so most messages show as "HTTP <status>".
- **Editors:** `frontend/admin/src/pages/QuestionEditorPage.tsx` rebuilds `config` from form state
  on save (`buildMcPayload` → `{ options: options.map(o => o.text) }`). T4 MR3 ports it to the
  Host app unchanged.
- **Export/import:** bundle `version: 1`; `import_game` is duplicated in `routers/game.py` and
  `routers/admin.py`.
- **Tests:**
  - `tests/integration/` runs against the Docker stack;
  - `tests/unit/` (e.g. `test_auth.py`) runs without Docker;
  - there are no frontend tests.

## 4. Requirements

| # | T8 requirement | Where it's designed | How it's tested |
|---|---|---|---|
| R1 | Upload through admin or host, stored in the DB | §6, §7, §11; admin access via the Host app (§14) | MR A upload/format/size/auth tests (§18) |
| R2 | Image in a question prompt | §9, §12 | MR A shape tests; MR B end-to-end game |
| R3 | Image as a question option | §9, §12 | MR A shape tests; MR B end-to-end game |
| R4 | Image placed on a canvas question | §10 (image-side contract); T7 implements it | T7 canvas MR (aspect-ratio lock, rendering) |
| R5 | View, replace, delete | §8, §11, §12 (ImagesPage) | MR A replace/delete tests; MR C manual check |

**Derived requirements** (from the code and the constraints above):
- no image bytes in questions, sockets or Redis;
- live games must not be slowed down by image traffic or processing;
- existing question types and version-1 game files keep working;
- no editor may silently delete image references.

## 5. Proposed Architecture

A **course-scoped image library** in MySQL. Questions reference images **by ID** inside
`Question.config`. Browsers load images from **one public, cacheable endpoint** keyed by an
unguessable UUID.

| Decision | Choice |
|---|---|
| Where bytes live | A new `images` table in MySQL (`MEDIUMBLOB`), one row per image |
| Upload size | Up to 10 MB raw and 50 MP (ordinary phone photos fit); at most 2 MB once stored |
| Stored size | Downscaled to at most 1600 px on the longest side, typically 150–400 KB |
| Storage limit | 200 MB of images per course (`IMAGE_COURSE_QUOTA_BYTES`) |
| Who owns an image | A **course**: an image library reusable across that course's games |
| Who can manage images | Anyone who passes `game_service.assert_host_can_use_course` (course HOSTs; ADMIN for every course) |
| How browsers load an image | `GET /api/images/{image_id}`, **no authentication**. The random UUID is the secret (a capability URL) |
| How questions reference images | Image IDs in `Question.config`. No image bytes in questions, sockets or Redis |
| Image options | `config.option_image_ids`, a list **parallel to** `config.options`, which stays a list of strings |
| Replace | Keeps the same ID, so every question using the image shows the new one, including old reports |
| Delete | Refused (409) while any question in the course references the image |
| Export/import | Bundle `version: 2` embeds images as base64. Version-1 files still import |
| Session report HTML | Embeds downscaled images as `data:` URIs, so the file stays standalone |

```text
Host editor ──upload──▶ POST /api/game/courses/{c}/images ──▶ image_service.validate_and_normalize ──▶ images (MySQL)
Host editor ──save────▶ PUT  /api/game/games/{g}/questions/{q}  config.prompt_image_id / option_image_ids
Gateway     ──new_question {config with IDs}──▶ host + players
Browsers    ──GET /api/images/{id}──▶ LRU cache ─miss─▶ short DB session ──▶ bytes (+ETag)
```

## 6. Storage/Data Model

New model `Image` in a new file `backend/app/models/image.py`, table `images`:

| Column | Type | Notes |
|---|---|---|
| `id` | `String(36)`, PK | Lowercase UUIDv4 (`str(uuid.uuid4())`), generated server-side. Also the public handle in URLs |
| `course_id` | `Integer`, FK `courses.id`, NOT NULL, indexed | No `ondelete` (no course-delete path exists; same as `games.course_id`) |
| `filename` | `String(255)`, NOT NULL | The uploader's filename, reduced to its basename, for display only |
| `content_type` | `String(50)`, NOT NULL | One of `image/png`, `image/jpeg`, `image/webp`, `image/gif`. Detected by the server, never taken from the client |
| `data` | `LargeBinary` with a MySQL `MEDIUMBLOB` variant, NOT NULL, **deferred** | Loaded only when the bytes are actually needed |
| `size_bytes` | `Integer`, NOT NULL | Size of the stored (re-encoded) bytes |
| `width`, `height` | `Integer`, NOT NULL | Pixel size after orientation correction. The canvas contract (§10) relies on these |
| `sha256` | `String(64)`, NOT NULL | Hex digest of `data`. Used as the HTTP `ETag` and part of the cache key |
| `created_by` | `String(36)`, FK `users.id`, **`ondelete="SET NULL"`**, nullable | `SET NULL` so `DELETE /api/admin/users/{id}` keeps working |
| `created_at` / `updated_at` | `DateTime`, `server_default=func.now()`; `updated_at` also set on replace | |

- Register the model in `backend/app/models/__init__.py`, after `Course`.
- Migration `backend/app/migrations/versions/005_images.py` (revision `"005"`, down revision
  `"004"`). It creates the table, and `downgrade()` drops it.
  - **The downgrade drops every stored image**; say so in a comment in the file.
  - If another migration lands on `main` first, renumber at merge time: the next free number,
    with `down_revision` pointing at the current head.
- Write the `MEDIUMBLOB` explicitly in the migration
  (`sa.LargeBinary().with_variant(mysql.MEDIUMBLOB(), "mysql")`); autogenerate would produce a
  64 KB `BLOB`.
- **Deferral is required:** listing a course's images must never load the bytes. Use
  `mapped_column(..., deferred=True)`, and use `undefer(Image.data)` only in the serve, report
  and export paths.
- **Async pitfall:** with the async engine, reading `image.data` on a row loaded without
  `undefer(Image.data)` does **not** lazy-load. It raises `MissingGreenlet`, which surfaces as a
  500. Every path that needs the bytes must request them in the query itself.
- **Why lowercase IDs:** `images.id` uses MySQL's default case-insensitive collation (none is set
  in the migrations or MySQL config). A lookup would accept `ABC…` while the Python-side
  reference scan compares strings exactly and would miss it, so a referenced image could be
  deleted. IDs are therefore always generated lowercase, and references must match the lowercase
  `UUID_RE` (§13).

## 7. Upload Flow

```text
POST /api/game/courses/{c}/images (multipart "file")
  → require_user → assert_host_can_use_course(c)
  → usage = SUM(size_bytes) for course c
  → await db.commit()        (release the pooled connection before any Pillow wait)
  → raw = await file.read()
  → async with PILLOW_SLOTS: img = await run_in_threadpool(validate_and_normalize, raw, filename)
  → check_course_quota(usage, img.size_bytes, 0, QUOTA)
  → INSERT images row (id = uuid4, created_by = user) → 201 ImageResponse
  → log "image_uploaded"
```

`validate_and_normalize(raw: bytes, filename: str) -> NormalizedImage`
(`content_type`, `data`, `width`, `height`, `sha256`, `size_bytes`, `filename`) in a new
`backend/app/services/image_service.py`. It's shared by upload, replace and bundle import.

**Two size limits, for two different things** (both new settings in `backend/app/config.py`):
- `IMAGE_MAX_UPLOAD_BYTES` (default `10 * 1024 * 1024`) limits the **raw upload**. It's generous
  on purpose: an ordinary 12–24 MP phone JPEG is 3–6 MB raw but is stored at a few hundred KB
  after the downscale (pipeline step 7). A 2 MB raw limit would reject the very photos the
  downscale exists for.
- `IMAGE_MAX_BYTES` (default `2 * 1024 * 1024`) limits the **stored, re-encoded** bytes (pipeline
  step 9, rule R-e).

In this section, **"pipeline step N"** means the numbered pipeline below, and **"rule R-x"** means
the detailed rules after it.

**The pipeline, in exactly this order.** The detailed rules for each stage follow; the order is
binding.

```text
1. raw size check (≤ IMAGE_MAX_UPLOAD_BYTES)                                  rule R-a
2. on the RAW BYTES, before Image.open: HEIC sniff (ftyp brand)               rule R-b
   then Image.open (header only) → format check → pixel-count check → animation check
3. JPEG only: img.draft("RGB", (3200, 3200))
4. img.load()
5. img = ImageOps.exif_transpose(img)   ← returns a NEW image; BEFORE any conversion or resize, so orientation is applied
                                       while the EXIF is still attached; read width/height after this
6. mode conversion (P/LA → RGBA or RGB, CMYK → RGB)                          rule R-c
7. img.thumbnail((1600, 1600), LANCZOS)                                       rule R-c
8. img.info = {}; save to bytes in the original format with the settings in   rule R-d
   rule R-d, passing no exif= and no icc_profile=
9. stored-size check (≤ IMAGE_MAX_BYTES); compute sha256                      rule R-e
   GIF: pipeline steps 3 and 5–8 are skipped; the original bytes are stored (step 9 still applies).
Steps 2–8 run inside one try block (see "Exceptions" below).
```

The mode conversion (pipeline step 6) and the thumbnail (step 7) build new image objects, which
may not keep the EXIF. Transposing first is what stops phone photos from being stored sideways.

**Exceptions.** Wrap pipeline steps 2–8 (**the save in step 8 included**) in one `try`, and map
each of these to `UnsupportedMediaError` (415) with the generic or the pixel message:
- `PIL.UnidentifiedImageError`: not an image Pillow can read;
- `PIL.Image.DecompressionBombError`;
- `OSError`: truncated or corrupt data;
- `SyntaxError`: some plugins raise it on malformed headers;
- `ValueError`: e.g. PNG's "Decompressed Data Too Large" for oversized text/ICC chunks, or a
  mode the encoder rejects;
- `struct.error`, `IndexError`, `EOFError`: malformed or short files in various plugins.

After those, a **final `except Exception`** also maps to 415, but first calls
`logger.exception("image_pipeline_unexpected", filename=...)`. That makes "nothing in the
pipeline surfaces as a 500" a guarantee rather than a hope. Trade-off: a real bug in our own
pipeline code would show up as a 415 instead of a 500. The `logger.exception` keeps it visible in
the logs, and reviewers should know this catch-all exists.

**No `warnings` filter.** Don't use `warnings.simplefilter` or `catch_warnings` to turn Pillow's
`DecompressionBombWarning` into an error. Warning filters are process-global and not thread-safe,
and two Pillow jobs run in parallel threads. Instead:
- set `Image.MAX_IMAGE_PIXELS = 50_000_000` **once at module import** in `image_service`, so
  Pillow itself raises `DecompressionBombError` far above the limit;
- rely on the explicit header check (rule R-b) to reject anything over 50 MP before `load()`.

**R-a. Raw size before decoding.** If `len(raw) > IMAGE_MAX_UPLOAD_BYTES`, raise
`PayloadTooLargeError` (413): "Image is larger than 10 MB."

**R-b. Identify and check the image** (new dependency `Pillow` in `backend/requirements.txt`).
Every rejection in this rule raises `UnsupportedMediaError` (415).
   - **HEIC first, on the raw bytes.** Without the `pillow-heif` plugin, `Image.open` raises
     `UnidentifiedImageError` on a HEIC file, so any check placed after it would never run. Before
     `Image.open`, check whether `raw[4:8] == b"ftyp"` and `raw[8:12]` is one of `heic`, `heix`,
     `heim`, `heis`, `hevc`, `mif1`, `avif`. If so, say "HEIC/AVIF isn't supported. Export the
     photo as JPEG or PNG and upload that." (`mif1` is also used by AVIF files, so the message
     names both.)
   - **Formats:** only `PNG`, `JPEG`, `WEBP`, `GIF`. Anything else, including SVG (which can carry
     script; Pillow can't open it anyway) and an undecodable file, is rejected. Generic message:
     "Unsupported image. Upload a PNG, JPEG, WebP or GIF."
   - **Pixel cap.** `Image.open` reads only the header. Before `load()`, reject
     `width * height > 50_000_000` with "Image is too large (over 50 megapixels). Resize it and
     try again."
     - 50 MP admits any current phone photo (e.g. 24 MP at 5712×4284) and still stops
       decompression bombs (a small file that expands to a huge image).
     - Pillow's `MAX_IMAGE_PIXELS` alone can't be relied on: it only *warns* above its limit and
       raises only above twice it. That's why this explicit check exists.
   - **JPEG at reduced scale.** Before `load()`, call `img.draft("RGB", (3200, 3200))`. Pillow
     then decodes at ½, ¼ or ⅛ scale while staying at least 3200 px (twice the target), so a
     24 MP photo is never decoded at full size.
   - **Animation only for GIF.** A non-GIF with `getattr(img, "is_animated", False)` (animated
     WebP, APNG) is rejected with "animation is only supported for GIF", because re-saving would
     silently keep only the first frame. Use `is_animated`, **not** `n_frames`: for GIF,
     `n_frames` seeks through every frame, so a GIF with thousands of tiny frames would be a cheap
     CPU attack. `is_animated` only checks whether a second frame exists. GIFs are never iterated
     frame by frame (they're stored as uploaded, and the report uses frame 0).

**R-c. Downscale** to at most 1600 px on the longest side (`Image.thumbnail`, LANCZOS). This runs
**after** `exif_transpose` (pipeline steps 5–7).
   - **Image modes first: one rule for every non-GIF.** Pillow resizes some modes (palette `P`,
     bilevel `1`) with nearest-neighbour whatever filter you ask for, and files arrive in many
     modes (`P`, `PA`, `1`, `LA`, `I;16`, `I`, `CMYK`, `YCbCr`, `RGBX`, …). So, in order:
     1. **16-bit first** (`I;16`, `I;16B`, `I;16L`, `I`): scale to 8-bit `L` with
        `img.point(lambda v: v / 256)` before converting. Depending on the Pillow version,
        `convert` from 16-bit can *clip* values instead of scaling them, which turns a 16-bit
        greyscale image almost entirely white.
     2. If the mode is now in {`RGB`, `RGBA`, `L`}, keep it.
     3. Otherwise convert to `RGBA` if the image has an alpha channel (`"A" in img.getbands()`)
        or `"transparency" in img.info`, else to `RGB`.
     4. If the output format is JPEG, force `RGB` last (JPEG has no alpha).
   - A GIF over 1600 px is rejected (415) instead of resized, because resizing would drop its
     frames.
   - Why: up to 150 phones download each image at the same moment over classroom wifi.

**R-d. Re-encode and strip all metadata.** Phone photos carry GPS EXIF.
   - Orientation was fixed by `exif_transpose` at pipeline step 5, before conversion and resize,
     and `width`/`height` are read after it, so they match what browsers display.
   - **Clear `img.info = {}` before saving** and pass no `exif=` or `icc_profile=`. `thumbnail()`
     works in place and `exif_transpose` leaves the rest of the EXIF (GPS included) in
     `img.info`, and some Pillow save plugins fall back to `img.info` depending on version. So
     "don't pass `exif=`" alone isn't a guarantee.
   - **Everything is stripped, including the ICC colour profile.** That's the user's decision: the
     smallest files and the simplest rule. The accepted cost is that some wide-gamut photos (e.g.
     iPhone Display-P3) look slightly less saturated; see §20.
   - Re-encode in the original format:
     - **JPEG:** `RGB`, quality 90;
     - **PNG:** `optimize=True`;
     - **WebP:** lossless if the raw file is lossless WebP, otherwise lossy quality 90. Detect
       lossless from the raw bytes, because Pillow's reader doesn't reliably expose it in
       `img.info`. **Walk the RIFF chunks:** start at offset 12, read a 4-byte chunk id and a
       4-byte little-endian size, skip `size` bytes plus one padding byte if `size` is odd, and
       repeat until the end or a `VP8L` chunk is found. Checking only `raw[12:16]` would miss
       extended-format files: a lossless WebP with alpha or metadata starts with a `VP8X` chunk,
       and its `VP8L` chunk comes later. Stop safely if a size runs past the end.
   - **GIF:** stored as uploaded, so animation survives. It isn't re-encoded and its metadata
     isn't stripped; GIF has no EXIF block.

**R-e. Stored size.** If the re-encoded bytes exceed `IMAGE_MAX_BYTES`, raise 413: "Image is still
over 2 MB after resizing. Try saving it as JPEG."

**R-f. Filename.** Split on **both** `/` and `\` and take the last part (browsers on Windows can
send `C:\fakepath\x.png`, and `os.path.basename` on Linux won't split `\`). Remove control
characters and truncate to 255 characters. If the result is empty or the field is missing, use
`"image"`.

**Per-course quota.** Checked by the upload, replace and import callers, not inside the pure
function above.
- Use a **pure function** in `image_service` so it can be unit-tested without an app or DB:
  `check_course_quota(usage: int, new_size: int, old_size: int, limit: int) -> None`.
  It raises `PayloadTooLargeError` ("This course's image library is full: X MB of 200 MB used.")
  when `usage - old_size + new_size > limit`.
- Callers pass:
  - `usage`: one `SUM(size_bytes)` query for the course;
  - `old_size`: 0 for uploads and imports, the replaced image's size for a replace;
  - `new_size`: for an import, the combined size of every bundle image it will create.
- `limit` comes from `IMAGE_COURSE_QUOTA_BYTES` (default `200 * 1024 * 1024`). Without a quota,
  one course could fill the MySQL volume every course shares.
- **Concurrency is accepted:** two simultaneous uploads can both pass the check and exceed the
  quota by at most one stored image each (≤ 2 MB). No row lock is taken.

**Run it off the event loop.** Pillow is CPU-bound, from tens of milliseconds to seconds. It would
freeze every live room's timers and answer handling if run on the event loop, so callers use
`await run_in_threadpool(validate_and_normalize, raw, filename)` (`starlette.concurrency`).

**Limit concurrent Pillow work.**
- The threadpool alone allows about 40 parallel decodes, and a 50 MP RGBA decode needs about
  200 MB. A burst of uploads could run the shared backend container out of memory mid-game.
- So a module-level `PILLOW_SLOTS = asyncio.Semaphore(2)` in `image_service` wraps every Pillow
  call (`async with PILLOW_SLOTS: await run_in_threadpool(...)`): upload, replace, import, and
  the report downscaling.
- Accepted cost: bursts queue, each job typically well under a second.

**Release the DB connection before waiting on `PILLOW_SLOTS`.** `get_db`
(`backend/app/database.py`) commits only after the handler returns, and the session keeps its
pooled connection from its first query (the auth and ownership checks) until then. A handler that
waits on `PILLOW_SLOTS` while holding it could drain the 5 + 10 pool with about 15 queued uploads,
stalling answer recording in live rooms. So every handler that does Pillow work follows this
order:
1. auth/ownership checks and any reads it needs (e.g. the replaced row's size and dimensions, the
   quota usage);
2. **`await db.commit()`**, which returns the connection to the pool. `expire_on_commit=False`, so
   `user` and loaded rows stay usable;
3. `async with PILLOW_SLOTS: await run_in_threadpool(...)`;
4. the writes (the session checks out a connection again automatically), then the explicit
   commit and cache eviction where required (§8, §11).

This applies to upload, replace, bundle import and the report.

**Nginx:** add `client_max_body_size 25m;` to the `location /api/` block in
`nginx/nginx.dev.conf`. That covers a 10 MB raw upload and a v2 bundle with several images; the
real limits are the backend checks.

## 8. Image Management Flow

All management endpoints are under `/api/game/courses/{course_id}/images` (§11). Each starts with
`require_user`, then `game_service.assert_host_can_use_course(db, user, course_id)`.

**List.**
- Metadata only, newest first, never loading the bytes.
- Each item's `reference_count` is the number of **distinct questions** that use the image. A
  question using the same image as its prompt and as an option counts once, matching the UI label
  "used by N questions".
- Computed by **one** scan of the course's questions per request, building `{image_id: count}`.
  Don't run `find_references` once per image, which would be O(images × questions).
- In the `POST` response `reference_count` is always 0. In the `PUT` response it's the number of
  distinct `question_id`s in the `find_references` result the handler already has (step 2
  below). No extra scan.

**Replace** (`PUT`, same ID), in order. The checks that need no new bytes run first, so a blocked
replace never waits for Pillow:
1. Load the image row (404 if missing or in another course), its current size and dimensions,
   and the course's quota usage. Then `refs = find_references(...)`.
2. For each distinct `game_id` in `refs`, call
   `game_service.assert_game_not_live` (409 while a referencing game has a LOBBY or IN_PROGRESS
   session). A LOBBY room is never abandoned automatically (see `models/CLAUDE.md`), so a
   forgotten lobby blocks replace indefinitely. The image-specific 409 message therefore says
   what to do: "This image is used by a game with an open session (room <code>). End or delete
   that session first (Host Home → Active Sessions)." Wrap `assert_game_not_live`'s
   `ConflictError` to add this text rather than changing the shared helper. **Where `<code>`
   comes from:** on catching the error, query
   `select(GameSession.room_code).where(GameSession.game_id == game_id,
   GameSession.status.in_(("LOBBY", "IN_PROGRESS"))).limit(1)` and put that `room_code` in the
   message.
3. `await db.commit()` to release the connection (§7), then validate the new bytes
   (`validate_and_normalize` under `PILLOW_SLOTS`), then
   `check_course_quota(usage, new_size, old_size=current size, limit)`.
4. If any reference uses a key whose `ImageKeySpec.locks_dimensions` is `True` **and** the
   aspect ratio changes by more than 1%
   (`abs(new_w/new_h - old_w/old_h) / (old_w/old_h) > 0.01`), return **409**: "a canvas question
   uses this image; replacing it with a different shape would move its answer regions".
   - The rule is attached to the **key**, not a question type, so MR A can build it before T7
     exists.
   - Only the aspect ratio matters, because canvas coordinates are relative to the image (§10).
     A higher-resolution copy of the same picture can still replace it.
5. **Re-check, then write.** In the write transaction (after the Pillow wait), re-load the row
   (404 if it was deleted meanwhile) and **re-run `find_references`, the live check (step 2)
   and the aspect check (step 4)** against the current state. During the Pillow wait a host may
   have opened a room for a referencing game, or saved a canvas question that now references
   this image, so the checks from step 1 can be out of date. If all pass, overwrite `data`,
   `content_type`, `filename`, `size_bytes`, `width`, `height`, `sha256` and `updated_at`. The
   ID doesn't change. A window of milliseconds between this re-check and the commit remains;
   it's accepted (§20).
6. **`await db.commit()` explicitly, then evict** the ID's cache entries (§11), then return. It
   has to be in this order: `get_db`'s own commit runs only after the handler returns, which
   would be too late to evict "after commit".

**Delete** (`DELETE`):
- If `find_references` is non-empty, return **409**. The message names up to 5 **distinct
  questions** (dedupe by `question_id`) as `"<game title> question <n>"` (`<n>` =
  `order_index + 1`), plus "and N more".
- Otherwise delete the row, **`await db.commit()` explicitly, then evict** its cache entries
  (§11), then return 204.
- Images are **not** deleted when a game or question is deleted. They belong to the course
  library; deleting them stays a separate, deliberate action.

**Admin access.**
- ADMIN passes `assert_host_can_use_course` for every course.
- Per T4, admins do host-level work in the Host app (the "Manage in Host App" link in
  `docs/plans/host-admin-restructure.md`, MR4), so the Admin app gets no image page of its own.
  That reading of "admin or host interface" is an assumption; see §20.

## 9. Prompt/Option Integration

Keys in `Question.config`. All are optional, so existing questions are unaffected.

| Key | Allowed on | Shape |
|---|---|---|
| `prompt_image_id` | every type | lowercase UUID string or `null` |
| `prompt_image_alt` | every type | string, **required when `prompt_image_id` is non-null**, absent otherwise |
| `option_image_ids` | `multiple_choice`, `multi_select` | list of (lowercase UUID or `null`), **same length as `options`** |
| canvas key(s) | the T7 canvas type | §10; registered in `IMAGE_CONFIG_KEYS` |

**Why IDs in `config`**:
- no schema change to `questions`;
- they travel with `config` through the gateway payload, the summaries and export;
- `options` stays a list of strings, so none of its 14 consumers breaks.

The alternatives are in §19.

**Shape rules** (in `QuestionCreate.validate_structure`, driven by the allowlist in §13):
- Every image ID is `None` or matches `UUID_RE` (lowercase canonical); otherwise 422.
- An image key is allowed only on the types listed for it in `IMAGE_CONFIG_KEYS`; otherwise 422.
- **Unknown image keys:** normalize each `config` key (lowercase, remove `_` and `-`). If the
  normalized key contains `imageid` or `imagealt` and the original key isn't in
  `IMAGE_CONFIG_KEYS` or `IMAGE_COMPANION_KEYS`, return 422. This catches snake_case typos
  (`prompt_imageid`) **and** camelCase ones (`promptImageId`, `optionImageIds`,
  `promptImageAlt`). The existing config keys are camelCase (`maxLength`), so camelCase typos
  are the likely ones. Keys that merely mention "image" (e.g. a hypothetical `imageCaption`)
  aren't caught; accepted.
- `option_image_ids` must be a list with `len == len(options)`.
- **Alt keys (generic over every key whose `ImageKeySpec.alt_key` is set; today
  `prompt_image_id` → `prompt_image_alt`, later T7's canvas key → its alt):** when the image key
  is non-null, its alt key is required: a string, non-empty after `strip()`, at most 255
  characters. When the image key is absent or `null`, the alt key must be **absent**: `null`, `""`
  or any other value gives 422. Editors that clear an image **delete both keys** from the config
  rather than setting them to `null`/`""`. The prompt text can't serve as alt text for a prompt
  image, because it usually *asks about* the image rather than describing it.
- **Every option must be a `str` that's non-empty after `strip()`, with or without an image.**
  - The text is the option's visible caption on its tile, its label in results, the report and
    every "A — text" string, and what screen readers read.
  - Image-only options would leave screen readers nothing to read (T9 requires WCAG AA), and
    would turn labels into a blank "A — ".
  - Because that text is always shown next to the image, option images use `alt=""` (see §12).
    The adjacent text already labels them, and repeating it in `alt` makes screen readers read
    it twice.
  - Today any list item passes (schemas gotcha 2), so this is a new check on all
    `multiple_choice` / `multi_select` options.

**Existence and course rules** (service layer, because the schema can't reach the DB):
- `game_service.create_question` calls, after loading the game,
  `image_service.assert_images_usable(db, game.course_id, image_ids_in_config(config))`.
  `update_question` checks only the IDs that are **new** compared with the stored config (§13),
  so an existing dangling reference never blocks an unrelated edit.
- Import is handled differently (§13, "Export / import"): the bundle's images are created in
  the same transaction, so they don't exist yet when this check would run.

**Where they render** (detail in §12):
- the prompt image on the host's question screen, and as a thumbnail in both game-over recaps;
- option images as tiles on the player's question screen, and as thumbnails beside labels on
  the results and game-over screens (host and player);
- both in the session report.

## 10. Canvas Placement

T8 defines the **image side** of canvas questions. T7 builds the interaction, answer regions,
scoring and host overlay on top of it.

- **Config key.** T7 registers its background-image key in `IMAGE_CONFIG_KEYS` with
  `kind "single"`, its canvas type in `allowed_types`, and **`locks_dimensions: True`**, plus an
  alt key set as its `ImageKeySpec.alt_key` (which adds it to the derived `IMAGE_COMPANION_KEYS`).
  Proposed names: `canvas_image_id` and
  `canvas_image_alt`, following `prompt_image_alt`'s rules. T7 confirms them.
- **Source.** The canvas draws the image from `/api/images/{id}`. That's the same origin as the
  app under Nginx and the Vite dev proxy, so the canvas isn't tainted and `getImageData` works if
  T7 needs pixels.
- **Fit.** The canvas keeps the image's aspect ratio exactly:
  - display width = container width, display height = width × (height / width) from the stored
    dimensions;
  - if that exceeds the available viewport height, height is capped and width shrinks to match.

  There's no letterboxing, so there's no offset math between canvas and image.
- **Coordinates.** Answers are normalized `x, y ∈ [0, 1]` relative to the image's stored
  width/height, origin at the top left, computed from CSS pixels:
  `x = (clientX - rect.left) / rect.width`, `y = (clientY - rect.top) / rect.height`. That makes
  them independent of screen size, zoom and device pixel ratio, and unaffected by the 1600 px
  stored-size cap.
- **Sharpness.** The canvas drawing buffer is `rect.width × devicePixelRatio` by
  `rect.height × devicePixelRatio`, drawn at that scale. It's display-only and never enters the
  coordinates.
- **Loading.** Input is disabled until the image's `onload` fires.
- **Load failure.** Show the "image unavailable" placeholder plus "Image failed to load", leave
  input disabled, and `console.warn` with the ID (§16).
- **Replace safety.** `locks_dimensions` makes replace refuse aspect-ratio changes over 1% (§8),
  so stored answer regions stay valid.
- **Report.** Until T7 says otherwise, the report renders the canvas image below the prompt like
  a prompt image, with its alt (§13).
- **Left to T7:** interaction (tap, drag, draw), answer-region shapes and storage in
  `answer_data`, scoring, the host's answer overlay, and a canvas question **without** an image,
  which needs its own coordinate base.

## 11. API Design

**Public serving.** New router `backend/app/routers/images.py` (`prefix="/images"`), registered
in `backend/app/main.py` with `prefix="/api"` like the others.

`GET /api/images/{image_id}`: no auth dependency. **A hot image must cost no DB work at all.**
When a question starts, up to `max_players` (≤ 500, default 150) phones request the same image
at once. The pool (5 + 10) is shared with the socket handlers that record answers seconds later,
so even 150 short connection checkouts is a burst worth avoiding. Two in-process caches in
`image_service` (module-level):
- **metadata cache:** `id → (sha256, content_type)`, each entry with a **10-second lifetime**;
- **bytes cache:** LRU of `(id, sha256) → data`, 64 MB total.

**Single-flight (request coalescing).** Caches alone don't stop the burst. At a question start
about 150 requests miss at the same moment, before the first lookup has returned, and that
happens again whenever the 10-second metadata entry has expired. Without coalescing, all of them
would each open a session and contend for the 5 + 10 pool. So `image_service` keeps two
module-level maps of in-flight lookups, `pending_meta: dict[id, asyncio.Future]` and
`pending_bytes: dict[(id, sha256), asyncio.Future]`. On a cache miss:

```text
fut = pending.get(key)
if fut: return await fut                       # someone is already fetching; wait for their result
fut = loop.create_future(); pending[key] = fut
try:
    result = await <the DB lookup>             # short AsyncSessionLocal session
    store result in the cache; fut.set_result(result); return result
except Exception as e:
    fut.set_exception(e); raise                # every waiter gets the same 404/error
finally:
    pending.pop(key, None)                     # never leave a stale future behind
```

So there's **one DB query per image per burst**, however many phones ask at once. A "not found"
travels to the waiters as the same exception (→ 404) and isn't cached. Single process assumed,
as for the caches (below).

The handler:
1. A non-UUID `image_id` gives **404** with no DB work.
2. **Metadata:** use the metadata-cache entry if it exists and is under 10 s old. Otherwise
   **single-flight** the lookup: open `AsyncSessionLocal()` directly (**never
   `Depends(get_db)`**), select `sha256, content_type`, close the session, and store the entry.
   No row: **404** (not cached).
3. **Revalidation:** parse `If-None-Match` as a comma-separated list. Strip whitespace and any
   `W/` weak prefix from each tag. If any tag equals `"<sha256>"`, or the header is `*`, return
   **304**, no body, still with `ETag` and `Cache-Control: no-cache`.
4. **Bytes:** look up `(id, sha256)` in the bytes cache. On a miss, **single-flight** a second
   short session that loads `data`, `sha256` and `content_type` **together** (`undefer`), then
   close it. Store the bytes under the sha256 **from this query**, refresh the metadata entry
   with these values, and use them for the response. That way a replace landing between steps 2
   and 4 can never put new bytes under an old ETag.
5. Return **200** with:
   - `Content-Type` (stored);
   - `ETag: "<sha256>"`;
   - `Cache-Control: no-cache` (the browser keeps a copy but revalidates each time, so a
     replaced image shows at once);
   - `X-Content-Type-Options: nosniff`;
   - `Content-Disposition: inline`.

**Invalidation:**
- **Replace and delete** evict the ID's metadata entry and its bytes entries **after** their
  transaction commits. Evicting before the commit would let a concurrent request re-cache the old
  row.
- **Why the 10-second lifetime as well:** there's still a race. A request can read the old
  metadata just before a replace commits, then store it just after the replace's eviction. The
  lifetime caps that staleness at 10 s. Together with single-flight, a question start's burst of
  about 150 requests costs one DB query per image.
- **Bytes entries can't be stale:** they're keyed by sha256, so an old entry is simply never
  looked up again and ages out of the LRU.

**One process assumed.** The app runs one uvicorn process today. With several workers, a replace
evicts only its own worker's cache. The others would serve the old image **for up to 10 s** (the
metadata lifetime), not indefinitely. Revisit this before scaling out, e.g. with Redis pub/sub
eviction or by dropping the metadata cache. See §20.

**Management** (in `backend/app/routers/game.py`, following T4's rule that host-facing endpoints
live under `/api/game`):

| Method + path | Body | Success | Errors |
|---|---|---|---|
| `GET /api/game/courses/{course_id}/images` | — | 200 `list[ImageResponse]`, newest first | 403, 404 |
| `POST /api/game/courses/{course_id}/images` | multipart, field `file` | 201 `ImageResponse` | 403, 404, 413, 415 |
| `PUT /api/game/courses/{course_id}/images/{image_id}` | multipart, field `file` | 200 `ImageResponse` | 403, 404, 409, 413, 415 |
| `DELETE /api/game/courses/{course_id}/images/{image_id}` | — | 204 | 403, 404, 409 |

- On every row, 403 and 404 come from `assert_host_can_use_course`: a USER without HOST access
  gets 403, and an ADMIN naming a missing course gets 404.
- On PUT/DELETE, 404 also covers an image that doesn't exist **or belongs to another course**.
  It's 404 rather than 403 so other courses' IDs don't leak.
- `ImageResponse` (new, `backend/app/schemas/game.py`): `id, course_id, filename, content_type,
  size_bytes, width, height, sha256, created_at, updated_at, url, reference_count`, where `url` is
  always `/api/images/{id}`.

**Changed endpoints** (existing routes, same paths):
- `POST/PUT /api/{admin,game}/games/{g}/questions[/{q}]` accept the new config keys (§9) and
  return 422 for bad or foreign references.
- `GET /api/{admin,game}/games/{g}/export` writes bundle v2.
- `POST /api/{admin,game}/games/import` accepts v1 and v2 (§13).

## 12. Frontend Design

**Shared pieces (each app has its own `lib/`; there's no shared package):**
- `src/lib/api.ts` in host and player (and admin while it exists) gets
  `imageUrl(id: string) => \`/api/images/${id}\``.
- **Types.** The config type `{ options?: string[]; maxLength?: number }` is written out **four
  times**:
  - `frontend/player/src/types/game.ts`: the question payload and `QuestionSummaryItem`
    (around lines 17 and 51);
  - `frontend/host/src/types/game.ts`: around lines 34 and 85.

  Add `prompt_image_id?: string | null`, `prompt_image_alt?: string` and
  `option_image_ids?: (string | null)[]` to all four. Better, define one exported
  `QuestionConfig` per file and use it in both places.
- **Every `<img>`** has an `onError` handler that swaps in a neutral "image unavailable"
  placeholder and calls `console.warn("image failed", id)`. A dangling ID never breaks a page.

**Gameplay screens** (no backend gameplay change; checked for every screen):
- **Host question screen** (`frontend/host/src/pages/game/QuestionPage.tsx`):
  - the prompt image goes above the prompt text, `object-contain`, max height about 45% of the
    viewport (readable from the back of a room), `alt={config.prompt_image_alt}`;
  - the page already hides the prompt while the question is locked (`{!questionLocked && …}`),
    and **the image goes inside the same condition**.
  - The player app doesn't show prompts (Jackbox style), so the prompt image is host-only during
    play.
- **Player question screen** (`frontend/player/src/pages/game/QuestionPage.tsx`):
  - when **any** option of a question has an image, all of that question's options render as
    tiles in one grid. Options without an image get a tile with a neutral placeholder area of
    the same size, so the grid stays even. When no option has an image, today's text buttons
    are unchanged;
  - each tile shows the letter and the option text as a visible caption, and its `<img>` gets
    **`alt=""`**, because the caption already labels it. Add a code comment so a reviewer
    doesn't read the empty alt as missing;
  - tiles stay thumb-friendly (T9 styles them).
- **Results screens** (host and player `ResultsPage.tsx`):
  - `question_results` carries no config, but both pages already read options from the
    question held in context (`currentQuestion.config.options`: host line ~246, player ~39) and
    read `option_image_ids` the same way;
  - a small thumbnail sits beside each `"A  text"` label, with `alt=""` (the label next to it is
    the text alternative).
- **Game over** (host and player `GameOverPage.tsx`):
  - the summaries already include the full `config` (`game_service.py` ~912 and ~969);
  - option thumbnails go beside the labels (`alt=""`, as on the results screen);
  - **a prompt thumbnail goes beside the prompt text in both recaps** (player `QuestionRow`,
    prompt ~line 77; host `QuestionCard`, ~line 137), fixed at about 40 px square
    (`object-cover`) so rows keep a consistent height, with `alt = prompt_image_alt`.
- **Label helpers don't change:** player `describeAnswer` (`ResultsPage.tsx`) and
  `describePlayerAnswer` / `describeCorrectAnswer` (`GameOverPage.tsx`) keep their signatures and
  still take only `options`. The calling component renders the `<img>` beside the returned string.

**Refresh and reconnect** (verified in `websocket/gateway.py` and the player's `GameLayout.tsx`).
Images follow exactly the same reconnect rules as option text:
- **Host refresh:** `sync_state` carries the full current question (`_host_question_payload`,
  including `config`), so the prompt image comes back.
- **Player refresh during an open question:** the server re-sends `new_question` with `config` if
  the question is open, unlocked and unanswered (~line 624), so the option images come back.
- **Player refresh during results, or after answering:** the player's `sync_state` carries only
  the compact Redis record, and `question_results` isn't re-sent. `ResultsPage` renders only when
  `questionResults` is set, so the player sees a waiting screen until the next question, for text
  and images alike. This is **pre-existing and out of T8's scope**.
- **Game over:** the summary payload carries `config`, so recap images come back.
- **Browser cache:** after a refresh, images revalidate with `If-None-Match` and usually get a
  cheap 304 (§11).

**Host management UI** (MR C; lands in T4 MR3's course-first shell and **can't start until MR3
merges**):
- **`frontend/host/src/pages/ImagesPage.tsx`** (new), route `/courses/:courseId/images`, linked
  from the Host `CoursesPage` next to "Roster" and "Games":
  - a thumbnail grid (filename, `width × height`, size, "used by N questions"), with every
    `<img>` `loading="lazy"`, since thumbnails are the stored ≤ 1600 px images scaled with CSS;
  - Upload (multiple files, one request each);
  - Replace (file input on a tile);
  - Delete (confirmation, then the 409 message inline if the image is in use).
- **`frontend/host/src/components/ImagePicker.tsx`** (new): a modal listing the course's images
  (lazy thumbnails), with inline upload; it returns an image ID.
- **`frontend/host/src/pages/QuestionEditorPage.tsx`** (MR3's port):
  - a "Prompt image" picker on every type, with a required "Image description (alt text)" field
    (≤ 255) that fills `prompt_image_alt`; clearing the image clears the alt;
  - per-option image pickers on `multiple_choice` / `multi_select`.
  - **Options in local state are one array of `{ text, imageId, points }`**, extending the
    existing `McOption { text, points }`. Add, remove and reorder act on that array, which is
    split into `options`, `option_image_ids` and `answer_points` only when saving. Editing
    parallel arrays directly is how they drift apart.

**Rules for every question editor:**
- **Save from the stored config; never rebuild it from scratch.**
  - Today's editors build `config` from form state, so a key they don't know about is
    **silently deleted**. Saving an image question in an image-unaware editor would strip its
    images with no error, and the server can't tell that from a deliberate removal.
  - Every save starts from the question's stored `config` and overwrites only the keys that
    editor manages (spread, then set).
  - **Type-change exception:** when a save changes `type`, first remove every
    `IMAGE_CONFIG_KEYS` key whose `allowed_types` excludes the new type **together with that
    key's `alt_key`** (e.g. `prompt_image_alt` with `prompt_image_id`, or the canvas alt with the
    canvas key), and `options` if the new type doesn't use options (only
    `multiple_choice`/`multi_select` do). Otherwise a `multiple_choice` → `true_false` change
    would carry `option_image_ids` and every save would 422.
- **The Admin editor while it exists** (until T4 MR4) shows no images but keeps them aligned.
  Adding an option appends `null` to a stored `option_image_ids`, removing option *i* removes
  entry *i*, and a reorder moves entries the same way. Otherwise the lengths diverge and every
  save 422s.

**Error messages in the clients** (Host `src/lib/api.ts` after T4 MR3, which adds `postForm` and
`downloadFetch`; also Admin's while it exists). Today all three functions read only `err.detail`.
Replace that with one helper used by `apiFetch`, `postForm` and `downloadFetch`:
1. `message` if present (a `BuzzerError`);
2. else, if `detail` is an array (a 422 `VALIDATION_ERROR`), each item's `msg` with a leading
   `"Value error, "` stripped, joined with `"; "`;
3. else `detail` if it's a string (an `HTTPException`, e.g. the import 422s);
4. else `HTTP <status>`.

Without step 2 a 422 shows as `[object Object]`.

## 13. Backend Design

**The image-key allowlist** (`backend/app/schemas/image_refs.py`, new). This is the one
canonical definition of which `config` keys hold image IDs, so the shape validation, the service
checks, the delete scan, export and the report all agree. Both `schemas/admin.py` and
`services/image_service.py` import it. **Schemas must never import services.**

```text
UUID_RE = ^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$   (lowercase only)

ImageKeySpec: kind ("single" | "list"), allowed_types (set of question types, or "all"),
              locks_dimensions (bool), alt_key (str | None; only for kind "single")

IMAGE_CONFIG_KEYS: dict[str, ImageKeySpec]
    "prompt_image_id":  single, every type except image_labeling, locks_dimensions False, alt_key "prompt_image_alt"
                        (image_labeling is excluded: its canvas image already sits on the projector;
                         see docs/plans/image-labeling.md, Validation, D4)
    "option_image_ids": list,   multiple_choice, multi_select, locks_dimensions False, alt_key None
                        (option images use the option text as their label instead; §9)
    (T7 adds its canvas key here with locks_dimensions True and its alt_key. This is the only place
     a new image key is registered.)

IMAGE_COMPANION_KEYS = {spec.alt_key for spec in IMAGE_CONFIG_KEYS.values() if spec.alt_key}
    (derived, never hand-maintained; today {"prompt_image_alt"})

Every rule involving alt text (shape §9, export below, the editor type change §12) is written
over "each key with an alt_key", never against prompt_image_alt by name, so T7's canvas alt gets
the same treatment automatically.

CONFIG_KEYS_BY_TYPE: dict[str, set[str]]       (added for T7's D4; docs/plans/image-labeling.md)
    "multiple_choice" / "multi_select": {"options", "option_image_ids", "prompt_image_id", "prompt_image_alt"}
    "fill_in_the_blank":                {"maxLength", "prompt_image_id", "prompt_image_alt"}
    "true_false":                       {"prompt_image_id", "prompt_image_alt"}
    "image_labeling" (added by T7):     {"canvas_image_id", "canvas_image_alt", "spots", "labels"}
```

**`CONFIG_KEYS_BY_TYPE` and type changes.** The editor's type-change exception (§12) is extended:
on a type change, remove **every** config key not in `CONFIG_KEYS_BY_TYPE[new_type]`, not only
image keys. The server rejects keys outside this set **only for `image_labeling`**. Existing types
keep today's acceptance of extra keys (apart from the image-key rules above), so stored questions
that carry a stray key never start failing on edit.

**Reference helpers** (`image_service.py`):

```text
image_refs_in_config(config) -> list[(key, image_id)]
    for each key in IMAGE_CONFIG_KEYS present in config: (key, value) for a non-None "single";
    one (key, entry) per non-None entry for a "list". Keeping the key lets the replace rule check
    IMAGE_CONFIG_KEYS[key].locks_dimensions.

image_ids_in_config(config) -> list[str]
    the ids from image_refs_in_config.

assert_images_usable(db, course_id, ids)
    raises InvalidReferenceError (422) naming the first id that isn't an image in that course.

find_references(db, course_id, image_id) -> list[(game_id, game_title, question_id, order_index, key)]
    loads every Question whose Game.course_id == course_id; one tuple per matching (key, id).

check_course_quota(usage, new_size, old_size, limit) -> None      (§7)
```

`find_references` parses JSON in Python, O(questions in the course). That's fine at class scale;
a join table is the upgrade path (§19).

**Prerequisite fix: updates validate like creates** (`game_service.update_question`):
1. Build `merged` from **exactly these eight fields** of the stored row: `type`, `grading_type`,
   `prompt`, `config`, `answer_data`, `time_limit_seconds`, `points_value`, `order_index`. Then
   overlay every non-`None` field of the `QuestionUpdate` body. **Never** build it from the whole
   ORM row (`id`, `game_id`, `created_at`, …): `QuestionCreate` has `extra="forbid"`, so any
   extra field would turn every update into a 422.
2. **Don't re-validate a stored prompt the request didn't send.** The stored prompt has already
   been through `bleach`, which can change it so that it no longer passes `QuestionCreate`:
   - bleach escapes a bare `<` to `&lt;`, so a stored prompt can be longer than 2000 characters;
   - a prompt made only of stripped tags is stored empty (schemas gotcha 6).

   Re-checking it would make every later update 422, even a time-limit change. So, if the body
   has no `prompt`, validate `QuestionCreate(**{**merged, "prompt": "x"})` (a placeholder that
   passes the length rule) and keep the stored prompt when writing. If the body does send
   `prompt`, validate it as given, and sanitize it as today.
3. Re-raise a `pydantic.ValidationError` as
   `fastapi.exceptions.RequestValidationError(exc.errors())`, so the existing handler returns the
   standard 422. A bare `ValidationError` raised inside a service would become a 500.
4. Run `assert_images_usable` **only on the IDs that aren't already in the stored config**
   (`set(image_ids_in_config(new)) - set(image_ids_in_config(stored))`), then write the fields.
   An existing dangling reference (the accepted delete/save race, §20) would otherwise 422 every
   later edit of that question, even a time-limit change, and the Admin editor shows no images,
   so it couldn't fix it. Accepted consequence: stored references aren't re-validated on update;
   the `onError` placeholders cover a dangling one.

This closes schemas gotcha 1 for every type. Admin and host routes both call this function.

**Session report** (`backend/app/services/report_service.py`, `build_session_report`). Images are
embedded so the file stays standalone; the function serves both the admin and host report
endpoints (T4).
1. Collect `image_ids_in_config` for every question in the session's game; load them with
   `undefer(Image.data)`, along with every other row the report needs. Then
   **`await db.commit()`** to release the connection before any Pillow work (§7).
2. Downscale each to at most 800 px in `run_in_threadpool`, taking **one `PILLOW_SLOTS` slot per
   image** (acquire, process one image, release), never one slot for the whole report. A report
   with 40 images would otherwise hold a slot for its whole run and block uploads behind it.
   - a GIF uses its first frame (`img.seek(0)`);
   - apply the same mode rule as §7 R-c (16-bit scaled to `L`; anything not in
     {`RGB`, `RGBA`, `L`} becomes `RGBA` if it has alpha or transparency, else `RGB`), then
     `L` → `RGB` (the WebP encoder accepts only `RGB`/`RGBA`);
   - encode WebP (quality 80) as `data:image/webp;base64,...`;
   - process each image once per report.
3. **Cap:** stop embedding after 15 MB of encoded data. Images beyond the cap, or whose IDs no
   longer resolve, render as "[image not included]", and the function logs
   `report_images_capped`.
4. **Placement:**
   - the prompt image below the prompt `<p>` (`alt = prompt_image_alt`);
   - option thumbnails beside the bar labels in `_render_bar_chart`, with `alt=""` (the label
     beside them is the text alternative, as in §12);
   - a canvas image below the prompt like a prompt image, until T7 says otherwise.
   - Every attribute value, including every `alt`, passes through `_esc`.

**Export / import (bundle version 2).** `game_service.GAME_BUNDLE_VERSION = 2`.

*Export* (`export_game_bundle`, always v2):
- A top-level `"images"` object maps **local keys** (`"img1"`, `"img2"`, … in first-use order) to
  `{filename, content_type, width, height, data_base64}`.
- Question configs carry local keys, so course UUIDs never leave the server in a bundle.
- **Dangling references** (an ID with no row) are exported as `null`, never as a missing local
  key or a raw UUID; either would fail the bundle's own import.
  - Nulling an ID under a key with an `alt_key` also drops that alt key (e.g. a nulled
    `prompt_image_id` drops `prompt_image_alt`).
  - A nulled `option_image_ids` entry keeps its position.
- A game with no images exports `"images": {}`.

*Import.* Today `import_game` is duplicated in `routers/game.py` and `routers/admin.py`; only the
auth check differs. Extract the rest into
`game_service.import_game_bundle(db, user, course_id, raw: bytes) -> Game`. Both routers keep
their auth line (`assert_host_can_use_course`, versus `require_admin` plus the course-exists
check) and call it.
- **Version 1** goes through today's path (T6: `sample_games/*.json` import unchanged; all 12 are
  v1 with no image keys), **plus one check:** any question `config` containing a key from
  `IMAGE_CONFIG_KEYS` or `IMAGE_COMPANION_KEYS` gives 422
  `"Question N: image references need a version 2 bundle"`. Otherwise a hand-edited v1 file could
  point at another course's image: it would pass the shape rules, skip `assert_images_usable`,
  show that image here, and leave a dangling reference if the owner deleted it.
- **Version 2**, in order:
  0. **The top level** (this applies to v1 and v2, and runs before the version check): if the
     parsed JSON isn't an object (e.g. a list or a number), return 422
     `"Bundle invalid: expected a JSON object"`. Today `bundle.get(...)` on such a value crashes
     with a 500 (`routers/game.py:587`; schemas gotcha).
  1. **Defensive walk** (it runs before any shape validation, so it must never raise a
     `TypeError`/`KeyError`, which would be a 500).
     - `images` missing or not an object gives 422 `"Bundle invalid: 'images' must be an
       object"`.
     - Any of these gives 422 `"Question N invalid: ..."`: `questions` isn't a list, a question
       isn't an object, a `config` isn't an object, a `list` key's value isn't a list, or a value
       under an image key is neither a string nor `null`.
     - **Every non-null value under an image key must be a key of `images`.** A missing local key,
       or any other value such as a raw UUID, gives 422 `"Question N invalid: unknown image key
       '<value>'"`. A v2 bundle may only reference its own images. This check is here, in
       step 1, so step 2 can never hit a missing key.
     - Collect the local keys the questions use. **Unused bundle images are skipped**, neither
       validated nor created.
  2. Fetch the course's quota usage, then **`await db.commit()`** to release the connection
     before any Pillow work (§7). For each used entry, these give 422
     `"Image <key> invalid: ..."`, never a 500:
     - the entry isn't an object;
     - `data_base64` is missing or isn't a string;
     - `data_base64` isn't valid base64. Decode with `base64.b64decode(s, validate=True)` and
       catch `binascii.Error`.

     Then run `validate_and_normalize` on the decoded bytes (under `PILLOW_SLOTS`, in the
     threadpool); a rejected image gives the same 422 with its reason.
     **Only `filename` is taken from the entry**, and only if it's a string. A missing,
     `null`, numeric or otherwise non-string `filename` becomes `"image"` before rule R-f runs,
     so it never reaches the path split as a non-string. `content_type`, `width` and `height` in a
     bundle are informational; `validate_and_normalize` recomputes all three from the bytes.
     Then `check_course_quota` for their combined size (413).
  3. Mint a lowercase UUID per used key and replace the keys in each `config`.
  4. `QuestionCreate` on each remapped question.
  5. Add the image rows (target `course_id` from the query parameter), `flush()`, then create the
     game and questions, **all in one transaction** (`create_game_with_questions` gains an
     `images` argument). `assert_images_usable` is **not** called on import: every ID was minted
     in step 3 for an image in this transaction, and before the flush the check would wrongly
     fail.

  Any failure leaves nothing behind.
- **Importing the same bundle twice** creates two separate games with their own image rows, so
  the images are duplicated and count against the quota twice. This is accepted: each import is
  an independent copy, as games already are. Deduplicating by `sha256` was considered and
  rejected, because a shared row would make "replace" change images in games the host thinks
  are independent.
- Bundle size: base64 adds about 33%, so the 25 MB Nginx limit fits roughly 9 stored images of
  2 MB. Larger games upload images separately. The 413 message says so.

## 14. Authorization/Security

| Concern | Design |
|---|---|
| Who manages images | `require_user` (blocks GUEST) + `assert_host_can_use_course` on every management endpoint. USER needs HOST on the course; ADMIN passes for all. No new permission concept |
| Cross-course access (IDOR) | Management: an image from another course gives 404, not 403. Question references: `assert_images_usable` rejects foreign IDs (422). Import: v1 image keys rejected; v2 may only reference its own bundle images |
| Public serving | `GET /api/images/{id}` has no auth, because `<img>` can't send the Bearer token. The UUIDv4 (122 random bits) is a capability; it can't be enumerated. **Accepted exposure:** anyone holding the URL can load the image indefinitely. Images are shown to a whole room anyway, and option text has the same exposure in today's payloads |
| Does the upload need access control? | Bytes: capability URL (above). Listing/metadata: course-HOST only. Course UUIDs never appear in exports |
| Script injection | SVG rejected (can carry script). Only raster formats are re-encoded by Pillow. Responses carry `nosniff` and the server-detected `Content-Type`, so a polyglot can't be sniffed as HTML. No image data ever enters `prompt` (bleach is unchanged). Report `alt`s go through `_esc` |
| Privacy | EXIF (including GPS) is stripped on upload. `filename` is display-only, basename only |
| Denial of service | 10 MB raw / 50 MP / 2 MB stored limits; decompression-bomb guard; `PILLOW_SLOTS` (memory); threadpool (event loop); the connection released before Pillow work; 200 MB per-course quota; serving through short, cache-fronted DB checkouts outside `get_db`. **Accepted exposure:** a flood of *random* valid-format UUIDs gets no help from any cache (every ID is new), so each request costs one short primary-key lookup. Rate limiting is the real defense; it's off in dev today and should be added before any public deployment |
| CSRF | Not applicable: auth is a Bearer header, not cookies |
| Rate limiting | None for `/api/images` (dev runs with limits off anyway; see `common/CLAUDE.md`). The cache plus 304s make a flood of *repeated* IDs cheap; a flood of random IDs still costs one short lookup each (accepted above). Add rate limiting before any public deployment |

## 15. Validation

| Layer | Checks | Where |
|---|---|---|
| Nginx | body ≤ 25 MB | `nginx.dev.conf` |
| Upload bytes | raw ≤ 10 MB; PNG/JPEG/WebP/GIF only (HEIC, SVG and others rejected); ≤ 50 MP; no animated non-GIF; GIF ≤ 1600 px; stored ≤ 2 MB | `validate_and_normalize` (§7) |
| Quota | course total ≤ 200 MB | `check_course_quota` (§7) |
| Question shape | UUID format (lowercase); key allowed on type; unknown `*image_id*` keys rejected; `option_image_ids` length; `prompt_image_alt` rules; option text non-blank | `QuestionCreate.validate_structure` (§9) |
| Question references | ID exists **in this game's course** | `assert_images_usable` (§13) |
| Updates | full re-validation of the merged question | `update_question` (§13) |
| Import | v1 image-key rejection; v2 defensive walk, per-image validation, key remap | `import_game_bundle` (§13) |
| Replace | not live; aspect ratio held for `locks_dimensions` keys | §8 |
| Delete | unreferenced | §8 |

## 16. Error Handling

New `BuzzerError` subclasses in `backend/app/common/exceptions.py`:
- `PayloadTooLargeError`: `PAYLOAD_TOO_LARGE`, 413;
- `UnsupportedMediaError`: `UNSUPPORTED_MEDIA_TYPE`, 415;
- `InvalidReferenceError`: `INVALID_IMAGE_REFERENCE`, 422.

Each is a `BuzzerError`, so the body is `{"error", "message"}`.

| Situation | Status | Body / message |
|---|---|---|
| Raw upload > 10 MB | 413 | "Image is larger than 10 MB." |
| Stored > 2 MB after resizing | 413 | "Image is still over 2 MB after resizing. Try saving it as JPEG." |
| Course quota exceeded | 413 | "This course's image library is full: X MB of 200 MB used." |
| Request body over Nginx's 25 MB | 413 | Nginx's own page (the client shows `HTTP 413`) |
| Unsupported format | 415 | "Unsupported image. Upload a PNG, JPEG, WebP or GIF." |
| HEIC/AVIF | 415 | "HEIC/AVIF isn't supported. Export the photo as JPEG or PNG and upload that." |
| Unexpected error inside the image pipeline | 415 | Generic message; logged with `logger.exception("image_pipeline_unexpected")` |
| Over 50 MP / decompression bomb | 415 | "Image is too large (over 50 megapixels). Resize it and try again." |
| Animated WebP/APNG, or GIF over 1600 px | 415 | "animation is only supported for GIF" / GIF-too-large message |
| Bad image key, ID format, alt or option text | 422 | `VALIDATION_ERROR` with `detail[]` |
| Reference to a missing or foreign image | 422 | `INVALID_IMAGE_REFERENCE` |
| Bad bundle | 422 | `HTTPException` string `detail` (as today's import) |
| Replace while live / aspect change; delete while referenced | 409 | `CONFLICT` with the reason or the question list |
| Unknown image (serve or manage) | 404 | `NOT_FOUND` |
| Image fails in the browser | — | `onError` placeholder + `console.warn` |

Clients show these through the error helper in §12.

**Failure detection.** structlog events, matching the existing `logger.info(...)` style:

| Event | Level | Fields |
|---|---|---|
| `image_uploaded` | info | `course_id`, `image_id`, `size_bytes`, `width`, `height`, `user_id` |
| `image_rejected` | warning | `course_id`, `reason` (`too_large_raw`, `too_large_stored`, `format`, `heic`, `pixels`, `animated`, `quota`), `size_raw` |
| `image_replaced` | info | `course_id`, `image_id`, old/new `width`/`height`, `user_id` |
| `image_replace_blocked` | info | `image_id`, `reason` (`live`, `aspect`) |
| `image_deleted` | info | `course_id`, `image_id`, `user_id` |
| `image_delete_blocked` | info | `image_id`, `reference_count` |
| `image_reference_invalid` | warning | `course_id`, `question_id`, `image_id` |
| `report_images_capped` | warning | `session_id`, `embedded_bytes`, `omitted` |

Serve-path cache misses are logged at **debug only**, since logging all ~150 requests per
question would flood the log.

The frontends have no telemetry, so `onError` reports to the browser console only.

Dangling references show up as `image_reference_invalid` on the next edit and as 404s on
`/api/images` (visible in uvicorn's access log when it isn't silenced).

## 17. Compatibility

- **Existing questions and types:** all new keys are optional, so existing rows need no
  migration. Two new rules apply to every type:
  - updates are now fully re-validated;
  - `multiple_choice`/`multi_select` options must be non-blank strings.

  A question already stored in an invalid shape (possible through today's update hole) will fail
  every later update, even a time-limit change, until the same request also fixes it. This is
  accepted; the 422 says what's wrong, and editors send the full config.
- **Option consumers:** `options` stays a list of strings, so none of the 14 consumers changes
  behavior. Images sit in a parallel list.
- **Game files:**
  - v1 files import unchanged (all 12 `sample_games/*.json` verified);
  - v1 files with image keys are rejected (they can't exist legitimately);
  - exports are v2 from MR A on.
- **Gameplay protocol:** no socket event changes; `config` already flows everywhere it's needed
  (§12).
- **Partner 1's work** (T4, and his non-canvas T7 type; T7 asks for two new types, and the canvas
  type is Partner 2's):
  - keep `options` a list of strings;
  - use `prompt_image_id` + `prompt_image_alt` for prompt images, and register any image keys
    in `IMAGE_CONFIG_KEYS` (any other `*image_id*` key is rejected);
  - his editor must save from the stored config (§12);
  - `update_question` now re-validates his type too;
  - `report_service` and `QuestionEditorPage` gain image rendering.
- **Ordering with T4:**
  - MR C needs T4 MR3 (the Host shell).
  - **Who makes the editors safe.** MR3 ported the Admin editor unchanged, so the Host editor
    rebuilds `config` from scratch and would silently strip images. **As it turned out** (decided
    2026-10-04): T4 MR3 merged before any T8 editor work, and T4 MR4 hasn't merged, so **MR C**
    applies save-from-stored-config (with the type-change exception) to the Host editor and
    `option_image_ids` alignment to both the Host and the Admin editor (§22). Originally this was
    MR B's job; it moved to MR C because MR C rewrites the Host editor's option state anyway, and
    its own checks (§18) can't pass without it.
  - If T4 MR4 lands first, Admin's editor is gone and its alignment rules don't apply.
  - Migration numbers are renumbered at merge time if needed.
- **Context docs** lag the code; see the note at the top.

## 18. Testing Strategy

- **Integration** (`tests/integration/test_images.py`, against the Docker stack; T5). Test images
  are generated in-test with Pillow, so add `Pillow` to `tests/integration/requirements.txt`.
- **Unit** (`tests/unit/test_image_quota.py`): tests the pure `check_course_quota` directly, with
  no app, mocks or Docker. Run with `cd tests/unit && pytest test_image_quota.py -v`. Importing
  `app.services.image_service` pulls in Pillow and the models. That's fine: the unit environment
  must already install everything in `backend/requirements.txt`, because `test_auth.py` imports
  `app.main` (which imports every router and service). Pillow arrives the same way once it's in
  `backend/requirements.txt`.

**MR A**
- *Upload:*
  - PNG/JPEG give the right dimensions;
  - images over 1600 px are stored at 1600 px;
  - a 4 MB, 24 MP JPEG (5712×4284) is **accepted** and stored under 2 MB;
  - GPS EXIF is stripped from a JPEG, a PNG (eXIf chunk) and a WebP, and none of the stored
    images has an `icc_profile`;
  - a filename `C:\fakepath\cat.png` is stored as `cat.png`; an empty filename is stored as
    `image`;
  - a lossless WebP is stored lossless (its `VP8L` chunk is still present), **including an
    extended-format one** (`VP8X` first, e.g. lossless with alpha);
  - a 16-bit greyscale PNG (`I;16`) is accepted and its stored pixels aren't blown out (a
    mid-grey input stays mid-grey); a mode-`1` (bilevel) PNG is accepted;
  - a truncated PNG and a file of random bytes give 415, not 500;
  - **orientation:** a JPEG whose EXIF orientation is 6 (rotate 90°), with raw pixels 400×200,
    is stored as 200×400, and a pixel known to be top-left in the displayed photo is top-left in
    the stored image (guards the pipeline order in §7).
- *Rejections:*
  - SVG and text files give 415 with the generic message;
  - over 50 MP gives 415 with its message;
  - animated WebP gives 415;
  - HEIC (raw bytes with an `ftypheic` brand) gives 415 with the HEIC/AVIF message, not the generic
    one;
  - raw over 10 MB gives 413.
- *Authorization:*
  - a host of another course gets 403 on all four management endpoints;
  - GUEST gets 403;
  - ADMIN succeeds on any course.
- *Serving:*
  - 200 with bytes, `ETag`, `nosniff` and `no-cache`;
  - matching `If-None-Match` gives 304, which still has the `ETag`; so do a weak tag
    (`W/"<sha256>"`), a list containing the tag (`"x", "<sha256>"`), and `*`;
  - unknown or non-UUID gives 404;
  - after a replace, the new bytes are served at once (the cache isn't stale).
- *References:*
  - a foreign-course or unknown ID gives 422 `INVALID_IMAGE_REFERENCE`;
  - an `option_image_ids` length mismatch gives 422;
  - an uppercase ID gives 422;
  - unknown keys `prompt_imageid`, `promptImageId` and `optionImageIds` each give 422;
  - a prompt image without alt, or an alt without an image, gives 422; so do
    `prompt_image_alt: null` and `prompt_image_alt: ""` with no image;
  - empty or whitespace option text gives 422.
- *Updates:*
  - a structure-breaking `PUT` gives 422;
  - `PUT {"time_limit_seconds": 20}` on an image question gives 200 with its image keys
    unchanged;
  - **dangling-reference case:** create an image question, delete its image row directly in the
    test DB, then `PUT {"time_limit_seconds": 20}`. It gives 200, because the unchanged stored
    reference isn't re-checked. A `PUT` that adds a *new* unknown ID still gives 422;
  - **stored-prompt case:** create a question whose prompt is 1990 characters with several bare
    `<` (so bleach stores it as over 2000 characters). Then `PUT {"time_limit_seconds": 20}`
    gives 200, and the stored prompt is unchanged.
- *Management:*
  - deleting a referenced image gives 409; deleting an unreferenced one gives 204, then GET
    gives 404;
  - replace keeps the ID and changes the ETag;
  - replace while a referencing game is in LOBBY gives 409, and the message names the room code
    and says to end or delete that session;
  - the `POST` response has `reference_count` 0, and the `PUT` response has the correct count;
  - `reference_count` is correct, and a prompt+option question counts once.
- *Import/export:*
  - **every `sample_games/*.json` imports**;
  - a v1 file with `prompt_image_id` gives 422 and creates nothing;
  - export → import into another course creates new images with remapped IDs;
  - a corrupt bundle image gives 422 and creates nothing;
  - an unused bundle image isn't created;
  - a missing local key, or a raw UUID under an image key, gives 422 **before** any image is
    decoded;
  - malformed bundles give 422, never 500: the top level a list, the top level a number,
    `images` missing or a list, `config` a list, `option_image_ids` a string, an image key
    holding a number, an image entry that isn't an object, `data_base64` missing or a number,
    and `data_base64` that isn't valid base64;
  - a bundle image whose `width`/`height`/`content_type` are wrong is imported with the values
    recomputed from its bytes;
  - a dangling `prompt_image_id` exports as `null` with the alt dropped, and re-imports.
- *Quota* (unit):
  - under the limit passes; exactly at the limit passes;
  - one byte over raises, with the usage in the message;
  - a replace counting new minus old passes when `usage + new` alone wouldn't.

**MR B**
- the report renders a palette PNG and an animated GIF (first frame) without error;
- the report for a game with images contains `data:image/webp;base64`;
- a full game with an image multiple-choice question plays end to end through the existing
  socket test engine, scoring unchanged.

**MR C** (frontend; no automated frontend tests exist): `npx tsc --noEmit`, plus these manual
regression checks on the Docker/Nginx stack:
- editing only the time limit of an image question leaves its image keys intact (in every
  remaining editor);
- removing an option in the Admin editor (if it exists) keeps the images aligned (200);
- changing a `multiple_choice` question with option images to `true_false` saves (200) and drops
  the option images (the type-change exception);
- an `image_labeling` question is shown read-only in the Host editor (no save path) until T7's
  canvas editor exists;
- a 422 shows a readable message, not `[object Object]`;
- end to end: upload → use in a question → play → replace (the new image shows) → delete (409
  while used, then succeeds).

**T7 canvas MR:** replace with a different aspect ratio gives 409; same ratio at a different
resolution gives 200 (`locks_dimensions`).

**Not automated:** a timing test of many concurrent image requests would be flaky on a shared
stack. Check the serving design by review instead:
- the serving path doesn't use `get_db`;
- sessions are released before responding;
- a cached image's request does no DB work;
- replace and delete commit explicitly, then evict;
- **no pooled connection is held across `PILLOW_SLOTS`**: upload, replace, import and the
  report all `await db.commit()` before the Pillow wait;
- no `warnings` filter is changed anywhere, and `Image.MAX_IMAGE_PIXELS` is set once at import;
- **single-flight:** concurrent misses for the same ID (metadata) and the same `(id, sha256)`
  (bytes) await one shared future; the future gets the result or the exception; the pending
  entry is removed in `finally`;
- **replace re-check:** references, the live check and the aspect check are re-run in the write
  transaction after the Pillow wait;
- **pipeline catch-all:** the final `except Exception` → 415 always calls `logger.exception`;
- **report:** `PILLOW_SLOTS` is taken per image, not held across the whole report.

Then do a manual load check: `scripts/simulate_players.py` with an image question, confirming
answers are still recorded promptly.

## 19. Alternatives Considered

**Storage** (on-disk or file-store storage is excluded by T8):
- **A, chosen: an `images` table.** One row per image, with deferred `MEDIUMBLOB` bytes.
- **B: base64 inside `Question.config`.** This bloats every question load, every `new_question`
  broadcast to up to 150 sockets, and every export, and it can't share an image between
  questions. Rejected outright.
- **C: a generic `assets` table plus a `question_assets` join table** (asset ↔ question, with a
  role). It's more general (audio later?), but nothing in T7/T8 needs non-image assets, and the
  join table brings the costs of association option C below. YAGNI.

**Ownership:**
- **A, chosen: a course library.** Matches T4's access unit and allows reuse across a course's
  games.
- **B: per question** (deleted with it). Simpler, with no reference scan, but it duplicates
  images across games, and T8's "view/replace/delete" management would have no natural home.
- **C: per game.** Reuse across a course's games would need copying; export is simpler, but the
  library would be fragmented.

**Serving:**
- **A, chosen: a capability URL** (`/api/images/{uuid}`, no auth, cacheable).
- **B: authenticated fetch plus a blob URL.** Real access control (every player, guests included,
  has a token). But it gives up browser caching (each phone re-downloads at question start),
  needs a custom image component in three apps, and the standalone report needs a separate path.
  Little gain, since images are shown to the room.
- **C: short-lived signed URLs** (`/api/images/{id}?t=<HMAC(id, expiry)>`). They expire, so
  leaked URLs die. But URLs sent in `new_question` or stored in the editor would expire
  mid-session, refresh/reconnect would need re-signing, a changing query string defeats caching,
  and every payload builder would need signing. That's complexity for the same room-wide
  exposure.

**Association:**
- **A, chosen: IDs in `config`,** with `option_image_ids` parallel to `options`.
- **B: option objects** (`options: [{text, imageId}]`). A cleaner shape, but it breaks all 14
  string consumers and the v1 bundle format.
- **C: a `question_images` join table** (`question_id`, `image_id`, `role`, `position`; FK with
  `ON DELETE RESTRICT`). The DB would enforce referential integrity and the delete check, with no
  JSON scan. But every question read, write, export and gateway payload would have to join and
  rebuild, and it would duplicate what `config` must still carry for clients: two sources of
  truth. It's the upgrade path if the JSON scan ever gets slow.

**Other decisions:**
- **Replace makes a new ID** (old kept until unreferenced). It preserves old reports but needs
  repointing references and orphan cleanup. Same-ID replace was chosen.
- **Report links instead of embedding** would no longer be standalone and breaks offline;
  omitting images from the report was also considered. Embedding was chosen.
- **Prefetching the next question's images** during results was declined for now (§20).

## 20. Risks and Mitigations

| Risk | Mitigation | Detection |
|---|---|---|
| Image traffic starves live games (DB pool, bandwidth) | 1600 px downscale; serving through short, cache-fronted checkouts outside `get_db`; LRU cache; 304s | Manual load check; slow `answer` handling in logs |
| Queued uploads hold pooled connections | Every Pillow handler does `await db.commit()` before waiting on `PILLOW_SLOTS` (§7) | Review checklist (§18); pool timeouts in logs during upload bursts |
| Wide-gamut photos look less saturated | Accepted: the ICC profile is stripped with the rest of the metadata (user decision, §7 R-d) | User feedback on colours |
| Flood of random image IDs | Accepted: one short PK lookup each; add rate limiting before public deployment | Spike of 404s on `/api/images` |
| Pillow work freezes or OOMs the backend | Threadpool; `PILLOW_SLOTS`; pixel cap; JPEG `draft` | Container restarts / OOM kills; `image_rejected` `pixels` |
| Slow image loads count against the question timer on weak wifi | Downscale only; prefetching declined, the first thing to revisit after real-phone testing | Player complaints; time-limit misses on image questions |
| Editors silently delete image keys | Save-from-stored-config rule in every editor (MR C); regression checks | MR C regression check; questions losing images |
| Dangling references (raw SQL, delete/save race) | `onError` placeholders; report placeholder; export writes `null` | 404s on `/api/images`; `image_reference_invalid` |
| Capability URLs leak | Accepted; UUIDs aren't enumerable; same exposure as option text | n/a |
| Same-ID replace rewrites history in old reports | Accepted by the user | n/a |
| 1600 px cap loses detail on dense diagrams | Accepted; canvas coordinates are relative, so unaffected | User feedback |
| Admin-interface upload read as needing an Admin-app page | Admins use the Host app (T4); fallback: a link from Admin `CoursesPage` to the Host ImagesPage | Grader/TA feedback |
| T8's canvas requirement depends on T7 | §10 contract; T8 isn't done until T7 registers its key | Definition of Done |
| Quota overshoot under concurrent uploads | Accepted (≤ 2 MB per concurrent upload) | Usage above 200 MB in the list |
| Migration number collision | Renumber at merge | Alembic "multiple heads" error |
| FastAPI `yield`-dependency timing varies by version | Serving avoids `get_db` | n/a |
| In-process image caches go stale (metadata race; several workers) | Evict after commit; 10 s metadata lifetime caps staleness; bytes keyed by sha256. **With several uvicorn workers, other workers serve the old image for up to 10 s after a replace.** Revisit (Redis pub/sub eviction, or drop the metadata cache) before scaling out | A replaced image still showing for up to 10 s; the "served at once" test (single process) |
| Image questions exist before any editor supports them (between MR A and MR C) | Accepted: before MR C no UI creates image questions; only the API and v2 import can, and MR C makes every editor safe | Images stripped by an editor save (MR C regression check) |
| A forgotten LOBBY session blocks replacing an image | The 409 message names the room and says how to end it | Host reports; `image_replace_blocked` with `reason=live` |
| Replace races a room opening or a canvas-question save | References and the live/aspect checks are re-run after the Pillow wait, in the write transaction. **Accepted:** a window of milliseconds between that re-check and the commit; closing it would need a lock shared with room creation and question save | A replaced image showing in a just-opened room |
| Pipeline catch-all hides a bug in our own code as a 415 | `logger.exception("image_pipeline_unexpected")` on every catch-all hit | That log event |
| The Host editor (ported unchanged by T4 MR3) strips image keys | MR C applies save-from-stored-config to it (§17, §22) | Images disappearing after an edit in the Host editor |

## 21. Exact Files Expected to Change

**New**
- `backend/app/models/image.py`
- `backend/app/migrations/versions/005_images.py`
- `backend/app/schemas/image_refs.py`
- `backend/app/services/image_service.py`
- `backend/app/routers/images.py`
- `tests/integration/test_images.py`
- `tests/unit/test_image_quota.py`
- `frontend/host/src/pages/ImagesPage.tsx`
- `frontend/host/src/components/ImagePicker.tsx`

**Modified (backend)**
- `backend/requirements.txt`
- `backend/app/config.py`
- `backend/app/common/exceptions.py`
- `backend/app/models/__init__.py`
- `backend/app/main.py`
- `backend/app/schemas/admin.py`
- `backend/app/schemas/game.py`
- `backend/app/services/game_service.py`
- `backend/app/services/report_service.py`
- `backend/app/routers/game.py`
- `backend/app/routers/admin.py`

**Modified (infra/tests)**
- `nginx/nginx.dev.conf`
- `tests/integration/requirements.txt`

**Modified (frontend)**
- `frontend/host/src/lib/api.ts`
- `frontend/host/src/types/game.ts`
- `frontend/host/src/App.tsx`
- `frontend/host/src/pages/CoursesPage.tsx`
- `frontend/host/src/pages/QuestionEditorPage.tsx`
- `frontend/host/src/pages/game/{QuestionPage,ResultsPage,GameOverPage}.tsx`
- `frontend/player/src/lib/api.ts`
- `frontend/player/src/types/game.ts`
- `frontend/player/src/pages/game/{QuestionPage,ResultsPage,GameOverPage}.tsx`
- `frontend/admin/src/pages/QuestionEditorPage.tsx` and `frontend/admin/src/lib/api.ts` **only if
  they still exist** (T4 MR4)

**Read only:** `backend/app/database.py` (`AsyncSessionLocal`).

**Context docs to update** (`.claude/rules/context-sync.md`): `backend/app/{models,schemas,services,routers}/CLAUDE.md`
and the touched frontend `pages/`/`lib/` docs.

## 22. Step-by-Step Implementation Plan

Three MRs from `main`, each leaving the app working.

**MR A: storage, API, validation, export/import (backend only).** It includes all of
export/import, because MR A is what makes image keys valid. If export stayed v1 until a later MR,
exporting a game with images in between would write raw course UUIDs into a v1 file, which MR A's
own v1 check would then reject.
1. Settings (`IMAGE_MAX_UPLOAD_BYTES`, `IMAGE_MAX_BYTES`, `IMAGE_COURSE_QUOTA_BYTES`), the three
   exceptions, and Pillow in requirements.
2. `Image` model, `__init__` registration, migration 005.
3. `schemas/image_refs.py`.
4. `image_service`: `validate_and_normalize`, `PILLOW_SLOTS`, `check_course_quota`, reference
   helpers, LRU cache.
5. `routers/images.py` (serving) + `main.py`; management endpoints in `routers/game.py`;
   `ImageResponse`.
6. `QuestionCreate` shape rules; the `update_question` re-validation (with the stored-prompt
   placeholder); `assert_images_usable` in create/update. **Before merging**, grep `scripts/` and
   `tests/integration/scenarios/` for option lists with blank entries. The new non-blank rule
   must not break them, and T5 forbids weakening tests. As of this writing, none of the literal
   option lists there has a blank entry.
7. v2 export, `import_game_bundle` (v1 check, defensive walk), and both routers reduced to auth
   plus a call.
8. Nginx limit.
9. MR A tests (§18). The MR description tells reviewers to run **`docker compose up --build`**
   (new dependency).
10. **Editors keep working (added during MR A's review, 2026-10-03).** The non-blank option rule
    (step 6) broke saving a `multiple_choice` question with an empty row: the Host and Admin
    editors filtered blank rows only for `multi_select`, and a new question starts with two empty
    rows. The 422 showed as `[object Object]`. So MR A also:
    - filters blank `multiple_choice` rows in both editors before saving (and computes
      `points_value` from the kept rows);
    - brings the **client error helper** (§12) forward from MR C into Host and Admin `api.ts`.

    The §22 check for blank options had looked only at `scripts/` and the test scenarios, not at
    the editors.

**Between MR A and MR C** image questions can exist (through the API and v2 import) while the
existing editors would still strip them on save. This is accepted: no UI creates image questions
until MR C, and MR C also makes every editor safe.

**MR B: gameplay rendering and report.** *(Its editor-safety step moved to MR C on 2026-10-04,
see MR C step 1. MR B may merge before or after MR C.)*
1. `imageUrl` and the four config types.
2. Host and player question, results and game-over screens (§12), with `onError` placeholders.
3. `report_service` embedding.

   **As built (2026-10-05):** `image_service.report_data_uri` plus `report_service._embed_images`.
   After MR C (!40) merged, the host's game screens reuse MR C's `ImageThumb` (one host image
   component) and every host image URL comes from `imageUrl` in `lib/api.ts`. The player's
   `ResultsPage.describeAnswer` gained its missing `multi_select` case, so the thumbnails have a
   line to sit on.
4. ~~Every editor that exists~~: moved to MR C step 1.
5. MR B tests.

**MR C: Host management UI and editor safety** (needs T4 MR3).
1. **Editor safety (moved from MR B, 2026-10-04).** In **every editor that exists**: the Host
   editor (T4 MR3's port) and Admin's until T4 MR4 removes it.
   - Save from the stored config, with the type-change exception (§12).
   - Options are rows of `{text, imageId, points}`, split into `options`, `option_image_ids` and
     `answer_points` only on save, so add, remove and blank-row filtering keep the lists aligned.
     Admin shows no images but carries `imageId` the same way.
   - A row with an image but blank text blocks the save with an inline message, because the server
     requires non-blank option text.
   - The Host editor shows `image_labeling` questions read-only until T7's canvas editor exists.
     A form that doesn't know the type must never build its payload.

   Why it moved: MR C rewrites the Host editor's option state anyway, its §18 checks can't pass
   without this, and it gets the editors safe sooner.

   **As built:** T7's `numeric_estimate` (!37) had already added `lib/configKeys.ts`
   (`CONFIG_KEYS_BY_TYPE`, `dropForeignConfigKeys`) and the stored-config save for its own type.
   MR C extends that same helper to every type (Admin gets a copy) instead of adding a second,
   image-only one. Admin also hides Edit for `numeric_estimate`, which its form doesn't know.
2. `ImagesPage` + route + `CoursesPage` link.
3. `ImagePicker` (also used by T7's canvas editor).
4. Editor image controls with `{text, imageId, points}` state and the alt field.
5. ~~The client error helper.~~ Done in MR A (step 10); MR C only checks it covers `postForm`
   uploads' 413/415 messages.
6. `tsc` and the manual checks (§18).

**After every MR:**
- `pytest tests/integration/ -q` green;
- `ruff check backend/ scripts/` and `ruff format --check backend/ scripts/` clean;
- `tsc --noEmit` clean in every touched app;
- context docs updated.

## 23. Definition of Done

- [ ] R1–R5 (§4) each demonstrably work on the Docker/Nginx stack.
- [ ] R4 is complete only when T7's canvas type registers its key with `locks_dimensions` and
      renders per §10.
- [ ] All MR A/B tests in §18 pass, and the full existing suite stays green (no test deleted or
      weakened, per T5).
- [ ] Every `sample_games/*.json` still imports.
- [ ] `ruff` and `tsc` are clean.
- [ ] Manual MR C checks done.
- [ ] Serving reviewed for no `get_db`, and the manual load check is done.
- [ ] No image bytes in questions, socket payloads or Redis (review).
- [ ] Every structlog event in §16 is emitted on its path (review).
- [ ] Context `CLAUDE.md` files updated for every touched directory.
- [ ] Partner 1 has been told the coordination points in §17.
- [ ] New UI themed with T9 tokens when T9 lands (tracked under T9).
- [ ] Each MR reviewed and approved by Partner 1; none self-approved.
