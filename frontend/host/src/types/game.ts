export interface PlayerInfo {
  userId: string;
  displayName: string;
}

export interface SyncStatePayload {
  status: 'LOBBY' | 'IN_PROGRESS' | 'COMPLETED' | 'ABANDONED';
  players: PlayerInfo[];
  playerCount: number;
  questionPhase?: 'QUESTION' | 'RESULTS' | null;
  currentQuestion?: QuestionPayload | null;
  questionLocked?: boolean;
  timerRemainingSeconds?: number | null;
}

export interface PlayerJoinedPayload {
  userId: string;
  displayName: string;
  playerCount: number;
}

export interface PlayerLeftPayload {
  userId: string;
  playerCount: number;
}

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

export type QuestionType =
  | 'multiple_choice'
  | 'true_false'
  | 'fill_in_the_blank'
  | 'multi_select'
  | 'image_labeling'
  | 'numeric_estimate';

// One config shape for every type. numeric_estimate adds `min`/`max`/`unit` (its answer key
// is never in the config); image_labeling adds the canvas image, spots and labels.
export interface QuestionConfig {
  options?: string[];
  // T8 images (docs/plans/image-support.md section 9)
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

export interface QuestionPayload {
  questionId: number;
  questionNumber: number;
  totalQuestions: number;
  type: QuestionType;
  gradingType: 'ACCURACY' | 'COMPLETENESS';
  prompt: string;
  config: QuestionConfig;
  timeLimitSeconds: number;
  pointsValue: number;
  editDistance?: number;
  // numeric_estimate only: server-built labels, never computed in the browser.
  binEdges?: string[] | null;
  minText?: string | null;
  maxText?: string | null;
  startedAt?: string;  // ISO timestamp — only present in sync_state reconnect payloads
}

export interface AnswerStatusPayload {
  userId: string;
  displayName: string;
  answered: boolean;
  answeredCount: number;
  totalPlayers: number;
}

export interface AnswerPhaseEndedPayload {
  questionId: number;
  answeredCount: number;
  totalPlayers: number;
  allAnswered?: boolean; // true only when every player answered (not just timer expiry)
}

export interface LeaderboardEntry {
  userId: string;
  displayName: string;
  score: number;
  rank: number;
}

// numeric_estimate reveal (ACCURACY). Every field can be null for a malformed stored
// question; the bins and the *Text strings are computed by the server.
export interface NumericEstimateReveal {
  type: 'numeric_estimate';
  target: number | null;
  fullTolerance: number | null;
  partialTolerance: number | null;
  partialFraction: number | null;
  targetText: string | null;
  fullToleranceText: string | null;
  partialToleranceText: string | null;
  targetBin: number | null;
  fullBins: [number, number] | null;
  partialBins: [number, number] | null;
}

export type AnswerReveal =
  | NumericEstimateReveal
  | { type: 'multiple_choice'; correctIndices: number[] }
  | { type: 'true_false'; correctValue: boolean }
  | { type: 'fill_in_the_blank'; acceptedAnswers: string[]; editDistance: number }
  | { type: 'completeness'; correct?: Placements } // correct: image_labeling only
  | { type: 'multi_select'; answerPoints: number[] }
  | { type: 'image_labeling'; correct: Placements }
  | Record<string, never>;

export interface HostResultsPayload {
  questionId: number;
  answerReveal: AnswerReveal;
  answerDistribution: Record<string, number>;
  totalAnswered: number;
  totalPlayers: number;
}

export interface HostQuestionSummaryItem {
  questionId: number;
  questionNumber: number;
  prompt: string;
  type: QuestionType;
  gradingType: 'ACCURACY' | 'COMPLETENESS';
  config: QuestionConfig;
  pointsValue: number;
  binEdges?: string[] | null;  // numeric_estimate only
  minText?: string | null;
  maxText?: string | null;
  answerReveal: AnswerReveal;
  answerDistribution: Record<string, number>;
  totalAnswered: number;
  totalPlayers: number;
  correctCount: number;
  avgAnswerTimeMs: number | null;
}

export interface HostGameOverPayload {
  scores: number[];
  playerCount: number;
  maxPossibleScore: number;
  questionSummary: HostQuestionSummaryItem[];
}

export type HostPhase = 'lobby' | 'question' | 'results' | 'gameover';
