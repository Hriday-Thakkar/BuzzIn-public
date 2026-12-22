// Pure helpers for reviewing and editing a draft question. The editor never edits
// `answer_data` directly: it edits the INPUTS (correct flags, target, tolerances) and
// this module rebuilds `answer_data` with the same rules the server's builder uses, so an
// edited question stays valid by construction. The server (QuestionCreate at import)
// remains the authority; `validateQuestion` only catches mistakes early.

import type { Draft, GameMeta, QType, Question } from './types';

export const MIN_PROMPT = 1;
export const MAX_PROMPT = 2000;

export interface EditForm {
  prompt: string;
  options: string[];
  correct: number[]; // multiple_choice (one) / multi_select (many)
  tf: boolean;
  accepted: string[];
  min: string;
  max: string;
  target: string;
  full: string;
  partial: string;
  unit: string;
  points: string;
  time: string;
}

const num = (v: unknown): number | null =>
  typeof v === 'number' && Number.isFinite(v) ? v : null;

export const isParticipation = (q: Question) => q.grading_type === 'COMPLETENESS';

export function multiSelectPoints(nOptions: number, correct: number[], points: number): number[] {
  const base = Math.floor(points / correct.length);
  const extra = points - base * correct.length;
  const out = new Array<number>(nOptions).fill(-base);
  [...correct]
    .sort((a, b) => a - b)
    .forEach((idx, rank) => {
      out[idx] = base + (rank < extra ? 1 : 0);
    });
  return out;
}

/** The form for a question, read back from its stored shape. */
export function toForm(q: Question): EditForm {
  const cfg = q.config as Record<string, unknown>;
  const ans = q.answer_data as Record<string, unknown>;
  const options = Array.isArray(cfg.options) ? (cfg.options as string[]) : [];
  const pts = Array.isArray(ans.answer_points) ? (ans.answer_points as number[]) : [];
  const tfPts = (ans.answer_points ?? {}) as { true?: number; false?: number };
  const s = (v: unknown) => (num(v) === null ? '' : String(v));
  return {
    prompt: q.prompt,
    options,
    correct: pts.map((p, i) => (p > 0 ? i : -1)).filter((i) => i >= 0),
    tf: (tfPts.true ?? 0) > 0,
    accepted: Array.isArray(ans.acceptedAnswers) ? (ans.acceptedAnswers as string[]) : [],
    min: s(cfg.min),
    max: s(cfg.max),
    target: s(ans.target),
    full: s(ans.full_tolerance),
    partial: s(ans.partial_tolerance),
    unit: typeof cfg.unit === 'string' ? cfg.unit : '',
    points: String(q.points_value),
    time: String(q.time_limit_seconds),
  };
}

const parse = (v: string): number | null => {
  if (v.trim() === '') return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
};

const tidy = (n: number) => Number(n.toFixed(6));

