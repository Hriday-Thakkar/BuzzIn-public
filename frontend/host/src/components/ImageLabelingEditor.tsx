import { useRef, useState } from 'react';
import { ImagePlus, Plus, Trash2, X } from 'lucide-react';
import { imageUrl } from '../lib/api';
import {
  LABEL_MAX_LEN,
  MAX_LABELS,
  MAX_SPOTS,
  labelingProblem,
  newId,
  shuffledLabels,
  takenIds,
  tooCloseSpots,
  type ImageStatus,
  type LabelingState,
} from '../lib/labeling';
import { Button } from './ui/button';
import { Input } from './ui/input';
import { ImagePicker } from './ImagePicker';
import { ImageSpots } from './ImageSpots';

const NUDGE = 0.01; // arrow keys move a focused spot by 1% of the image (Shift: 5%)

/**
 * The image_labeling part of the question editor (T7 MR 3; docs/plans/image-labeling.md
 * "Editor"). The author picks a course image, clicks it to add numbered spots (drag a
 * marker to move it), types each spot's correct label, and may add extra labels that
 * belong nowhere (distractors). Keyboard path: "Add spot" places one in the middle, a
 * focused marker moves with the arrow keys and Delete removes it. Spots too close for
 * a finger turn red, and the current problem (the same check that stops a save) is
 * shown as the author edits.
 *
 * `imageStatus` is the chosen image's natural size once loaded (the spacing check
 * needs it; the stored image is what players see, so the aspect ratios agree), or
 * 'loading' / 'failed'. The editor reports it through `onImageStatus`.
 */
