import { useState } from 'react';
import { imageUrl } from '../lib/api';
import type { LabelingSpot } from '../types/game';
import type { SpotStat } from '../lib/imageLabeling';

/**
 * An image_labeling picture with its numbered spots, for the projector
 * (docs/plans/image-labeling.md "Host UI"). An <img> with absolutely positioned
 * markers in percent coordinates rather than a canvas: the host never
 * interacts, and HTML markers stay sharp at projector size.
 *
 * With `stats` (results, game over) each spot shows its intended label and
 * "% right"; tapping or hovering a spot shows the top 3 labels players placed.
 */
interface Props {
  imageId: string | undefined;
  alt: string | undefined;
  spots: LabelingSpot[];
  stats?: SpotStat[];
  /** Tailwind max-height class for the image, e.g. 'max-h-[45vh]'. */
  maxHeightClass?: string;
  compact?: boolean;
}

export function ImageSpots({ imageId, alt, spots, stats, maxHeightClass = 'max-h-[45vh]', compact = false }: Props) {
  const [failed, setFailed] = useState(false);
  const [open, setOpen] = useState<number | null>(null);
  const marker = compact ? 'w-6 h-6 text-xs' : 'w-9 h-9 text-base';

  if (!imageId || failed) {
    return (
      <div className="w-full max-w-xl aspect-video rounded-xl bg-surface border border-line flex items-center justify-center">
        <p className="text-fg-muted">Image unavailable</p>
      </div>
    );
  }

  return (
    <div className="relative inline-block max-w-full">
      <img
        src={imageUrl(imageId)}
        alt={alt ?? ''}
        onError={() => {
          console.warn('image_labeling: image failed to load', imageId);
          setFailed(true);
        }}
        className={`block w-auto max-w-full ${maxHeightClass} rounded-xl border border-line`}
      />
      {spots.map((spot, i) => {
        const stat = stats?.[i];
        return (
          <div
            key={spot.id}
            className="absolute -translate-x-1/2 -translate-y-1/2"
            style={{ left: `${spot.x * 100}%`, top: `${spot.y * 100}%` }}
          >
            <button
              type="button"
              aria-label={`Spot ${i + 1}${stat?.correctLabel ? `: ${stat.correctLabel}` : ''}`}
              onClick={() => setOpen(open === i ? null : i)}
              onMouseEnter={() => stats && setOpen(i)}
              onMouseLeave={() => stats && setOpen(null)}
              className={`${marker} rounded-full bg-accent border-2 border-paper text-on-accent font-black flex items-center justify-center shadow-lg`}
            >
              {i + 1}
            </button>
            {stat && stat.correctLabel && (
              <div className={`absolute left-1/2 -translate-x-1/2 mt-1 whitespace-nowrap rounded-md bg-canvas/90 px-2 py-0.5 font-semibold text-success-text ${compact ? 'text-[10px]' : 'text-sm'}`}>
                {stat.correctLabel}
                {stat.pctRight !== null && <span className="ml-1 text-fg">{stat.pctRight}%</span>}
              </div>
            )}
            {stats && open === i && stat && stat.top.length > 0 && (
              <div className="absolute z-10 left-1/2 -translate-x-1/2 top-full mt-7 min-w-[10rem] rounded-lg bg-canvas border border-line-strong p-2 text-left text-sm shadow-xl">
                {stat.top.map((t) => (
                  <div key={t.text} className="flex justify-between gap-3">
                    <span className={t.correct ? 'text-success-text' : 'text-fg'}>{t.text}</span>
                    <span className="text-fg-muted tabular-nums">{t.count}</span>
                  </div>
                ))}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
