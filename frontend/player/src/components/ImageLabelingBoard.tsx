import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { LabelingLabel, LabelingSpot, Placements, QuestionPayload } from '../types/game';

/**
 * The image_labeling board (T7; docs/plans/image-labeling.md "Player UI", and the
 * canvas contract in docs/plans/image-support.md §10).
 *
 * A <canvas> draws the question's image with numbered spots; the labels sit in a
 * tray of real buttons below it. A label is placed by tapping it and then a spot,
 * or by dragging it onto a spot (both go through the same nearest-spot hit-test).
 *
 * Modes:
 *  - "play": editable until locked; every change is sent through `onChange` (the
 *    server keeps it as the player's draft); "I'm done" calls `onDone`.
 *  - "review": read-only; with `correct`, each spot is marked right or wrong
 *    (left out under COMPLETENESS, where nothing is graded).
 */

const SPOT_RADIUS = 13; // CSS px
const HIT_RADIUS = 22; // CSS px: a drop further than this from every spot does nothing
const DRAG_THRESHOLD = 6; // CSS px of movement before a press on a chip counts as a drag
const TAG_CHARS = 12;

type PlayProps = {
  mode: 'play';
  question: QuestionPayload;
  locked: boolean;
  lockedRemainingSeconds: number | null;
  done: boolean;
  onChange: (placements: Placements) => void;
  onDone: (placements: Placements) => void;
};

type ReviewProps = {
  mode: 'review';
  question: QuestionPayload;
  placements: Placements;
  correct?: Placements;
};

type Props = PlayProps | ReviewProps;

function shortText(text: string): string {
  return text.length > TAG_CHARS ? `${text.slice(0, TAG_CHARS - 1)}…` : text;
}

// A colour token for the canvas (T9). The canvas can't use classes, so it reads the CSS variable
// ("R G B") from <html> at draw time; `useThemeVersion` makes it redraw when the theme changes.
function tokenColor(name: string): string {
  return `rgb(${getComputedStyle(document.documentElement).getPropertyValue(`--c-${name}`).trim()})`;
}

// Bumps whenever the theme can have changed: the toggle sets <html data-theme>, and with no
// saved choice the OS preference applies, which changes without touching the attribute.
function useThemeVersion(): number {
  const [version, setVersion] = useState(0);
  useEffect(() => {
    const bump = () => setVersion((v) => v + 1);
    const observer = new MutationObserver(bump);
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
    const media = window.matchMedia('(prefers-color-scheme: dark)');
    media.addEventListener('change', bump);
    return () => {
      observer.disconnect();
      media.removeEventListener('change', bump);
    };
  }, []);
  return version;
}