/** Build the question for `form`, or the list of problems preventing it. */
export function fromForm(q: Question, f: EditForm): { question: Question | null; errors: string[] } {
  const errors: string[] = [];
  const prompt = f.prompt.replace(/\s+/g, ' ').trim();
  if (prompt.length < MIN_PROMPT) errors.push('The question text is empty.');
  if (prompt.length > MAX_PROMPT) errors.push(`The question text is over ${MAX_PROMPT} characters.`);
  const points = parse(f.points);
  if (points === null || !Number.isInteger(points) || points < 1 || points > 100000) {
    errors.push('Points must be a whole number from 1 to 100000.');
  }
  const time = parse(f.time);
  if (time === null || !Number.isInteger(time) || time < 2 || time > 300) {
    errors.push('Time limit must be a whole number of seconds from 2 to 300.');
  }
  const pv = points ?? q.points_value;
  const accuracy = q.grading_type === 'ACCURACY';
  let config: Record<string, unknown> = {};
  let answer: Record<string, unknown> = {};

  if (q.type === 'multiple_choice' || q.type === 'multi_select') {
    const options = f.options.map((o) => o.replace(/\s+/g, ' ').trim());
    if (options.length < 2 || options.length > 6) errors.push('Use 2 to 6 answer options.');
    if (options.some((o) => !o)) errors.push('Every answer option needs text.');
    if (new Set(options.map((o) => o.toLowerCase())).size !== options.length) {
      errors.push('Answer options must be different from each other.');
    }
    config = { options };
    if (accuracy) {
      const correct = f.correct.filter((i) => i < options.length);
      if (q.type === 'multiple_choice') {
        if (correct.length !== 1) errors.push('Mark exactly one correct option.');
        else answer = { answer_points: options.map((_, i) => (i === correct[0] ? pv : 0)) };
      } else if (correct.length < 1 || correct.length >= options.length) {
        errors.push('Mark at least one correct option, and leave at least one incorrect.');
      } else {
        answer = { answer_points: multiSelectPoints(options.length, correct, pv) };
      }
    }
  } else if (q.type === 'true_false') {
    if (accuracy) answer = { answer_points: { true: f.tf ? pv : 0, false: f.tf ? 0 : pv } };
  } else if (q.type === 'fill_in_the_blank') {
    if (accuracy) {
      const seen = new Map<string, string>();
      f.accepted.map((a) => a.replace(/\s+/g, ' ').trim()).filter(Boolean).forEach((a) => {
        if (!seen.has(a.toLowerCase())) seen.set(a.toLowerCase(), a);
      });
      const accepted = [...seen.values()].slice(0, 5);
      if (accepted.length === 0) errors.push('Add at least one accepted answer.');
      const tolerant = accepted.every((a) => a.length >= 5 && !/\d/.test(a));
      answer = {
        acceptedAnswers: accepted,
        answerPoints: accepted.map(() => pv),
        editDistance: tolerant ? 1 : 0,
      };
    }
  } else if (q.type === 'numeric_estimate') {
    const min = parse(f.min);
    const max = parse(f.max);
    if (min === null || max === null || !(min < max)) {
      errors.push('Enter a range where the minimum is less than the maximum.');
    } else {
      config = { min, max };
      const unit = f.unit.trim();
      if (unit.length > 20) errors.push('The unit can be at most 20 characters.');
      else if (unit) config = { ...config, unit };
      if (accuracy) {
        const target = parse(f.target);
        const full = parse(f.full);
        const partial = f.partial.trim() === '' ? null : parse(f.partial);
        const width = max - min;
        if (target === null || target < min || target > max) {
          errors.push('The target must be a number between the minimum and the maximum.');
        } else if (full === null || full < 0 || full > width) {
          errors.push('The full-points tolerance must be between 0 and the width of the range.');
        } else if (partial !== null && (partial <= full || partial > width)) {
          errors.push('The partial-points tolerance must be larger than the full one and fit in the range.');
        } else {
          answer = { target, full_tolerance: full };
          if (partial !== null) answer = { ...answer, partial_tolerance: tidy(partial), partial_fraction: 0.5 };
        }
      }
    }
  }
  if (errors.length) return { question: null, errors };
  return {
    question: {
      type: q.type,
      grading_type: q.grading_type,
      prompt,
      config,
      answer_data: answer,
      time_limit_seconds: time as number,
      points_value: pv,
    },
    errors: [],
  };
}

/** Problems with a stored question (used to disable Save and to flag cards). */
export function validateQuestion(q: Question): string[] {
  return fromForm(q, toForm(q)).errors;
}

export function validateGame(game: GameMeta): string[] {
  const errors: string[] = [];
  if (!game.title.trim()) errors.push('The game needs a title.');
  if (game.title.length > 255) errors.push('The game title is over 255 characters.');
  if (game.description.length > 5000) errors.push('The description is over 5000 characters.');
  return errors;
}

/** The bundle the EXISTING import endpoint reads: only import-format fields. */
export function buildBundle(draft: Draft) {
  return {
    format: 'buzzer/game',
    version: 1,
    game: {
      title: draft.game.title.trim(),
      description: draft.game.description,
      max_players: draft.game.max_players,
    },
    questions: draft.questions.map(({ question: q }) => ({
      type: q.type,
      grading_type: q.grading_type,
      prompt: q.prompt,
      config: q.config,
      answer_data: q.answer_data,
      time_limit_seconds: q.time_limit_seconds,
      points_value: q.points_value,
    })),
  };
}

/** Plain-language summary of the correct answer(s), for the card. */
export function describeAnswer(q: Question): string {
  if (isParticipation(q)) return 'Participation question: every answer earns full points.';
  const f = toForm(q);
  switch (q.type as QType) {
    case 'true_false':
      return `Correct answer: ${f.tf ? 'True' : 'False'}`;
    case 'fill_in_the_blank':
      return `Accepted answers: ${f.accepted.join(', ')}`;
    case 'numeric_estimate': {
      const unit = f.unit ? ` ${f.unit}` : '';
      const partial = f.partial ? `, partial points within ±${f.partial}` : '';
      return `Target: ${f.target}${unit} (full points within ±${f.full}${partial}); range ${f.min} to ${f.max}`;
    }
    default:
      return '';
  }
}