export function ImageLabelingEditor({
  courseId,
  value,
  onChange,
  imageStatus,
  onImageStatus,
}: {
  courseId: string;
  value: LabelingState;
  onChange: (next: LabelingState) => void;
  imageStatus: ImageStatus;
  onImageStatus: (status: ImageStatus) => void;
}) {
  const [picking, setPicking] = useState(false);
  const [preview, setPreview] = useState<string[] | null>(null);
  const boardRef = useRef<HTMLDivElement>(null);
  const pressRef = useRef<{ x: number; y: number } | null>(null);
  const dragRef = useRef<number | null>(null);

  const failed = imageStatus === 'failed';
  const size = typeof imageStatus === 'object' ? imageStatus : null;
  const ready = Boolean(value.imageId) && size !== null;
  const total = value.spots.length + value.distractors.length;
  const close = size ? tooCloseSpots(value.spots, size.w, size.h) : new Set<number>();
  const canAdd = ready && value.spots.length < MAX_SPOTS && total < MAX_LABELS;
  const problem = value.imageId ? labelingProblem(value, imageStatus) : null;

  function update(patch: Partial<LabelingState>) {
    setPreview(null); // a changed question makes an old preview misleading
    onChange({ ...value, ...patch });
  }

  /** A point on the board as image-relative coordinates, clamped to [0, 1]. */
  function toImage(clientX: number, clientY: number): { x: number; y: number } | null {
    const rect = boardRef.current?.getBoundingClientRect();
    if (!rect || rect.width === 0 || rect.height === 0) return null;
    return { x: clamp((clientX - rect.left) / rect.width), y: clamp((clientY - rect.top) / rect.height) };
  }

  function addSpotAt(at: { x: number; y: number }) {
    if (!canAdd) return;
    const taken = takenIds(value);
    const id = newId(taken);
    const labelId = newId([...taken, id]);
    update({ spots: [...value.spots, { id, ...at, labelId, text: '' }] });
  }

  function clickImage(e: React.MouseEvent) {
    const press = pressRef.current;
    pressRef.current = null;
    // A press that moved is a drag that missed a marker, not a click.
    if (!press || Math.hypot(e.clientX - press.x, e.clientY - press.y) > 5) return;
    const at = toImage(e.clientX, e.clientY);
    if (at) addSpotAt(at);
  }

  function setSpotAt(index: number, at: { x: number; y: number }) {
    update({ spots: value.spots.map((s, i) => (i === index ? { ...s, ...at } : s)) });
  }

  function removeSpot(index: number) {
    update({ spots: value.spots.filter((_, j) => j !== index) });
  }

  function markerKey(e: React.KeyboardEvent, index: number) {
    const step = e.shiftKey ? NUDGE * 5 : NUDGE;
    const spot = value.spots[index];
    const moves: Record<string, [number, number]> = {
      ArrowLeft: [-step, 0],
      ArrowRight: [step, 0],
      ArrowUp: [0, -step],
      ArrowDown: [0, step],
    };
    if (moves[e.key]) {
      e.preventDefault();
      const [dx, dy] = moves[e.key];
      setSpotAt(index, { x: clamp(spot.x + dx), y: clamp(spot.y + dy) });
    } else if (e.key === 'Delete' || e.key === 'Backspace') {
      e.preventDefault();
      removeSpot(index);
    }
  }

  function pickImage(imageId: string | null) {
    setPicking(false);
    if (imageId === value.imageId) return; // same image: nothing reloads, keep its size
    onImageStatus('loading');
    // A new image keeps the spots (their positions are relative), so the author can
    // move them rather than start again; clearing the image clears the alt with it.
    update({ imageId, alt: imageId ? value.alt : '' });
  }

  const addSpotHint = !ready
    ? null
    : value.spots.length >= MAX_SPOTS
      ? `Up to ${MAX_SPOTS} spots.`
      : total >= MAX_LABELS
        ? `Up to ${MAX_LABELS} labels in all; remove an extra label to add a spot.`
        : 'Click the image to add a spot, then drag its number to move it (or focus a number and use the arrow keys; Delete removes it).';

  return (
    <div className="space-y-4">
      {/* Image and its description */}
      <div>
        <label className="block text-xs text-fg-muted mb-1">Image to label</label>
        {!value.imageId ? (
          <Button type="button" variant="outline" size="sm" onClick={() => setPicking(true)}>
            <ImagePlus size={14} className="mr-1" /> Choose image
          </Button>
        ) : (
          <div className="space-y-2">
            <div className="flex gap-2">
              <Input
                placeholder="Image description (alt text), required"
                aria-label="Image description (alt text)"
                value={value.alt}
                maxLength={255}
                onChange={(e) => update({ alt: e.target.value })}
                className="text-sm flex-1"
              />
              <Button type="button" variant="outline" size="sm" onClick={() => setPicking(true)}>
                Change image
              </Button>
            </div>
            {failed ? (
              <div className="w-full max-w-xl aspect-video rounded-lg bg-surface border border-line flex items-center justify-center">
                <p className="text-fg-muted text-sm">Image failed to load. Choose another image.</p>
              </div>
            ) : (
              <div
                ref={boardRef}
                className="relative inline-block max-w-full select-none"
                style={{ touchAction: 'none' }}
              >
                <img
                  src={imageUrl(value.imageId)}
                  alt={value.alt}
                  draggable={false}
                  onLoad={(e) => onImageStatus({ w: e.currentTarget.naturalWidth, h: e.currentTarget.naturalHeight })}
                  onError={() => {
                    console.warn('image failed', value.imageId);
                    onImageStatus('failed');
                  }}
                  onPointerDown={(e) => (pressRef.current = { x: e.clientX, y: e.clientY })}
                  onClick={clickImage}
                  className={`block max-w-full max-h-[50vh] w-auto rounded-lg border border-line-strong ${
                    canAdd ? 'cursor-crosshair' : ''
                  }`}
                />
                {value.spots.map((spot, i) => (
                  <button
                    key={spot.id}
                    type="button"
                    aria-label={`Spot ${i + 1}${close.has(i) ? ' (too close to another spot)' : ''}. Arrow keys move it, Delete removes it.`}
                    title={close.has(i) ? 'Too close to another spot' : `Spot ${i + 1}`}
                    onPointerDown={(e) => {
                      e.stopPropagation();
                      e.currentTarget.setPointerCapture(e.pointerId);
                      dragRef.current = i;
                    }}
                    onPointerMove={(e) => {
                      if (dragRef.current !== i) return;
                      const at = toImage(e.clientX, e.clientY);
                      if (at) setSpotAt(i, at);
                    }}
                    onPointerUp={() => (dragRef.current = null)}
                    onPointerCancel={() => (dragRef.current = null)}
                    onClick={(e) => e.stopPropagation()}
                    onKeyDown={(e) => markerKey(e, i)}
                    className={`absolute -translate-x-1/2 -translate-y-1/2 w-8 h-8 rounded-full border-2 border-paper text-on-accent text-sm font-black flex items-center justify-center shadow-lg cursor-grab active:cursor-grabbing focus:outline-none focus:ring-4 focus:ring-focus ${
                      close.has(i) ? 'bg-danger' : 'bg-accent'
                    }`}
                    style={{ left: `${spot.x * 100}%`, top: `${spot.y * 100}%`, touchAction: 'none' }}
                  >
                    {i + 1}
                  </button>
                ))}
              </div>
            )}
            {/* Below the image, never above: text appearing above it would move the
                picture under the author's cursor. */}
            {value.spots.length > 0 && (
              <p className="text-fg-muted text-xs">
                Changing the image keeps the spots where they are on the picture; move them if the new image differs.
              </p>
            )}
            {addSpotHint && <p className="text-fg-muted text-xs">{addSpotHint}</p>}
            {canAdd && (
              <div>
                <Button type="button" variant="outline" size="sm" onClick={() => addSpotAt({ x: 0.5, y: 0.5 })}>
                  <Plus size={12} className="mr-1" /> Add spot in the middle
                </Button>
              </div>
            )}
          </div>
        )}
      </div>

      {/* Each spot's correct label */}
      {value.spots.length > 0 && (
        <div>
          <label className="block text-xs text-fg-muted mb-2">Correct label for each spot</label>
          <div className="space-y-2">
            {value.spots.map((spot, i) => (
              <div key={spot.id} className="flex gap-2 items-center">
                <span
                  className={`w-7 h-7 shrink-0 rounded-full text-on-accent text-xs font-black flex items-center justify-center ${
                    close.has(i) ? 'bg-danger' : 'bg-accent'
                  }`}
                >
                  {i + 1}
                </span>
                <Input
                  placeholder={`Label for spot ${i + 1}`}
                  aria-label={`Label for spot ${i + 1}`}
                  value={spot.text}
                  maxLength={LABEL_MAX_LEN}
                  onChange={(e) =>
                    update({ spots: value.spots.map((s, j) => (j === i ? { ...s, text: e.target.value } : s)) })
                  }
                  className="flex-1 text-sm"
                />
                <Button type="button" variant="ghost" size="sm" aria-label={`Remove spot ${i + 1}`} onClick={() => removeSpot(i)}>
                  <X size={12} />
                </Button>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Distractors */}
      {value.imageId && (
        <div>
          <label className="block text-xs text-fg-muted mb-2">
            Extra labels (belong on no spot) · {total} of {MAX_LABELS} labels
          </label>
          <div className="space-y-2">
            {value.distractors.map((d, i) => (
              <div key={d.id} className="flex gap-2 items-center">
                <Input
                  placeholder={`Extra label ${i + 1}`}
                  aria-label={`Extra label ${i + 1}`}
                  value={d.text}
                  maxLength={LABEL_MAX_LEN}
                  onChange={(e) =>
                    update({
                      distractors: value.distractors.map((x, j) => (j === i ? { ...x, text: e.target.value } : x)),
                    })
                  }
                  className="flex-1 text-sm"
                />
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  aria-label={`Remove extra label ${i + 1}`}
                  onClick={() => update({ distractors: value.distractors.filter((_, j) => j !== i) })}
                >
                  <Trash2 size={12} />
                </Button>
              </div>
            ))}
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={total >= MAX_LABELS}
              onClick={() => update({ distractors: [...value.distractors, { id: newId(takenIds(value)), text: '' }] })}
            >
              <Plus size={12} className="mr-1" /> Add extra label
            </Button>
          </div>
        </div>
      )}

      {/* The current problem, live: the same check that stops a save */}
      {problem && (
        <p className="text-warning-text text-sm" role="status">
          {problem}
        </p>
      )}

      {/* Preview: what a player receives (the image with numbered spots, the labels shuffled) */}
      {ready && value.spots.length > 0 && (
        <div className="space-y-2">
          <Button type="button" variant="outline" size="sm" onClick={() => setPreview(preview ? null : shuffledLabels(value))}>
            {preview ? 'Hide preview' : 'Preview as player'}
          </Button>
          {preview && (
            <div className="rounded-lg border border-line p-3 space-y-3">
              <ImageSpots
                imageId={value.imageId ?? undefined}
                alt={value.alt}
                spots={value.spots.map(({ id, x, y }) => ({ id, x, y }))}
                maxHeightClass="max-h-64"
                compact
              />
              <div className="flex flex-wrap gap-2">
                {preview.map((text, i) => (
                  <span key={`${text}-${i}`} className="rounded-full px-3 py-1 text-xs font-semibold bg-raised text-fg">
                    {text}
                  </span>
                ))}
              </div>
              <p className="text-fg-muted text-xs">
                Players drag these labels onto the numbered spots. The order is shuffled again on every save.
              </p>
            </div>
          )}
        </div>
      )}

      {picking && (
        <ImagePicker
          courseId={courseId}
          title="Image to label"
          selectedId={value.imageId}
          onPick={pickImage}
          onClose={() => setPicking(false)}
        />
      )}
    </div>
  );
}

function clamp(v: number): number {
  return Math.min(1, Math.max(0, v));
}
