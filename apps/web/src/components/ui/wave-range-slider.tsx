// Adapted from beui.dev/components/motion/range-slider/wave (starc007/ui-components)
import { motion, useReducedMotion } from "motion/react";
import { useMemo } from "react";
import {
  type SliderOptions,
  TOUCH_GESTURE_CLASS,
  useSlider,
} from "@/lib/motion-utils";
import { cn } from "@/lib/utils";

const SPRING_BAR = {
  type: "spring",
  stiffness: 420,
  damping: 20,
  mass: 0.5,
} as const;

const SIZE_PRESETS = {
  sm: { track: "h-7 gap-[2px]", bar: "h-5", defaultBars: 16, spread: 2.0 },
  md: { track: "h-10 gap-[3px]", bar: "h-8", defaultBars: 26, spread: 2.4 },
  lg: { track: "h-14 gap-1", bar: "h-11", defaultBars: 32, spread: 2.6 },
} as const;

export interface WaveRangeSliderProps extends SliderOptions {
  /** Number of equalizer bars drawn across the track. */
  bars?: number;
  /** Visual density preset. Default: "md" */
  size?: "sm" | "md" | "lg";
  /** Optional accent color class for filled bars (defaults to bg-primary). */
  filledClassName?: string;
  /** Classes merged onto the slider track. */
  className?: string;
}

/**
 * Equalizer wave slider (beui.dev WaveSlider): bars rise into a Gaussian crest
 * around the handle position and ripple down the track as you drag.
 */
export function WaveRangeSlider({
  bars,
  size = "md",
  filledClassName,
  className,
  ...options
}: WaveRangeSliderProps) {
  const preset = SIZE_PRESETS[size];
  const barCount = bars ?? preset.defaultBars;
  const spread = preset.spread;
  const reduce = useReducedMotion();
  const { percent, dragging, trackProps, sliderProps } = useSlider(options);

  const keys = useMemo(
    () => Array.from({ length: barCount }, (_, i) => `bar-${i}`),
    [barCount],
  );

  const head = (percent / 100) * (barCount - 1);
  const lanes = keys.map((key, i) => {
    const distance = Math.abs(i - head);
    return {
      key,
      distance,
      crest: Math.exp(-(distance ** 2) / (2 * spread ** 2)),
      filled: percent > 0 && i <= Math.round(head),
    };
  });

  return (
    <div
      {...trackProps}
      className={cn(
        "relative flex w-full touch-none items-center justify-between",
        preset.track,
        TOUCH_GESTURE_CLASS,
        options.disabled
          ? "pointer-events-none opacity-50"
          : "cursor-grab active:cursor-grabbing",
        className,
      )}
    >
      {lanes.map((lane) => (
        <motion.span
          key={lane.key}
          className={cn(
            "flex-1 origin-center rounded-full transition-colors duration-100",
            preset.bar,
            lane.filled
              ? filledClassName || "bg-primary"
              : "bg-foreground/25 dark:bg-foreground/30",
          )}
          animate={{
            scaleY: reduce ? 0.4 : 0.22 + lane.crest * (dragging ? 0.78 : 0.6),
          }}
          transition={
            reduce
              ? { duration: 0 }
              : { ...SPRING_BAR, delay: Math.min(lane.distance * 0.012, 0.12) }
          }
        />
      ))}

      <button
        type="button"
        {...sliderProps}
        className="absolute inset-0 touch-none rounded-xl outline-none ring-foreground/30 focus-visible:ring-2"
      />
    </div>
  );
}
