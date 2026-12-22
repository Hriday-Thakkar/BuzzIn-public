import { useEffect, useState } from 'react';
import { imageUrl } from '../lib/api';

/**
 * A question's image (T8: a prompt or option image) on the game screens. A
 * failed load shows a neutral "Image unavailable" box of the same size and warns,
 * so a dangling ID never breaks a screen (docs/plans/image-support.md §12).
 * Pass alt="" when visible text beside the image already says what it is.
 */
export function QuestionImage({ id, alt, className }: { id: string; alt: string; className: string }) {
  const [failed, setFailed] = useState(false);
  useEffect(() => setFailed(false), [id]);

  if (failed) {
    return (
      <div
        className={`${className} flex items-center justify-center bg-surface text-fg-muted text-xs`}
        {...(alt ? { role: 'img', 'aria-label': alt } : {})}
      >
        Image unavailable
      </div>
    );
  }
  return (
    <img
      src={imageUrl(id)}
      alt={alt}
      className={className}
      onError={() => {
        console.warn('image failed', id);
        setFailed(true);
      }}
    />
  );
}

/**
 * Small thumbnails of the given options' images, for the results and recap lines
 * (T8). alt="" because the "A — text" label beside them is the text alternative.
 * Renders nothing when none of those options has an image.
 */
export function OptionThumbs({
  imageIds,
  indices,
}: {
  imageIds: (string | null)[] | undefined;
  indices: number[];
}) {
  const ids = indices.map((i) => imageIds?.[i]).filter((id): id is string => Boolean(id));
  if (ids.length === 0) return null;
  return (
    <span className="inline-flex gap-1 align-middle shrink-0">
      {ids.map((id, n) => (
        <QuestionImage key={`${id}-${n}`} id={id} alt="" className="w-7 h-7 object-cover rounded" />
      ))}
    </span>
  );
}
