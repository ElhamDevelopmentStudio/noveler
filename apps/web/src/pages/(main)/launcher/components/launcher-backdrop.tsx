import { useEffect, useRef } from "react";

/**
 * Interactive Acoustic Harmonic Field & Editorial Halftone Dot-Matrix Backdrop.
 * - Adapts seamlessly to both Light (editorial warm stone) and Dark (deep obsidian) themes.
 * - Respects `prefers-reduced-motion` (renders a single crisp static frame when reduced).
 * - Subtle pointer parallax on the harmonic sound ribbons for tactile studio depth.
 */
export function LauncherBackdrop() {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let rafId = 0;
    let width = 0;
    let height = 0;
    let dpr = 1;
    let pointerX = 0.5;
    let pointerY = 0.4;
    let smoothX = 0.5;
    let smoothY = 0.4;

    const resize = () => {
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      width = window.innerWidth;
      height = window.innerHeight;
      canvas.width = Math.floor(width * dpr);
      canvas.height = Math.floor(height * dpr);
      canvas.style.width = `${width}px`;
      canvas.style.height = `${height}px`;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    };

    const onPointerMove = (e: PointerEvent) => {
      if (width > 0 && height > 0) {
        pointerX = e.clientX / width;
        pointerY = e.clientY / height;
      }
    };

    resize();
    window.addEventListener("resize", resize);
    window.addEventListener("pointermove", onPointerMove, { passive: true });

    const draw = (timeMs: number) => {
      const isDark = document.documentElement.classList.contains("dark");
      const t = reducedMotion ? 0 : timeMs * 0.00035;

      smoothX += (pointerX - smoothX) * 0.04;
      smoothY += (pointerY - smoothY) * 0.04;

      ctx.clearRect(0, 0, width, height);

      // 1. Warm editorial atmospheric glows (non-purple: sage emerald, warm terracotta/amber, slate-gold)
      const glowA = ctx.createRadialGradient(
        width * (0.16 + (smoothX - 0.5) * 0.06),
        height * (0.18 + (smoothY - 0.5) * 0.06),
        10,
        width * 0.18,
        height * 0.2,
        Math.max(width, height) * 0.55,
      );
      if (isDark) {
        glowA.addColorStop(0, "rgba(16, 185, 129, 0.14)");
        glowA.addColorStop(0.5, "rgba(16, 185, 129, 0.04)");
        glowA.addColorStop(1, "rgba(12, 10, 9, 0)");
      } else {
        glowA.addColorStop(0, "rgba(16, 185, 129, 0.14)");
        glowA.addColorStop(0.5, "rgba(167, 229, 211, 0.08)");
        glowA.addColorStop(1, "rgba(245, 245, 245, 0)");
      }
      ctx.fillStyle = glowA;
      ctx.fillRect(0, 0, width, height);

      const glowB = ctx.createRadialGradient(
        width * (0.84 - (smoothX - 0.5) * 0.05),
        height * (0.24 + (smoothY - 0.5) * 0.05),
        10,
        width * 0.82,
        height * 0.28,
        Math.max(width, height) * 0.5,
      );
      if (isDark) {
        glowB.addColorStop(0, "rgba(245, 158, 11, 0.11)");
        glowB.addColorStop(0.5, "rgba(234, 88, 12, 0.04)");
        glowB.addColorStop(1, "rgba(12, 10, 9, 0)");
      } else {
        glowB.addColorStop(0, "rgba(244, 197, 168, 0.24)");
        glowB.addColorStop(0.55, "rgba(245, 158, 11, 0.06)");
        glowB.addColorStop(1, "rgba(245, 245, 245, 0)");
      }
      ctx.fillStyle = glowB;
      ctx.fillRect(0, 0, width, height);

      // 2. Subtle architectural halftone dot matrix (Mistral Studio inspired)
      const spacing = 28;
      ctx.fillStyle = isDark ? "rgba(255, 255, 255, 0.055)" : "rgba(12, 10, 9, 0.065)";
      for (let y = spacing / 2; y < height; y += spacing) {
        for (let x = spacing / 2; x < width; x += spacing) {
          ctx.fillRect(x, y, 1.25, 1.25);
        }
      }

      // 3. Flowing acoustic harmonic wave ribbons
      const ribbons = [
        {
          yBase: height * 0.68,
          amp: 34,
          freq: 0.0026,
          speed: 1.0,
          color: isDark ? "rgba(16, 185, 129, 0.16)" : "rgba(16, 185, 129, 0.22)",
          lineWidth: 1.5,
        },
        {
          yBase: height * 0.72,
          amp: 24,
          freq: 0.0038,
          speed: -1.3,
          color: isDark ? "rgba(245, 158, 11, 0.13)" : "rgba(217, 119, 6, 0.16)",
          lineWidth: 1.25,
        },
        {
          yBase: height * 0.76,
          amp: 18,
          freq: 0.0052,
          speed: 0.75,
          color: isDark ? "rgba(148, 163, 184, 0.11)" : "rgba(120, 113, 108, 0.15)",
          lineWidth: 1.0,
        },
      ];

      for (const r of ribbons) {
        ctx.beginPath();
        const parallaxOffset = (smoothY - 0.5) * 26;
        for (let x = 0; x <= width; x += 8) {
          const normX = x / Math.max(1, width);
          // Envelope tapers smoothly at left/right edges
          const envelope = Math.sin(normX * Math.PI);
          const y =
            r.yBase +
            parallaxOffset +
            Math.sin(x * r.freq + t * r.speed * 3.2) * r.amp * envelope +
            Math.cos(x * r.freq * 2.1 - t * r.speed * 2.0) * (r.amp * 0.35) * envelope;
          if (x === 0) ctx.moveTo(x, y);
          else ctx.lineTo(x, y);
        }
        ctx.strokeStyle = r.color;
        ctx.lineWidth = r.lineWidth;
        ctx.stroke();
      }

      if (!reducedMotion) {
        rafId = requestAnimationFrame(draw);
      }
    };

    rafId = requestAnimationFrame(draw);

    return () => {
      cancelAnimationFrame(rafId);
      window.removeEventListener("resize", resize);
      window.removeEventListener("pointermove", onPointerMove);
    };
  }, []);

  return (
    <canvas
      ref={canvasRef}
      aria-hidden="true"
      className="fixed inset-0 z-0 pointer-events-none select-none"
    />
  );
}
