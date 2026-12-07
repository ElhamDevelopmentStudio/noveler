// Adapted from beui.dev/micro-interactions/star-rating (starc007/ui-components)
import { animate, motion, useReducedMotion } from "motion/react";
import { type KeyboardEvent, type MouseEvent, useEffect, useRef, useState } from "react";
import { EASE_OUT, SPRING_PRESS, useHoverCapable } from "@/lib/motion-utils";
import { cn } from "@/lib/utils";

export interface StarRatingProps {
  /** Selected stars, 0 for none. */
  value?: number;
  /** The initial rating when uncontrolled. Default: 0 */
  defaultValue?: number;
  /** Called with the new rating (1..max, or 0 when cleared with allowClear). */
  onValueChange?: (value: number) => void;
  /** Number of stars. Default: 5 */
  max?: number;
  /** Shows the value without taking input. */
  readOnly?: boolean;
  /** Dims the stars and stops input. Default: false */
  disabled?: boolean;
  /** Clicking the currently selected star clears the rating back to 0. Default: false */
  allowClear?: boolean;
  /** Stop click/keydown event propagation (useful inside clickable cards/rows). */
  stopPropagation?: boolean;
  /** Star size in pixels. Default: 18 */
  size?: number;
  /** Accessible group label. */
  "aria-label"?: string;
  /** Classes merged onto the root element. */
  className?: string;
}

const STAGGER = 0.06;
const FILL = { duration: 0.28, ease: EASE_OUT } as const;
const DRAIN = { duration: 0.18, ease: EASE_OUT } as const;
const PREVIEW = { duration: 0.12, ease: EASE_OUT } as const;
const HOP = { duration: 0.42, ease: EASE_OUT } as const;

const SPARKS = Array.from({ length: 6 }, (_, index) => {
  const angle = (index / 6) * Math.PI * 2 - Math.PI / 2;
  const distance = index % 2 === 0 ? 1 : 0.72;
  return {
    id: index,
    x: Math.cos(angle) * distance,
    y: Math.sin(angle) * distance,
    far: index % 2 === 0,
  };
});

type Sweep = { from: number; to: number };

function StarIcon({ size, className }: { size: number; className?: string }) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
      aria-hidden="true"
    >
      <path d="M11.525 2.295a.53.53 0 0 1 .95 0l2.31 4.679a2.123 2.123 0 0 0 1.595 1.16l5.166.756a.53.53 0 0 1 .294.904l-3.736 3.638a2.123 2.123 0 0 0-.611 1.878l.882 5.14a.53.53 0 0 1-.771.56l-4.618-2.428a2.122 2.122 0 0 0-1.973 0L6.396 21.01a.53.53 0 0 1-.77-.56l.881-5.139a2.122 2.122 0 0 0-.611-1.879L2.16 9.795a.53.53 0 0 1 .294-.906l5.165-.755a2.122 2.122 0 0 0 1.597-1.16z" />
    </svg>
  );
}

/**
 * Animated star rating built as a radio group (beui.dev StarRating).
 * A new rating sends a wave down the row with hops, a spring pop, and sparks.
 */
