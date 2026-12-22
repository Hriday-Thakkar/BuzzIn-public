export type QType =
  | 'multiple_choice'
  | 'true_false'
  | 'fill_in_the_blank'
  | 'multi_select'
  | 'numeric_estimate';
export type Grading = 'ACCURACY' | 'COMPLETENESS';
export type Confidence = 'high' | 'medium' | 'low';

/** One question in the game import format (version 1). Nothing else is ever saved. */
export interface Question {
  type: QType;
  grading_type: Grading;
  prompt: string;
  config: Record<string, unknown>;
  answer_data: Record<string, unknown>;
  time_limit_seconds: number;
  points_value: number;
}

export interface Meta {
  source_excerpt: string;
  confidence: Confidence;
  warnings: string[];
}

/** A draft question plus its review-only metadata; `key` is a stable React key. */
export interface DraftQuestion {
  key: string;
  question: Question;
  meta: Meta;
  edited?: boolean;
}

export interface Options {
  count: number;
  setting: 'classroom' | 'party';
  question_types: QType[];
  difficulty: 'easy' | 'medium' | 'hard';
  grading_mode: Grading;
  title_hint: string | null;
  /** "At least N of this type"; omitted types have no minimum. */
  min_per_type: Partial<Record<QType, number>>;
}

export interface Usage {
  input_tokens: number;
  output_tokens: number;
  estimated_cost_usd: number;
}

export interface GameMeta {
  title: string;
  description: string;
  max_players: number;
}

export interface Draft {
  source_id: string;
  provider: 'mock' | 'vertex';
  model: string;
  requested: number;
  produced: number;
  notes: string[];
  usage: Usage;
  game: GameMeta;
  questions: DraftQuestion[];
}

export interface AuthoringConfig {
  enabled: boolean;
  provider: 'mock' | 'vertex';
  model: string;
  limits: {
    max_input_chars: number;
    min_input_chars: number;
    max_upload_bytes: number;
    max_pdf_pages: number;
    max_questions: number;
    requests_per_hour: number;
  };
}

export interface CourseOption {
  id: number;
  name: string;
  semester: string;
}

export interface ApiDraftQuestion {
  question: Question;
  meta: Meta;
}

export interface ApiDraft extends Omit<Draft, 'questions'> {
  questions: ApiDraftQuestion[];
}

export interface ApiRegenerated {
  provider: 'mock' | 'vertex';
  model: string;
  notes: string[];
  usage: Usage;
  question: Question;
  meta: Meta;
}

export const TYPE_LABELS: Record<QType, string> = {
  multiple_choice: 'Multiple choice',
  true_false: 'True / false',
  fill_in_the_blank: 'Fill in the blank',
  multi_select: 'Multi-select',
  numeric_estimate: 'Number estimate',
};
export const ALL_TYPES = Object.keys(TYPE_LABELS) as QType[];
