import { useEffect, useRef } from "react";
import { cn } from "@/lib/utils";

export interface StaticWaveformProps {
  /** Array of normalized [min, max] or peak amplitudes in [0, 1] */
  peaks: number[];
  /** Playback progress fraction in [0, 1] */
  progress?: number;
  height?: number;
  barWidth?: number;
  barGap?: number;
  barRadius?: number;
  barColor?: string;
  progressColor?: string;
  className?: string;
  onSeek?: (fraction: number) => void;
}

/**
 * Lightweight, high-DPI Canvas waveform bar visualizer (ElevenLabs UI style).
 * Supports static rendering for Take History cards and interactive click-to-seek.
 */
export function StaticWaveform({
  peaks,
  progress = 0,
  height = 36,
  barWidth = 2.5,
  barGap = 1.5,
  barRadius = 1.5,
  barColor = "rgba(115, 115, 115, 0.35)",
  progressColor = "rgba(16, 185, 129, 0.9)",
  className,
  onSeek,
}: StaticWaveformProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const dpr = window.devicePixelRatio || 1;
    const width = canvas.clientWidth || 200;
    canvas.width = Math.max(1, Math.round(width * dpr));
    canvas.height = Math.max(1, Math.round(height * dpr));
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, width, height);

    const step = barWidth + barGap;
    const barCount = Math.max(1, Math.floor(width / step));
    const clampedProgress = Math.max(0, Math.min(1, progress));
    const progressX = clampedProgress * width;

    for (let i = 0; i < barCount; i++) {
      const idx = peaks.length > 0 ? Math.floor((i / barCount) * peaks.length) : 0;
      const amp = peaks.length > 0 ? Math.max(0.08, Math.min(1, peaks[idx] ?? 0.1)) : 0.15;
      const barH = Math.max(3, amp * (height - 4));
      const x = i * step;
      const y = (height - barH) / 2;

      ctx.fillStyle = x + barWidth / 2 <= progressX ? progressColor : barColor;
      ctx.beginPath();
      ctx.roundRect(x, y, barWidth, barH, barRadius);
      ctx.fill();
    }
  }, [peaks, progress, height, barWidth, barGap, barRadius, barColor, progressColor]);

  const handleClick = (e: React.MouseEvent<HTMLCanvasElement>) => {
    if (!onSeek) return;
    const rect = e.currentTarget.getBoundingClientRect();
    if (rect.width <= 0) return;
    const frac = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    onSeek(frac);
  };

  return (
    <canvas
      ref={canvasRef}
      style={{ height }}
      onClick={handleClick}
      className={cn(
        "w-full block select-none",
        onSeek && "cursor-pointer",
        className,
      )}
    />
  );
}
