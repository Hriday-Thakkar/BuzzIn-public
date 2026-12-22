/** A course library image: ImageResponse in backend/app/schemas/game.py (T8). */
export interface CourseImage {
  id: string;
  course_id: number;
  filename: string;
  content_type: string;
  size_bytes: number;
  width: number;
  height: number;
  sha256: string;
  created_at: string;
  updated_at: string;
  url: string; // always /api/images/{id}
  reference_count: number; // distinct questions in the course using this image
}

/** "123 KB" / "1.4 MB" */
export function formatBytes(n: number): string {
  if (n < 1024 * 1024) return `${Math.max(1, Math.round(n / 1024))} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}
