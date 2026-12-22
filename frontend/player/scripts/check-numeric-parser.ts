// Checks the numeric_estimate helpers in src/lib/numeric.ts against the decision table in
// docs/plans/numeric-estimate.md ("The input"), since the repo has no JS test runner and
// adding one is out of scope.
//
// Run by hand (CI does not run it: its frontend job uses node:20, which cannot run TS):
//   node frontend/player/scripts/check-numeric-parser.ts        # Node 23.6 or newer
//   node --experimental-strip-types frontend/player/scripts/check-numeric-parser.ts   # 22.6 to 23.5
// Exits non-zero on the first mismatch. This file lives outside src/, so `tsc --noEmit`
// does not compile it, and src/lib/numeric.ts therefore uses only erasable TypeScript.

import { TIER_LABEL, describeNumeric, parseNumeric, tierFor } from '../src/lib/numeric.ts';

let failures = 0;
function check(name: string, actual: unknown, expected: unknown) {
  if (!Object.is(actual, expected)) {
    failures += 1;
    console.error(`FAIL ${name}\n  expected ${String(expected)}\n  actual   ${String(actual)}`);
  }
}

// ---- parseNumeric: the spec's decision table ----
const rows: [string, number | null | 'ambiguous'][] = [
  // a number
  ['5', 5], ['-5', -5], ['0', 0], ['-0', 0], ['1.5', 1.5], ['-1.5', -1.5], ['1,5', 1.5],
  ['-1,5', -1.5], ['.5', 0.5], ['-.5', -0.5], [',5', 0.5], ['1.000', 1], ['1234,567', 1234.567],
  ['  7  ', 7], ['0.30', 0.3],
  // ambiguous: a comma followed by exactly three digits, one to three digits before it
  ['1,000', 'ambiguous'], ['12,500', 'ambiguous'], ['0,500', 'ambiguous'], ['-1,000', 'ambiguous'],
  ['999,999', 'ambiguous'],
  // not a number
  ['5.', null], ['+5', null], ['1e3', null], ['1 000', null], ['1,000,000', null], ['5-', null],
  ['−5', null], ['', null], ['   ', null], ['-', null], ['.', null], [',', null], ['abc', null],
  ['1.2.3', null], ['1,2,3', null], ['--5', null], ['5%', null], ['0x10', null],
  ['9'.repeat(400), null],
];
for (const [text, expected] of rows) {
  check(`parseNumeric(${JSON.stringify(text.length > 20 ? text.slice(0, 12) + '...' : text)})`, parseNumeric(text), expected);
}
check('-0 becomes a real zero (not negative zero)', Object.is(parseNumeric('-0'), 0), true);
check('a decimal comma is the same number as a dot', parseNumeric('3,14'), parseNumeric('3.14'));

// ---- describeNumeric: joins server text, never formats ----
check('text with a unit', describeNumeric('50', 'm'), '50 m');
check('text without a unit', describeNumeric('50'), '50');
check('an empty unit is no unit', describeNumeric('50', ''), '50');
check('null text', describeNumeric(null, 'm'), null);
check('undefined text', describeNumeric(undefined), null);
check('a number is shown exactly as the server sent it', describeNumeric('0.0000001', '°C'), '0.0000001 °C');

// ---- tierFor: from the score ----
check('full points is spot on', tierFor(1000, 1000), 'spot');
check('single-precision slack: 999.999 is still spot on', tierFor(999.999, 1000), 'spot');
check('half points is close', tierFor(500, 1000), 'close');
check('a rounded-to-zero partial band is a miss', tierFor(0, 1000), 'miss');
check('zero points value has no tier', tierFor(0, 0), 'recorded');
check('an unknown points value has no tier', tierFor(500, undefined), 'recorded');
check('labels', [TIER_LABEL.spot, TIER_LABEL.close, TIER_LABEL.miss, TIER_LABEL.recorded].join('|'), 'Spot on!|Close|Not quite|Recorded');

if (failures > 0) {
  console.error(`\n${failures} check(s) failed`);
  process.exit(1);
}
console.log(`check-numeric-parser: all ${rows.length} parser rows and the helper checks passed`);
