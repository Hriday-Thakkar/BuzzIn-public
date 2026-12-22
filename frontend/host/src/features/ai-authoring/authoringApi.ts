import { api } from '../../lib/api';
import type {
  ApiDraft,
  ApiRegenerated,
  AuthoringConfig,
  Options,
  Question,
} from './types';

export const getAuthoringConfig = () => api.get<AuthoringConfig>('/authoring/config');

export interface Source {
  text?: string;
  file?: File;
  sourceId?: string;
}

export function generate(
  courseId: number,
  options: Options,
  source: Source,
  signal?: AbortSignal,
): Promise<ApiDraft> {
  const form = new FormData();
  form.append('course_id', String(courseId));
  form.append('options', JSON.stringify(options));
  if (source.sourceId) form.append('source_id', source.sourceId);
  else if (source.file) form.append('file', source.file);
  else form.append('text', source.text ?? '');
  return api.postForm<ApiDraft>('/authoring/generate', form, signal);
}

export function regenerate(
  body: {
    source_id: string;
    course_id: number;
    options: Options;
    question_index: number;
    current_question: Question;
    feedback?: string;
    existing_prompts: string[];
  },
  signal?: AbortSignal,
): Promise<ApiRegenerated> {
  return api.post<ApiRegenerated>('/authoring/regenerate', body, signal);
}
