// Checks the numeric_estimate editor helpers (src/lib/numeric.ts, src/lib/configKeys.ts)
// against a table, since the repo has no JS test runner and adding one is out of scope.
//
// Run by hand (CI does not run it: its frontend job uses node:20, which cannot run TS):
//   node frontend/host/scripts/check-numeric-fields.ts        # Node 23.6 or newer
//   node --experimental-strip-types frontend/host/scripts/check-numeric-fields.ts   # 22.6 to 23.5
// Exits non-zero on the first mismatch. This file lives outside src/, so `tsc --noEmit`
// does not compile it.

import { dropForeignConfigKeys } from '../src/lib/configKeys.ts';
import { buildNumericPayload, checkNumericFields, parseAuthorNumber } from '../src/lib/numeric.ts';

let failures = 0;
function check(name: string, actual: unknown, expected: unknown) {
  const same = JSON.stringify(actual) === JSON.stringify(expected);
  if (!same) {
    failures += 1;
    console.error(`FAIL ${name}\n  expected ${JSON.stringify(expected)}\n  actual   ${JSON.stringify(actual)}`);
  }
}

// ---- parseAuthorNumber: a dot only, leading-dot and exponents allowed ----
const numbers: [string, number | null][] = [
  ['5', 5], ['-5', -5], ['0', 0], ['-0', 0], ['1.5', 1.5], ['-1.5', -1.5], ['.5', 0.5],
  ['-.5', -0.5], ['1e-7', 1e-7], ['2E3', 2000], ['1.5e+3', 1500], [' 7 ', 7],
  ['1,5', null], ['1,000', null], ['5.', null], ['+5', null], ['1 000', null], ['', null],
  ['-', null], ['.', null], ['abc', null], ['1e', null], ['−5', null], ['9'.repeat(400), null],
];
for (const [text, expected] of numbers) check(`parse ${JSON.stringify(text.slice(0, 20))}`, parseAuthorNumber(text), expected);
check('String(1e-7) can be saved back unchanged', parseAuthorNumber(String(1e-7)), 1e-7);

// ---- checkNumericFields ----
const ok = { min: '0', max: '100', unit: 'm', target: '50', full: '5', partial: '20', fraction: '0.5', accuracy: true };
const problem = (patch: Partial<typeof ok>) => checkNumericFields({ ...ok, ...patch }) !== null;
check('a valid ACCURACY form has no problem', checkNumericFields(ok), null);
check('a valid COMPLETENESS form needs no answer key', checkNumericFields({ ...ok, target: '', full: '', partial: '', fraction: '', accuracy: false }), null);
check('min == max', problem({ min: '5', max: '5' }), true);
check('min > max', problem({ min: '9', max: '1' }), true);
check('a comma decimal is refused', problem({ min: '0,5' }), true);
check('too narrow (absolute)', problem({ min: '0', max: '1e-9' }), true);
check('too narrow (relative)', problem({ min: String(1e12 - 1), max: '1e12' }), true);
check('target out of range', problem({ target: '500' }), true);
check('negative tolerance', problem({ full: '-1' }), true);
check('tolerance wider than the range', problem({ full: '101' }), true);
check('partial without fraction', problem({ fraction: '' }), true);
check('fraction without partial', problem({ partial: '' }), true);
check('partial not wider than full', problem({ partial: '5' }), true);
check('fraction 0', problem({ fraction: '0' }), true);
check('fraction 1', problem({ fraction: '1' }), true);
check('unit too long (21 characters)', problem({ unit: 'x'.repeat(21) }), true);
check('unit may have 20 emoji (counted in code points)', problem({ unit: '🙂'.repeat(20) }), false);
check('a control character in the unit', problem({ unit: 'a\nb' }), true);
check('a bidi override in the unit', problem({ unit: 'a‮b' }), true);
check('no partial band at all is fine', problem({ partial: '', fraction: '' }), false);
// 0.7 - 0.4 is 0.29999999999999993 in floats: the server accepts a tolerance of 0.3 here,
// so the client must not reject it.
check('float trap: tolerance 0.3 on [0.4, 0.7] is accepted', problem({ min: '0.4', max: '0.7', target: '0.5', full: '0.3', partial: '', fraction: '' }), false);

// ---- buildNumericPayload: built from the stored config ----
const form = { min: '0', max: '100', unit: ' m ', target: '50', full: '5', partial: '20', fraction: '0.5' };
const created = buildNumericPayload(form, true, {}, null);
check('new question: config', created.config, { min: 0, max: 100, unit: 'm' });
check('new question: answer_data', created.answer_data, { target: 50, full_tolerance: 5, partial_tolerance: 20, partial_fraction: 0.5 });

const image = { prompt_image_id: '11111111-1111-4111-8111-111111111111', prompt_image_alt: 'A tower', stray: 1 };
check('editing keeps keys the editor does not manage', buildNumericPayload(form, true, { ...image, min: 9, max: 9, unit: 'old' }, 'numeric_estimate').config, { ...image, min: 0, max: 100, unit: 'm' });
check('a cleared unit is removed, not kept', buildNumericPayload({ ...form, unit: '  ' }, true, { unit: 'm', min: 0, max: 1 }, 'numeric_estimate').config, { min: 0, max: 100 });
check('a type change drops keys numeric_estimate does not use', buildNumericPayload(form, true, { options: ['a', 'b'], option_image_ids: [null, null], prompt_image_id: image.prompt_image_id, prompt_image_alt: 'A tower' }, 'multiple_choice').config, { prompt_image_id: image.prompt_image_id, prompt_image_alt: 'A tower', min: 0, max: 100, unit: 'm' });
check('COMPLETENESS sends no answer key', buildNumericPayload(form, false, {}, null).answer_data, {});
check('no partial band when either half is blank', buildNumericPayload({ ...form, fraction: '' }, true, {}, null).answer_data, { target: 50, full_tolerance: 5 });
check('exponent notation round-trips', buildNumericPayload({ ...form, min: '1e-7', max: '1' }, true, {}, null).config.min, 1e-7);

// ---- dropForeignConfigKeys ----
check('drop for fill_in_the_blank', dropForeignConfigKeys({ options: ['a'], maxLength: 5, min: 0 }, 'fill_in_the_blank'), { maxLength: 5 });
check('an unknown type passes through', dropForeignConfigKeys({ a: 1 }, 'future_type'), { a: 1 });

if (failures > 0) {
  console.error(`\n${failures} check(s) failed`);
  process.exit(1);
}
console.log('check-numeric-fields: all checks passed');
