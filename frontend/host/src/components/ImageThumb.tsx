import { useEffect, useState } from 'react';
import { ImageOff } from 'lucide-react';
import { imageUrl } from '../lib/api';
import { cn } from '../lib/utils';

/**
 * The host app's one way to show a course image (T8): thumbnails in the image
 * library, picker and question editor, and prompt and option images on the game
 * screens. `className` sets the size and may override the default fit
 * (`object-contain`, e.g. with `object-cover`). `version` (the image's sha256)
 * changes when a replace changes the bytes, so the browser refetches instead of
 * showing its cached copy. A failed load shows a neutral placeholder and warns, so
 * a dangling ID never breaks the page (docs/plans/image-support.md §12). Pass
 * alt="" when visible text beside the image already says what it is.
 */
export function ImageThumb({
  id,
  alt,
  version,
  eager = false,
  className,
}: {
  id: string;
  alt: string;
  version?: string;
  /** Load at once: for images on screen from the start (the projector), not long lists. */
  eager?: boolean;
  className: string;
}) {
  const [failed, setFailed] = useState(false);
  useEffect(() => setFailed(false), [id]); // the game screens reuse it across questions

  if (failed) {
    return (
      <div
        role="img"
        aria-label={alt || 'Image unavailable'}
        className={cn('flex items-center justify-center bg-surface text-fg-muted', className)}
      >
        <ImageOff size={20} aria-hidden="true" />
      </div>
    );
  }
  return (
    <img
      src={version ? `${imageUrl(id)}?v=${version.slice(0, 12)}` : imageUrl(id)}
      alt={alt}
      loading={eager ? 'eager' : 'lazy'}
      onError={() => {
        console.warn('image failed', id);
        setFailed(true);
      }}
      className={cn('object-contain bg-canvas', className)}
    />
  );
}