export function StarRating({
  value: valueProp,
  defaultValue = 0,
  onValueChange,
  max = 5,
  readOnly = false,
  disabled = false,
  allowClear = false,
  stopPropagation = false,
  size = 18,
  "aria-label": ariaLabel = "Rating",
  className,
}: StarRatingProps) {
  const reduce = Boolean(useReducedMotion());
  const canHover = useHoverCapable();
  const [internal, setInternal] = useState(defaultValue);
  const value = valueProp ?? internal;
  const [hover, setHover] = useState<number | null>(null);
  const [sweep, setSweep] = useState<Sweep | null>(null);
  const [play, setPlay] = useState<(Sweep & { id: number }) | null>(null);
  const buttons = useRef<(HTMLButtonElement | null)[]>([]);
  const interactive = !readOnly && !disabled;

  const previewing = interactive && canHover && hover !== null;
  const shown = previewing ? hover : value;

  const [seen, setSeen] = useState(value);
  if (seen !== value) {
    const from = previewing ? Math.min(seen, shown) : seen;
    setSeen(value);
    setSweep({ from, to: value });
    setPlay((current) => ({ from, to: value, id: (current?.id ?? 0) + 1 }));
  }
  const burst = play && play.to > 0 ? { star: play.to, id: play.id } : null;

  useEffect(() => {
    if (!play || reduce || play.to === 0) return;
    const face = (star: number) =>
      buttons.current[star - 1]?.querySelector("[data-star-face]");
    const { from, to } = play;
    const start = to > from ? from + 1 : to;
    for (let star = start; star < to; star++) {
      const el = face(star);
      if (el) {
        animate(
          el,
          { y: [0, -6, 0], rotate: [0, -12, 0] },
          { ...HOP, delay: (star - start) * STAGGER },
        );
      }
    }
    const chosen = face(to);
    const delay = Math.max(0, to - start) * STAGGER;
    if (chosen) {
      animate(
        chosen,
        { scale: [0.6, 1], rotate: [-20, 0] },
        { ...SPRING_PRESS, delay },
      );
    }
  }, [play?.id, reduce]);

  const tabStop = Math.max(1, Math.min(value, max));

  const waveDelay = (star: number) => {
    if (reduce || !sweep) return 0;
    const { from, to } = sweep;
    if (to > from && star > from && star <= to) return (star - from - 1) * STAGGER;
    if (to < from && star > to && star <= from) return (from - star) * STAGGER;
    return 0;
  };

  const select = (next: number) => {
    if (!interactive) return;
    const clamped = Math.max(1, Math.min(max, next));
    if (clamped === value) {
      if (allowClear) {
        if (valueProp === undefined) setInternal(0);
        onValueChange?.(0);
        return;
      }
      setPlay((current) => ({ from: value, to: value, id: (current?.id ?? 0) + 1 }));
      return;
    }
    if (valueProp === undefined) setInternal(clamped);
    onValueChange?.(clamped);
  };

  const handleClick = (event: MouseEvent<HTMLButtonElement>, star: number) => {
    if (stopPropagation) event.stopPropagation();
    select(star);
  };

  const onKeyDown = (event: KeyboardEvent<HTMLButtonElement>, star: number) => {
    if (stopPropagation) event.stopPropagation();
    if (allowClear && (event.key === "Backspace" || event.key === "Delete")) {
      event.preventDefault();
      if (valueProp === undefined) setInternal(0);
      onValueChange?.(0);
      return;
    }
    const moves: Record<string, number> = {
      ArrowRight: star + 1,
      ArrowUp: star + 1,
      ArrowLeft: star - 1,
      ArrowDown: star - 1,
      Home: 1,
      End: max,
    };
    const target = moves[event.key];
    if (target === undefined) return;
    event.preventDefault();
    const next = Math.max(1, Math.min(max, target));
    buttons.current[next - 1]?.focus();
    select(next);
  };

  return (
    <div
      role="radiogroup"
      aria-label={ariaLabel}
      aria-readonly={readOnly || undefined}
      aria-disabled={disabled || undefined}
      onClick={stopPropagation ? (e) => e.stopPropagation() : undefined}
      onPointerLeave={() => setHover(null)}
      className={cn("inline-flex items-center", disabled && "opacity-50", className)}
    >
      {Array.from({ length: max }, (_, index) => {
        const star = index + 1;
        const filled = star <= shown;
        const lifted = previewing && star === hover && !reduce;
        const delay = previewing ? 0 : waveDelay(star);
        const sparks = burst?.star === star && !reduce ? burst : null;

        return (
          <motion.button
            key={star}
            ref={(node) => {
              buttons.current[index] = node;
            }}
            type="button"
            role="radio"
            aria-checked={star === value}
            aria-label={`${star} of ${max} stars`}
            tabIndex={star === tabStop ? 0 : -1}
            disabled={disabled}
            onClick={(event) => handleClick(event, star)}
            onKeyDown={(event) => onKeyDown(event, star)}
            onPointerEnter={() => {
              if (!interactive) return;
              setHover(star);
              setSweep(null);
            }}
            className={cn(
              "relative inline-flex items-center justify-center rounded-full p-0.5",
              "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50",
              interactive ? "cursor-pointer" : "cursor-default",
              readOnly && "pointer-events-none",
            )}
          >
            {sparks ? (
              <span
                key={sparks.id}
                aria-hidden="true"
                className="pointer-events-none absolute inset-0"
              >
                {SPARKS.map((spark) => (
                  <motion.span
                    key={spark.id}
                    className={cn(
                      "absolute top-1/2 left-1/2 rounded-full bg-amber-400",
                      spark.far ? "size-1" : "size-[3px]",
                    )}
                    style={{ translate: "-50% -50%" }}
                    initial={{ opacity: 0, x: 0, y: 0 }}
                    animate={{
                      opacity: [0, 1, 0],
                      x: spark.x * size,
                      y: spark.y * size,
                    }}
                    transition={{
                      duration: 0.45,
                      ease: EASE_OUT,
                      delay: waveDelay(star) + 0.05,
                    }}
                  />
                ))}
              </span>
            ) : null}
            <motion.span
              aria-hidden="true"
              className="inline-flex"
              initial={false}
              animate={{ y: lifted ? -3 : 0 }}
              transition={SPRING_PRESS}
            >
              <span data-star-face="" className="relative inline-flex">
                <StarIcon
                  size={size}
                  className="fill-muted text-muted-foreground/30"
                />
                <motion.span
                  className="absolute inset-0 inline-flex"
                  initial={false}
                  animate={{
                    clipPath: filled
                      ? "circle(75% at 50% 55%)"
                      : "circle(0% at 50% 55%)",
                  }}
                  transition={
                    reduce
                      ? { duration: 0 }
                      : { ...(previewing ? PREVIEW : filled ? FILL : DRAIN), delay }
                  }
                >
                  <StarIcon
                    size={size}
                    className={cn(
                      "fill-current transition-colors duration-150",
                      previewing && shown !== value
                        ? "text-amber-300"
                        : "text-amber-400",
                    )}
                  />
                </motion.span>
              </span>
            </motion.span>
          </motion.button>
        );
      })}
    </div>
  );
}
