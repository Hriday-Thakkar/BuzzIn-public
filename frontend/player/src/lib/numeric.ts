// Player-side helpers for the numeric_estimate question type
// (docs/plans/numeric-estimate.md, "Player"). Pure, with no imports and only erasable
// TypeScript syntax, so they can be checked on their own
// (see ../../scripts/check-numeric-parser.ts).
//
// The server is the authority: it re-checks every answer. This module decides what the
// player's text means, and how the server's strings and the score are worded. It never
// formats a number for display: every displayed number arrives from the server as text.

export type ParsedNumber = number | null | 'ambiguous';

// What a player may type: an optional minus, digits with an optional dot or comma decimal
// part, or a leading-dot decimal. No plus sign, exponent, trailing separator or spaces.
const NUMBER_TEXT = /^-?(\d+([.,]\d+)?|[.,]\d+)$/;
// "1,000" or "12,500": one to three digits, a comma, exactly three digits. It could be a
// thousands separator or a decimal comma, and getting it wrong silently submits 1 instead
// of 1000, so it is refused and the player is asked to use a dot.
const AMBIGUOUS = /^-?\d{1,3},\d{3}$/;

/**
 * What the player typed, as a number; null if it is not a number; "ambiguous" for the
 * comma case above. Never throws.
 */
export function parseNumeric(text: string): ParsedNumber {
  const trimmed = text.trim();
  if (!NUMBER_TEXT.test(trimmed)) return null;
  if (AMBIGUOUS.test(trimmed)) return 'ambiguous';
  const n = Number(trimmed.replace(',', '.'));
  if (!Number.isFinite(n)) return null; // a digit string so long it overflows
  return n === 0 ? 0 : n; // -0 becomes 0
}

/** "{text} {unit}", or just the text. Joins server strings; it never formats a number. */
export function describeNumeric(
  text: string | null | undefined,
  unit?: string | null,
): string | null {
  if (text === null || text === undefined) return null;
  return unit ? `${text} ${unit}` : text;
}

export type Tier = 'spot' | 'close' | 'miss' | 'recorded';

/**
 * How close the guess was, from the score. `pointsValue` is the question's full value; when
 * it is unknown or zero no tier is meaningful, so the result is just "recorded". Stored
 * points are single precision, so "full" allows half a hundredth of slack.
 */
export function tierFor(points: number, pointsValue: number | undefined): Tier {
  if (pointsValue === undefined || !(pointsValue > 0)) return 'recorded';
  if (points >= pointsValue - 0.005) return 'spot';
  if (points > 0) return 'close';
  return 'miss';
}

export const TIER_LABEL: Record<Tier, string> = {
  spot: 'Spot on!',
  close: 'Close',
  miss: 'Not quite',
  recorded: 'Recorded',
};
