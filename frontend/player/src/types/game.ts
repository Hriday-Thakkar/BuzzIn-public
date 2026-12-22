// image_labeling (T7): numbered spots on an image, and the labels to place on them.
export interface LabelingSpot {
  id: string;
  x: number; // 0-1, relative to the image's width
  y: number; // 0-1, relative to the image's height
}

export interface LabelingLabel {
  id: string;
  text: string;
}

/** spot id -> label id */
export type Placements = Record<string, string>;

// One config shape for every type. image_labeling adds the canvas image, spots and labels;
// numeric_estimate adds `min`, `max` and `unit` (its answer key is never in the config).
export interface QuestionConfig {
  options?: string[];
  // T8 images (docs/plans/image-support.md section 9). The prompt image is host-only
  // during play (players never see the prompt), so it shows here only in the recap.
  prompt_image_id?: string | null;
  prompt_image_alt?: string;
  option_image_ids?: (string | null)[]; // parallel to options
  maxLength?: number;
  canvas_image_id?: string;
  canvas_image_alt?: string;
  spots?: LabelingSpot[];
  labels?: LabelingLabel[];
  min?: number;
  max?: number;
  unit?: string;
}

export type QuestionType =
  | 'multiple_choice'
  | 'true_false'
  | 'fill_in_the_blank'
  | 'multi_select'
  | 'image_labeling'
  | 'numeric_estimate';

export interface SyncStatePayload {
  status: 'LOBBY' | 'IN_PROGRESS' | 'COMPLETED' | 'ABANDONED';
  playerCount: number;
  questionLocked?: boolean;
}

export interface PlayerJoinedPayload {
  playerCount: number;
}

export interface QuestionPayload {
  questionId: number;
  questionNumber: number;
  totalQuestions: number;
  type: QuestionType;
  prompt: string;
  config: QuestionConfig;
  timeLimitSeconds: number;
  pointsValue: number;
  /** image_labeling, late join only: the board this player had already synced. */
  draftPlacements?: Placements;
  // numeric_estimate only: range text built by the server, never formatted in the browser.
  minText?: string | null;
  maxText?: string | null;
}

export interface AnswerResultPayload {
  questionId: number;
  isCorrect: boolean;
  pointsAwarded: number;
  totalScore: number;
  alreadyAnswered?: boolean;
}

// numeric_estimate reveal (ACCURACY). Fields can be null for a malformed stored question.
export interface NumericEstimateReveal {
  type: 'numeric_estimate';
  target: number | null;
  targetText: string | null;
  fullToleranceText: string | null;
  partialToleranceText: string | null;
}

export type PlayerAnswerReveal =
  | NumericEstimateReveal
  | { type: 'multiple_choice'; correctIndices: number[] }
  | { type: 'true_false'; correctValue: boolean }
  | { type: 'fill_in_the_blank'; acceptedAnswers: string[]; editDistance: number }
  | { type: 'completeness'; correct?: Placements } // correct: image_labeling only
  | { type: 'multi_select'; answerPoints: number[] }
  | { type: 'image_labeling'; correct: Placements };

export interface PlayerResultsPayload {
  questionId: number;
  answerReveal: PlayerAnswerReveal;
  yourPoints: number;
  yourScore: number;
  yourRank: number;
  playerCount: number;
  /** image_labeling: the board the server scored (null if none). */
  yourAnswer?: { placements: Placements } | null;
  // numeric_estimate only: the stored guess as text (null if the player did not answer),
  // from the server so it survives a page reload.
  yourAnswerText?: string | null;
}

export interface QuestionSummaryItem {
  questionId: number;
  prompt: string;
  type: QuestionType;
  gradingType: 'ACCURACY' | 'COMPLETENESS';
  config: QuestionConfig;
  pointsAwarded: number;
  maxPoints: number;
  answerTimeMs: number | null;
  playerAnswer: PlayerAnswer | null;
  playerAnswerText?: string | null;  // numeric_estimate only
  answerReveal: PlayerAnswerReveal;
}

export interface PlayerAnswer {
  selectedIndex?: number;
  selectedValue?: boolean;
  text?: string;
  selectedIndices?: number[];
  placements?: Placements;
  value?: number; // numeric_estimate
}

export interface PlayerGameOverPayload {
  yourFinalScore: number;
  yourFinalRank: number;
  playerCount: number;
  questionSummary: QuestionSummaryItem[];
}

export type PlayerPhase = 'lobby' | 'question' | 'feedback' | 'results' | 'gameover';
