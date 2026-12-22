# frontend/admin/src/pages/

## Purpose

Every screen in the Admin app — 6 pages, all gated behind `RequireAdmin` + the sidebar
`AdminLayout` shell (both defined in `../App.tsx`, not here). After T4 this directory holds only
**platform-wide** work: users and their course access, course creation, guests, and the cross-host
session list. Host-scoped work (games, questions, rosters, a host's own sessions) lives in
`frontend/host/src/pages/`; the game, question-editor and roster pages that used to be here were
deleted in T4 MR4 so there is one implementation, not two.

## Contents

- **`LoginPage.tsx`** (63 lines) — local username/password only, **no OAuth2/NetID option**
  (unlike Host's and Player's login screens) — deliberate, since Admin is local-account-only by
  design.
- **`CoursesPage.tsx`** (182 lines) — course CRUD: list (`GET /admin/courses`), inline create
  (`POST`), inline edit (`PUT`), and a **"Manage in Host App"** link per course. The link is a plain
  anchor to `/host/courses/{id}/games` (via `../lib/hostApp.ts`), same tab: Host is a separate app,
  and an admin passes its course checks through the role bypass. It is an `<a>` styled like the
  outline `Button` because a button inside a link is invalid HTML. No delete (courses aren't
  deletable via the API at all). **Admin-only** — Host's `HomePage.tsx` only *reads* the courses it
  has HOST access to via a different endpoint (`/game/my-courses`).
- **`UsersPage.tsx`** (119 lines) — lists local/netid accounts (excludes guests), inline create
  form for local accounts (`POST /admin/users`). **Admin-only, no host equivalent needed** — user
  account management is inherently platform scope.
- **`UserDetailPage.tsx`** (346 lines, shrank from 460 when the Game Access panel was removed) —
  single-user profile: edit (conditionally submits only changed
  fields, optional password reset), delete (blocked for `role==='ADMIN'`). One access panel now:
  **Course Access** (multi-select grant with a per-row HOST/PLAYER toggle → parallel `POST
  /admin/users/:id/course-access` calls; revoke via `DELETE .../course-access/:courseId`).
  **This is where a user becomes a host in the first place** — admin-only today, no self-service
  or host-facing equivalent, and T4 doesn't change that (granting access stays an admin action;
  T4 is about what a user *does* once they have HOST access). The separate **Game Access** panel
  this page used to have is gone (T4, migration 004) — course-HOST access now implies access to
  every game under that course, so there's no per-game grant to manage anymore.
- **`GuestsPage.tsx`** (132 lines) — lists guest (email-only) accounts, a merge form
  (`POST /admin/users/merge-guest` — promotes-in-place or re-attributes scores depending on
  whether a real account exists yet, see `../../../../backend/app/routers/CLAUDE.md`), delete.
  **Admin-only.** `game.py`'s host-facing mirror of this exists but is *stricter* (404s instead of
  promoting) — don't assume this page's full behavior is available to a host.
- **`SessionsPage.tsx`** (370 lines) — **cross-host** session list (`GET /admin/sessions`, all
  hosts, all courses — this specific visibility is inherently admin-only), status-filter tabs,
  per-session "Report" (standalone HTML) and an expandable "Export" panel (Canvas gradebook vs raw
  CSV format, assignment title/ID, SIS domain, roster-only + per-question toggles), and
  two-step-confirm delete via `DELETE /game/sessions/:id`. **Stays in Admin, unmodified** (T4
  repositioned it lower in the nav): the cross-host list is inherently admin-only. A host's own
  sessions are on Host's `SessionsPage` (raw CSV only; the `canvas` gradebook format and its
  options panel are admin-only, see backend `routers/CLAUDE.md`).

## How it fits in

`../App.tsx`'s `AdminLayout` (a persistent sidebar: Users, Courses, Guests, Sessions, then an
"Open Host App" link) wraps every route here except `/login`; `/users` is the landing page, also
after login. Every page calls `../lib/api.ts` exclusively — no Socket.io anywhere in this app.

## Gotchas

- **Don't re-add host pages here.** Games, the question editor and rosters belong to Host
  (`frontend/host/src/pages/CLAUDE.md`). If Admin needs a shortcut, add a link, as `CoursesPage`
  does.
- **The Host link needs one origin.** It works under nginx (`/admin/` and `/host/`, shared
  `localStorage` token) and not across two `vite` dev ports; see `../../CLAUDE.md`.
- **Stays admin-only on purpose:** `UsersPage`, `UserDetailPage`'s Course Access panel (this is
  where a user becomes a host), `GuestsPage`, and `SessionsPage`'s cross-host list.
- **Deleting the host pages dropped their last Admin fixes.** An admin editor copy of
  `QuestionEditorPage` had been kept in step with the stricter question rules until MR4;
  that logic now exists only in Host's editor.
- **Every "delete" and "cancel" confirmation uses the browser's native `confirm()`** — no custom
  dialog component exists anywhere in this app (see `../components/CLAUDE.md`).
- Same hardcoded-palette situation as everywhere else — T9 will touch every file in this
  directory too.
