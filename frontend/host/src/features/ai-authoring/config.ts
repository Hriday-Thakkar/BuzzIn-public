// App-specific settings for this feature: course list, import endpoint and routes.
import { api } from '../../lib/api';
import type { CourseOption } from './types';

export const APP_NAME = 'host';

/** Courses the signed-in user may create games in. */
export function loadCourses(): Promise<CourseOption[]> {
  return api.get<CourseOption[]>('/game/my-courses');
}

/** The EXISTING import endpoint (multipart `file`, course from the query string). */
export const importPath = (courseId: number) => `/game/games/import?course_id=${courseId}`;
export const editorPath = (courseId: number, gameId: number) =>
  `/courses/${courseId}/games/${gameId}/questions`;
export const gamesPath = (courseId: number | null) =>
  courseId ? `/courses/${courseId}/games` : '/courses';
