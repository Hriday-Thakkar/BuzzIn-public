import { useEffect, useRef, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { ArrowLeft, Trash2, Upload, RefreshCw } from 'lucide-react';
import { api } from '../lib/api';
import { Button } from '../components/ui/button';
import { Card } from '../components/ui/card';
import { ImageThumb } from '../components/ImageThumb';
import { formatBytes, type CourseImage } from '../types/images';

/**
 * A course's image library (T8, docs/plans/image-support.md §8 and §12):
 * upload (several files, one request each), replace (same ID, so every question
 * using it changes), delete (refused with 409 while a question uses it).
 */

interface Course { id: number; name: string; semester: string }

export default function ImagesPage() {
  const { courseId } = useParams<{ courseId: string }>();
  const navigate = useNavigate();
  const [course, setCourse] = useState<Course | null>(null);
  const [images, setImages] = useState<CourseImage[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [uploading, setUploading] = useState(0);
  const [uploadErrors, setUploadErrors] = useState<string[]>([]);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [tileError, setTileError] = useState<{ id: string; message: string } | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);
  const uploadRef = useRef<HTMLInputElement>(null);

  async function load() {
    try {
      const [courses, imgs] = await Promise.all([
        api.get<Course[]>('/game/my-courses'),
        api.get<CourseImage[]>(`/game/courses/${courseId}/images`),
      ]);
      setCourse(courses.find((c) => String(c.id) === courseId) ?? null);
      setImages(imgs);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load images');
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => { void load(); }, [courseId]);

  async function uploadFiles(files: FileList | null) {
    if (!files || files.length === 0) return;
    const list = Array.from(files);
    setUploadErrors([]);
    setUploading(list.length);
    const errors: string[] = [];
    // One request per file: one bad file doesn't sink the others.
    for (const file of list) {
      const form = new FormData();
      form.append('file', file);
      try {
        const img = await api.postForm<CourseImage>(`/game/courses/${courseId}/images`, form);
        setImages((prev) => [img, ...prev]);
      } catch (err) {
        errors.push(`${file.name}: ${err instanceof Error ? err.message : 'upload failed'}`);
      }
      setUploading((n) => n - 1);
    }
    setUploadErrors(errors);
    if (uploadRef.current) uploadRef.current.value = '';
  }

  async function replace(id: string, file: File | undefined) {
    if (!file) return;
    setBusyId(id);
    setTileError(null);
    const form = new FormData();
    form.append('file', file);
    try {
      const img = await api.putForm<CourseImage>(`/game/courses/${courseId}/images/${id}`, form);
      setImages((prev) => prev.map((p) => (p.id === id ? img : p)));
    } catch (err) {
      setTileError({ id, message: err instanceof Error ? err.message : 'Replace failed' });
    } finally {
      setBusyId(null);
    }
  }

  async function remove(id: string) {
    setBusyId(id);
    setTileError(null);
    setConfirmDelete(null);
    try {
      await api.delete(`/game/courses/${courseId}/images/${id}`);
      setImages((prev) => prev.filter((p) => p.id !== id));
    } catch (err) {
      setTileError({ id, message: err instanceof Error ? err.message : 'Delete failed' });
    } finally {
      setBusyId(null);
    }
  }

  if (loading) return <div className="p-8 text-fg-muted">Loading…</div>;

  return (
    <div className="p-8 max-w-5xl space-y-6">
      <div className="flex items-start justify-between gap-4">
        <div>
          <button
            onClick={() => navigate('/courses')}
            className="flex items-center gap-2 text-fg-muted hover:text-fg text-sm mb-2"
          >
            <ArrowLeft size={14} /> Back to Courses
          </button>
          <h2 className="text-2xl font-bold text-fg">Images</h2>
          <p className="text-fg-muted text-sm mt-0.5">
            {course ? `${course.name} · ${course.semester} · ` : ''}
            {images.length} image{images.length !== 1 ? 's' : ''}
          </p>
        </div>
        <div>
          <input
            ref={uploadRef}
            type="file"
            accept="image/png,image/jpeg,image/webp,image/gif"
            multiple
            className="hidden"
            onChange={(e) => void uploadFiles(e.target.files)}
          />
          <Button size="sm" onClick={() => uploadRef.current?.click()} disabled={uploading > 0}>
            <Upload size={14} className="mr-1" />
            {uploading > 0 ? `Uploading (${uploading} left)…` : 'Upload images'}
          </Button>
        </div>
      </div>

      {error && <p className="text-danger-text text-sm">{error}</p>}
      {uploadErrors.length > 0 && (
        <div className="text-danger-text text-sm space-y-1">
          {uploadErrors.map((e) => <p key={e}>{e}</p>)}
        </div>
      )}

      {images.length === 0 ? (
        <p className="text-fg-muted">
          No images yet. Upload PNG, JPEG, WebP or GIF files to use them in this course's questions.
        </p>
      ) : (
        <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-4 gap-4">
          {images.map((img) => (
            <Card key={img.id} className="overflow-hidden flex flex-col">
              <ImageThumb id={img.id} alt={img.filename} version={img.sha256} className="w-full h-36" />
              <div className="p-3 space-y-1 flex-1 flex flex-col">
                <p className="text-fg text-sm font-medium truncate" title={img.filename}>
                  {img.filename}
                </p>
                <p className="text-fg-muted text-xs">
                  {img.width} × {img.height} · {formatBytes(img.size_bytes)}
                </p>
                <p className="text-fg-muted text-xs">
                  {img.reference_count === 0
                    ? 'Not used yet'
                    : `Used by ${img.reference_count} question${img.reference_count !== 1 ? 's' : ''}`}
                </p>
                {tileError?.id === img.id && <p className="text-danger-text text-xs">{tileError.message}</p>}
                <div className="flex gap-1 pt-2 mt-auto">
                  <label
                    className={`inline-flex items-center rounded-lg border border-line-strong px-2 py-1 text-xs text-fg hover:bg-raised cursor-pointer ${
                      busyId === img.id ? 'opacity-50 pointer-events-none' : ''
                    }`}
                  >
                    <RefreshCw size={12} className="mr-1" /> Replace
                    <input
                      type="file"
                      accept="image/png,image/jpeg,image/webp,image/gif"
                      className="hidden"
                      onChange={(e) => {
                        void replace(img.id, e.target.files?.[0]);
                        e.target.value = '';
                      }}
                    />
                  </label>
                  {confirmDelete === img.id ? (
                    <>
                      <Button size="sm" variant="destructive" onClick={() => void remove(img.id)}>
                        Delete
                      </Button>
                      <Button size="sm" variant="ghost" onClick={() => setConfirmDelete(null)}>
                        Cancel
                      </Button>
                    </>
                  ) : (
                    <Button
                      size="sm"
                      variant="ghost"
                      aria-label={`Delete ${img.filename}`}
                      disabled={busyId === img.id}
                      onClick={() => setConfirmDelete(img.id)}
                    >
                      <Trash2 size={12} />
                    </Button>
                  )}
                </div>
              </div>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}
