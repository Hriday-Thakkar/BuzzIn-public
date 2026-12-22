// Author-side helpers for the numeric_estimate question editor
// (docs/plans/numeric-estimate.md, "Host editor"). Pure, with no imports, so they can be
// checked on their own (see ../../scripts/check-numeric-fields.ts).
//
// The server is the authority: it re-validates every save with exact Decimal arithmetic.
// These checks only give fast feedback, so they are deliberately tolerant at the edges
// (a float comparison must never reject an input the server would accept).

import { dropForeignConfigKeys } from './configKeys.ts';

const LIMIT = 1e12;
const UNIT_MAX_LEN = 20;
const MIN_RANGE_WIDTH = 1e-6;
const RANGE_RATIO = 1e9;

// An author types on a keyboard, not a phone keypad: a dot only (a comma is an error),
// a leading-dot decimal is fine, and exponent notation is accepted so a stored value
// such as 1e-7, shown by String(n), can be saved back unchanged.
const AUTHOR_NUMBER = /^-?(\d+(\.\d+)?|\.\d+)([eE][-+]?\d+)?$/;

/** The number the author typed, or null if it is not one (or is not finite). */
export function parseAuthorNumber(text: string): number | null {
  const trimmed = text.trim();
  if (!AUTHOR_NUMBER.test(trimmed)) return null;
  const n = Number(trimmed);
  if (!Number.isFinite(n)) return null;
  return n === 0 ? 0 : n; // -0 becomes 0
}

export interface NumericFields {
  min: string;
  max: string;
  unit: string;
  target: string;
  full: string;
  partial: string;
  fraction: string;
  /** ACCURACY needs an answer key; COMPLETENESS only needs the range. */
  accuracy: boolean;
}

// a <= b, allowing for float rounding (0.7 - 0.4 is 0.29999999999999993 in floats).
function lte(a: number, b: number): boolean {
  return a <= b + 1e-9 * Math.max(1, Math.abs(b));
}

function inLimit(n: number): boolean {
  return Math.abs(n) <= LIMIT;
}

/** The first problem with the fields, as a sentence for the author, or null if none. */
export function checkNumericFields(f: NumericFields): string | null {
  const min = parseAuthorNumber(f.min);
  const max = parseAuthorNumber(f.max);
  if (min === null || !inLimit(min)) return 'Minimum must be a number (at most 1e12 in size).';
  if (max === null || !inLimit(max)) return 'Maximum must be a number (at most 1e12 in size).';
  if (!(min < max)) return 'Minimum must be less than maximum.';
  const width = max - min;
  if (width < MIN_RANGE_WIDTH || width * RANGE_RATIO < Math.max(Math.abs(min), Math.abs(max))) {
    return 'The range is too narrow for where it sits: it must be at least 0.000001 wide and at least a billionth of the larger end.';
  }

  const unit = f.unit.trim();
  if ([...unit].length > UNIT_MAX_LEN) return `Unit must be at most ${UNIT_MAX_LEN} characters.`;
  // eslint-disable-next-line no-control-regex
  if (/[\u0000-\u001f\u007f-\u009f​-‏‪-‮⁠-⁤﻿]/.test(unit)) {
    return 'Unit must not contain control or invisible formatting characters.';
  }

  if (!f.accuracy) return null;

  const target = parseAuthorNumber(f.target);
  if (target === null || !inLimit(target)) return 'Target must be a number.';
  if (!lte(min, target) || !lte(target, max)) return 'Target must be between the minimum and maximum.';

  const full = parseAuthorNumber(f.full);
  if (full === null || !inLimit(full)) return 'Full-credit tolerance must be a number.';
  if (full < 0 || !lte(full, width)) {
    return 'Full-credit tolerance must be from 0 up to the width of the range.';
  }

  const hasPartial = f.partial.trim() !== '';
  const hasFraction = f.fraction.trim() !== '';
  if (hasPartial !== hasFraction) {
    return 'Give both the partial-credit tolerance and the fraction of points, or neither.';
  }
  if (hasPartial) {
    const partial = parseAuthorNumber(f.partial);
    if (partial === null || !inLimit(partial)) return 'Partial-credit tolerance must be a number.';
    if (!(partial > full) || !lte(partial, width)) {
      return 'Partial-credit tolerance must be larger than the full-credit tolerance, and at most the width of the range.';
    }
    const fraction = parseAuthorNumber(f.fraction);
    if (fraction === null || !(fraction > 0 && fraction < 1)) {
      return 'Fraction of points must be a number between 0 and 1 (not including either).';
    }
  }
  return null;
}

export type NumericForm = Omit<NumericFields, 'accuracy'>;

/**
 * The `config` and `answer_data` to save. The config is built from the stored one: it is
 * spread first, so keys this editor does not manage (a prompt image, say) survive a save,
 * and only the keys it manages are overwritten. If the question was another type, the
 * stored keys numeric_estimate does not use are dropped first. A cleared unit is removed,
 * and the unit is trimmed (the server requires an already-trimmed unit).
 */
export function buildNumericPayload(
  n: NumericForm,
  accuracy: boolean,
  baseConfig: Record<string, unknown>,
  baseType: string | null,
): { config: Record<string, unknown>; answer_data: Record<string, unknown> } {
  const kept =
    baseType === 'numeric_estimate'
      ? { ...baseConfig }
      : dropForeignConfigKeys(baseConfig, 'numeric_estimate');
  const config: Record<string, unknown> = {
    ...kept,
    min: parseAuthorNumber(n.min),
    max: parseAuthorNumber(n.max),
  };
  const unit = n.unit.trim();
  if (unit) config['unit'] = unit;
  else delete config['unit'];

  const answer_data: Record<string, unknown> = {};
  if (accuracy) {
    answer_data['target'] = parseAuthorNumber(n.target);
    answer_data['full_tolerance'] = parseAuthorNumber(n.full);
    if (n.partial.trim() !== '' && n.fraction.trim() !== '') {
      answer_data['partial_tolerance'] = parseAuthorNumber(n.partial);
      answer_data['partial_fraction'] = parseAuthorNumber(n.fraction);
    }
  }
  return { config, answer_data };
}