export function ImageLabelingBoard(props: Props) {
  const { question } = props;
  const spots: LabelingSpot[] = question.config.spots ?? [];
  const labels: LabelingLabel[] = question.config.labels ?? [];
  const imageId = question.config.canvas_image_id;
  const alt = question.config.canvas_image_alt ?? 'Image';

  const containerRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const imageRef = useRef<HTMLImageElement | null>(null);
  const [imageState, setImageState] = useState<'loading' | 'ready' | 'error'>('loading');
  const [size, setSize] = useState<{ w: number; h: number } | null>(null);
  const themeVersion = useThemeVersion();

  // Play mode owns its board (seeded from a restored draft); review mode just
  // draws what it's given, never copying it into state, since callers may pass
  // a fresh object on every render.
  const [placements, setPlacements] = useState<Placements>(() =>
    props.mode === 'play' ? { ...(props.question.draftPlacements ?? {}) } : {},
  );
  const shown = props.mode === 'review' ? props.placements : placements;
  const [selected, setSelected] = useState<string | null>(null);
  const [drag, setDrag] = useState<{ labelId: string; x: number; y: number } | null>(null);
  const pressRef = useRef<{ labelId: string; x: number; y: number; dragging: boolean } | null>(null);

  const placementsRef = useRef(placements);
  placementsRef.current = placements;

  const editable =
    props.mode === 'play' && !props.locked && !props.done && imageState === 'ready';

  // ── The image ────────────────────────────────────────────────────────────
  useEffect(() => {
    if (!imageId) {
      setImageState('error');
      return;
    }
    setImageState('loading');
    const img = new Image();
    img.onload = () => {
      imageRef.current = img;
      setImageState('ready');
    };
    img.onerror = () => {
      console.warn('image_labeling: image failed to load', imageId);
      setImageState('error');
    };
    img.src = `/api/images/${imageId}`;
  }, [imageId]);

  // ── Size: fill the width at the image's aspect ratio, capped at 60% of the
  // viewport height (then the width shrinks to match; no letterboxing). ──────
  useLayoutEffect(() => {
    const el = containerRef.current;
    const img = imageRef.current;
    if (!el || !img || imageState !== 'ready') return;
    const measure = () => {
      const ratio = img.naturalHeight / img.naturalWidth;
      let w = el.clientWidth;
      let h = w * ratio;
      const maxH = window.innerHeight * 0.6;
      if (h > maxH) {
        h = maxH;
        w = h / ratio;
      }
      setSize({ w, h });
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, [imageState]);

  // ── Drawing ──────────────────────────────────────────────────────────────
  useEffect(() => {
    const canvas = canvasRef.current;
    const img = imageRef.current;
    if (!canvas || !img || !size) return;
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(size.w * dpr);
    canvas.height = Math.round(size.h * dpr);
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, size.w, size.h);
    ctx.drawImage(img, 0, 0, size.w, size.h);

    // Markers sit on a photo, not the page, so each fill is paired with its own text token and
    // ringed in `paper` (always white) to stand out from any image in either theme.
    const paper = tokenColor('paper');
    const overlay = tokenColor('overlay');
    const correct = props.mode === 'review' ? props.correct ?? null : null;
    spots.forEach((spot, i) => {
      const cx = spot.x * size.w;
      const cy = spot.y * size.h;
      const placed = shown[spot.id];
      let fill = placed ? tokenColor('accent') : overlay;
      let numberColor = placed ? tokenColor('on-accent') : paper;
      let ring = paper;
      if (correct) {
        const right = Boolean(placed) && placed === correct[spot.id];
        fill = tokenColor(right ? 'success' : 'danger');
        numberColor = tokenColor(right ? 'on-success' : 'on-danger');
      }
      // An empty spot while a label is selected: a white target with an accent ring.
      if (selected && !placed && editable) {
        fill = paper;
        numberColor = tokenColor('accent');
        ring = tokenColor('accent');
      }

      ctx.beginPath();
      ctx.arc(cx, cy, SPOT_RADIUS, 0, Math.PI * 2);
      ctx.fillStyle = fill;
      ctx.fill();
      ctx.lineWidth = 2;
      ctx.strokeStyle = ring;
      ctx.stroke();
      ctx.fillStyle = numberColor;
      ctx.font = 'bold 13px system-ui, sans-serif';
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText(String(i + 1), cx, cy + 0.5);

      if (placed) {
        const text = shortText(labels.find((l) => l.id === placed)?.text ?? '');
        ctx.font = '600 12px system-ui, sans-serif';
        const tw = ctx.measureText(text).width + 10;
        // Put the tag on whichever side of the spot has room.
        const left = cx + SPOT_RADIUS + 4 + tw > size.w ? cx - SPOT_RADIUS - 4 - tw : cx + SPOT_RADIUS + 4;
        // Solid, not translucent: the tag's text has to stay readable over any part of the photo.
        ctx.fillStyle = overlay;
        ctx.beginPath();
        ctx.roundRect(left, cy - 10, tw, 20, 6);
        ctx.fill();
        ctx.fillStyle = paper;
        ctx.textAlign = 'left';
        ctx.fillText(text, left + 5, cy + 0.5);
      }
    });
  }, [size, shown, selected, editable, spots, labels, props, themeVersion]);

  // ── Changes ──────────────────────────────────────────────────────────────
  const commit = useCallback(
    (next: Placements) => {
      setPlacements(next);
      if (props.mode === 'play') props.onChange(next);
    },
    [props],
  );

  const place = useCallback(
    (spotId: string, labelId: string) => {
      const next: Placements = {};
      for (const [sid, lid] of Object.entries(placementsRef.current)) {
        if (lid !== labelId && sid !== spotId) next[sid] = lid; // the spot's old label goes back
      }
      next[spotId] = labelId;
      setSelected(null);
      commit(next);
    },
    [commit],
  );

  const removeFrom = useCallback(
    (spotId: string) => {
      const next = { ...placementsRef.current };
      delete next[spotId];
      commit(next);
    },
    [commit],
  );

  /** The nearest spot centre within HIT_RADIUS of a viewport point, or null. */
  const spotAt = useCallback(
    (clientX: number, clientY: number): string | null => {
      const canvas = canvasRef.current;
      if (!canvas) return null;
      const rect = canvas.getBoundingClientRect();
      let best: string | null = null;
      let bestDistance = HIT_RADIUS;
      for (const spot of spots) {
        const d = Math.hypot(clientX - (rect.left + spot.x * rect.width), clientY - (rect.top + spot.y * rect.height));
        if (d <= bestDistance) {
          best = spot.id;
          bestDistance = d;
        }
      }
      return best;
    },
    [spots],
  );

  // Re-send the board once after a reconnect (a late-join new_question replaces
  // the question object while it's still the same question: "the phone wins")
  // and after an unlock (edits made while offline before a pause).
  const questionRef = useRef(question);
  useEffect(() => {
    const previous = questionRef.current;
    questionRef.current = question;
    if (props.mode === 'play' && previous !== question && previous.questionId === question.questionId) {
      props.onChange(placementsRef.current);
    }
  }, [question, props]);

  const lockedNow = props.mode === 'play' ? props.locked : false;
  const wasLocked = useRef(lockedNow);
  useEffect(() => {
    if (props.mode === 'play' && wasLocked.current && !lockedNow && !props.done) {
      props.onChange(placementsRef.current);
    }
    wasLocked.current = lockedNow;
  }, [lockedNow, props]);

  // ── Input ────────────────────────────────────────────────────────────────
  function onCanvasClick(e: React.MouseEvent<HTMLCanvasElement>) {
    if (!editable) return;
    const spotId = spotAt(e.clientX, e.clientY);
    if (!spotId) return;
    if (selected) place(spotId, selected);
    else if (placementsRef.current[spotId]) removeFrom(spotId); // tapping a placed tag returns it
  }

  function onChipPointerDown(e: React.PointerEvent<HTMLButtonElement>, labelId: string) {
    if (!editable) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    pressRef.current = { labelId, x: e.clientX, y: e.clientY, dragging: false };
  }

  function onChipPointerMove(e: React.PointerEvent<HTMLButtonElement>) {
    const press = pressRef.current;
    if (!press) return;
    if (!press.dragging && Math.hypot(e.clientX - press.x, e.clientY - press.y) > DRAG_THRESHOLD) {
      press.dragging = true;
    }
    if (press.dragging) setDrag({ labelId: press.labelId, x: e.clientX, y: e.clientY });
  }

  function onChipPointerUp(e: React.PointerEvent<HTMLButtonElement>) {
    const press = pressRef.current;
    pressRef.current = null;
    setDrag(null);
    if (!press || !editable) return;
    if (press.dragging) {
      const spotId = spotAt(e.clientX, e.clientY);
      if (spotId) place(spotId, press.labelId);
    } else {
      setSelected((current) => (current === press.labelId ? null : press.labelId));
    }
  }

  const placedLabelIds = new Set(Object.values(placements));
  const tray = labels.filter((l) => !placedLabelIds.has(l.id));
  const placedCount = Object.keys(placements).length;

  return (
    <div className="flex flex-col gap-3">
      <div ref={containerRef} className="w-full flex justify-center">
        {imageState === 'error' ? (
          <div className="w-full aspect-video rounded-xl bg-surface border border-line flex items-center justify-center">
            <p className="text-fg-muted">Image failed to load</p>
          </div>
        ) : imageState === 'loading' ? (
          <div className="w-full aspect-video rounded-xl bg-surface border border-line flex items-center justify-center">
            <p className="text-fg-muted">Loading image…</p>
          </div>
        ) : (
          <canvas
            ref={canvasRef}
            role="img"
            aria-label={alt}
            onClick={onCanvasClick}
            style={{ width: size?.w ?? 0, height: size?.h ?? 0, touchAction: 'none' }}
            className="rounded-xl border border-line select-none"
          />
        )}
      </div>

      {props.mode === 'play' && (
        <>
          <div className="flex flex-wrap justify-center gap-2 min-h-[2.75rem]">
            {tray.map((label) => (
              <button
                key={label.id}
                type="button"
                disabled={!editable}
                aria-pressed={selected === label.id}
                onPointerDown={(e) => onChipPointerDown(e, label.id)}
                onPointerMove={onChipPointerMove}
                onPointerUp={onChipPointerUp}
                onPointerCancel={() => {
                  pressRef.current = null;
                  setDrag(null);
                }}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    setSelected((current) => (current === label.id ? null : label.id));
                  }
                }}
                style={{ touchAction: 'none' }}
                className={`rounded-full px-4 py-2 text-sm font-semibold border-2 transition-colors select-none
                  ${selected === label.id ? 'bg-accent border-accent-border text-on-accent' : 'bg-raised border-line-strong text-fg'}
                  ${editable ? 'active:scale-95' : 'opacity-50 cursor-not-allowed'}`}
              >
                {label.text}
              </button>
            ))}
            {tray.length === 0 && <p className="text-fg-muted text-sm self-center">All labels placed</p>}
          </div>

          {/* Keyboard and screen-reader path: no canvas needed. */}
          {editable && (
            <div className="flex flex-wrap justify-center gap-2">
              {selected &&
                spots.map((spot, i) => (
                  <button
                    key={`place-${spot.id}`}
                    type="button"
                    onClick={() => place(spot.id, selected)}
                    className="min-h-11 rounded-lg px-3 py-1.5 text-sm font-semibold bg-accent-soft border border-accent-border text-accent-text"
                  >
                    Place on spot {i + 1}
                  </button>
                ))}
              {spots.map((spot, i) =>
                placements[spot.id] ? (
                  <button
                    key={`remove-${spot.id}`}
                    type="button"
                    onClick={() => removeFrom(spot.id)}
                    className="min-h-11 rounded-lg px-3 py-1.5 text-sm font-semibold bg-raised border border-line-strong text-fg"
                  >
                    Remove {labels.find((l) => l.id === placements[spot.id])?.text ?? 'label'} from spot {i + 1}
                  </button>
                ) : null,
              )}
            </div>
          )}

          {props.done ? (
            <p className="text-center text-fg-muted text-sm">Answer submitted — waiting for results…</p>
          ) : props.locked ? (
            <p className="text-center text-warning-text text-sm font-semibold">
              {props.lockedRemainingSeconds && props.lockedRemainingSeconds > 0
                ? 'Paused'
                : "Time's up — your board was saved"}
            </p>
          ) : (
            <button
              type="button"
              disabled={!editable || placedCount === 0}
              onClick={() => props.onDone(placementsRef.current)}
              className="w-full rounded-2xl py-4 text-on-accent font-black text-xl bg-accent hover:bg-accent-hover active:scale-95 transition-all disabled:opacity-40 disabled:cursor-not-allowed"
            >
              I'm done
            </button>
          )}
        </>
      )}

      {drag && (
        <div
          className="fixed z-50 pointer-events-none rounded-full px-4 py-2 text-sm font-semibold bg-accent text-on-accent shadow-lg"
          style={{ left: drag.x, top: drag.y, transform: 'translate(-50%, -120%)' }}
        >
          {labels.find((l) => l.id === drag.labelId)?.text}
        </div>
      )}
    </div>
  );
}
