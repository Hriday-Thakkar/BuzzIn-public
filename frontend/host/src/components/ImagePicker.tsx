import { useEffect, useRef, useState } from 'react';
import { Upload, X } from 'lucide-react';
import { api } from '../lib/api';
import { Button } from './ui/button';
import { ImageThumb } from './ImageThumb';
import type { CourseImage } from '../types/images';

/**
 * Pick an image from a course's library, or upload a new one into it (T8,
 * docs/plans/image-support.md §12). Returns an image ID through `onPick`, or null
 * for "No image". Used by the question editor; T7's canvas editor reuses it.
 */
export function ImagePicker({
  courseId,
  selectedId,
  title = 'Choose an image',
  onPick,
  onClose,
}: {
  courseId: string;
  selectedId?: string | null;
  title?: string;
  onPick: (imageId: string | null) => void;
  onClose: () => void;
}) {
  const [images, setImages] = useState<CourseImage[] | null>(null);
  const [error, setError] = useState('');
  const [uploading, setUploading] = useState(false);
  const uploadRef = useRef<HTMLInputElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  // The latest onClose, so the keyboard effect below runs once per opening. Callers
  // pass a new arrow on every render; as a dependency it would re-run the effect and
  // snap focus back to the close button whenever the editor re-rendered.
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useEffect(() => {
    api
      .get<CourseImage[]>(`/game/courses/${courseId}/images`)
      .then(setImages)
      .catch((err) => setError(err instanceof Error ? err.message : 'Failed to load images'));
  }, [courseId]);

  // A modal dialog for the keyboard: focus starts on the close button, Tab and
  // Shift+Tab stay inside the dialog, Escape closes it, and closing returns focus to
  // whatever opened it (if that is still on the page).
  useEffect(() => {
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    closeRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        onCloseRef.current();
        return;
      }
      const dialog = dialogRef.current;
      if (e.key !== 'Tab' || !dialog) return;
      const focusable = Array.from(
        dialog.querySelectorAll<HTMLElement>('button:not([disabled]), input:not([disabled]), [href]'),
      ).filter((el) => el.offsetParent !== null); // skips the hidden file input
      if (focusable.length === 0) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      const active = document.activeElement;
      if (!dialog.contains(active)) {
        e.preventDefault();
        first.focus();
      } else if (e.shiftKey && active === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && active === last) {
        e.preventDefault();
        first.focus();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('keydown', onKey);
      if (opener?.isConnected) opener.focus();
    };
  }, []);

  async function upload(file: File | undefined) {
    if (!file) return;
    setUploading(true);
    setError('');
    const form = new FormData();
    form.append('file', file);
    try {
      const img = await api.postForm<CourseImage>(`/game/courses/${courseId}/images`, form);
      onPick(img.id); // an upload from the picker is meant to be used right away
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Upload failed');
    } finally {
      setUploading(false);
      if (uploadRef.current) uploadRef.current.value = '';
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-overlay/60 p-4"
      onClick={onClose}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className="w-full max-w-3xl max-h-[85vh] flex flex-col rounded-xl border border-line bg-canvas shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between px-5 py-3 border-b border-line">
          <h3 className="font-semibold text-fg">{title}</h3>
          <button
            ref={closeRef}
            type="button"
            aria-label="Close"
            onClick={onClose}
            className="text-fg-muted hover:text-fg rounded focus:outline-none focus:ring-2 focus:ring-focus"
          >
            <X size={18} />
          </button>
        </div>

        <div className="flex items-center gap-2 px-5 py-3 border-b border-line">
          <input
            ref={uploadRef}
            type="file"
            accept="image/png,image/jpeg,image/webp,image/gif"
            className="hidden"
            onChange={(e) => void upload(e.target.files?.[0])}
          />
          <Button type="button" size="sm" onClick={() => uploadRef.current?.click()} disabled={uploading}>
            <Upload size={14} className="mr-1" /> {uploading ? 'Uploading…' : 'Upload new'}
          </Button>
          {selectedId && (
            <Button type="button" size="sm" variant="outline" onClick={() => onPick(null)}>
              No image
            </Button>
          )}
          {error && <p className="text-danger-text text-sm ml-2">{error}</p>}
        </div>

        <div className="overflow-y-auto p-5">
          {images === null && !error && <p className="text-fg-muted text-sm">Loading…</p>}
          {images?.length === 0 && (
            <p className="text-fg-muted text-sm">This course has no images yet. Upload one above.</p>
          )}
          {images && images.length > 0 && (
            <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-3">
              {images.map((img) => (
                <button
                  key={img.id}
                  type="button"
                  onClick={() => onPick(img.id)}
                  aria-pressed={img.id === selectedId}
                  className={`rounded-lg overflow-hidden border-2 text-left focus:outline-none focus:ring-2 focus:ring-focus ${
                    img.id === selectedId ? 'border-accent-border' : 'border-line hover:border-line-strong'
                  }`}
                >
                  <ImageThumb id={img.id} alt={img.filename} version={img.sha256} className="w-full h-28" />
                  <p className="px-2 py-1 text-xs text-fg-secondary truncate" title={img.filename}>
                    {img.filename}
                  </p>
                </button>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
