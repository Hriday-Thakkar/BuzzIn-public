# frontend/admin/src/components/

## Purpose

Reusable presentational primitives for the Admin app. Only `components/ui/` — three components,
no `TimerBar` (Admin has no live countdown anywhere, unlike Host/Player).

## Contents

- **`ui/button.tsx`**, **`ui/card.tsx`**, **`ui/input.tsx`** — **byte-for-byte identical** to
  Host's versions (confirmed via `diff`, zero differences). Same variants, same sizing, same
  hardcoded slate/indigo/red palette.
- **`ThemeToggle.tsx`** (T9) — the sun/moon switch: `variant="floating"` pins it top-right on pages
  with no sidebar, `variant="inline"` is a row in a sidebar. At least 44px, labelled "Switch to
  light/dark theme". Same file in all three apps.

## How it fits in

Composed directly by every page in `../pages/` — there's no intermediate feature-component layer
here either (same pattern as Host): table rows, form panels, and wizards are all built inline
inside the page files that use them (e.g. `UserDetailPage.tsx`'s Course Access panel, defined in
its own page file, not extracted here).

## Gotchas

- **Being identical to Host's copies is exactly the problem T9 solves.** There's no shared
  component package — `button.tsx`/`card.tsx`/`input.tsx` exist as three independent copies
  (Host, Player, Admin), all hardcoding the same palette. A token-system pass will need to touch
  all three copies unless T9 also introduces a shared package, which is worth deciding explicitly
  in the T9 design doc rather than defaulting to "edit all three by hand."
- No feedback/toast/modal primitive exists anywhere in Admin — every confirm action uses the
  browser's native `confirm()` (see `GuestsPage.tsx`, `UserDetailPage.tsx`; `SessionsPage.tsx`
  uses a two-step inline confirm pattern instead). If a consistent dialog is wanted, introduce a
  real component rather than adding more `confirm()` calls.
