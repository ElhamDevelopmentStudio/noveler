import { useEffect, useRef, useState } from "react";
import WaveSurfer from "wavesurfer.js";
import {
  RiDownloadLine,
  RiInfinityLine,
  RiLoader4Line,
  RiPauseFill,
  RiPlayFill,
} from "@remixicon/react";
import { cn } from "@/lib/utils";

interface SfxWaveformProps {
  cacheKey: string;
  fetchAudio: () => Promise<ArrayBuffer>;
  label: string;
  subtitle?: string | null;
  durationSeconds?: number | null;
  isLooping?: boolean;
  isActive: boolean;
  onActivate: () => void;
  downloadFilename?: string;
}

function getWaveColors() {
  const isDark =
    typeof document !== "undefined" && document.documentElement.classList.contains("dark");
  return isDark
    ? {
        waveColor: "rgba(255, 255, 255, 0.28)",
        progressColor: "#ffffff",
        cursorColor: "rgba(255, 255, 255, 0.55)",
      }
    : {
        waveColor: "rgba(9, 9, 11, 0.22)",
        progressColor: "#09090b",
        cursorColor: "rgba(9, 9, 11, 0.5)",
      };
}

function formatDuration(sec?: number | null): string {
  if (!sec || !Number.isFinite(sec)) return "0:00";
  const m = Math.floor(sec / 60);
  const s = Math.round(sec % 60);
  return `${m}:${s.toString().padStart(2, "0")}`;
}

export function SfxWaveform({
  cacheKey,
  fetchAudio,
  label,
  subtitle,
  durationSeconds,
  isLooping = false,
  isActive,
  onActivate,
  downloadFilename,
}: SfxWaveformProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const wsRef = useRef<WaveSurfer | null>(null);
  const blobUrlRef = useRef<string | null>(null);
  const loopRef = useRef<boolean>(isLooping);

  const [loading, setLoading] = useState(true);
  const [playing, setPlaying] = useState(false);
  const [loopEnabled, setLoopEnabled] = useState(isLooping);
  const [displayDuration, setDisplayDuration] = useState<number | null>(durationSeconds ?? null);

  useEffect(() => {
    loopRef.current = loopEnabled;
  }, [loopEnabled]);

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;

    let cancelled = false;
    setLoading(true);
    setPlaying(false);

    const colors = getWaveColors();
    const ws = WaveSurfer.create({
      container,
      height: 40,
      barWidth: 2,
      barGap: 2,
      barRadius: 2,
      barMinHeight: 2,
      normalize: true,
      cursorWidth: 1,
      waveColor: colors.waveColor,
      progressColor: colors.progressColor,
      cursorColor: colors.cursorColor,
    });
    wsRef.current = ws;

    ws.on("ready", (dur) => {
      if (cancelled) return;
      setLoading(false);
      if (dur && Number.isFinite(dur)) setDisplayDuration(dur);
    });
    ws.on("play", () => {
      if (!cancelled) setPlaying(true);
    });
    ws.on("pause", () => {
      if (!cancelled) setPlaying(false);
    });
    ws.on("finish", () => {
      if (cancelled) return;
      if (loopRef.current) {
        ws.seekTo(0);
        void ws.play();
      } else {
        setPlaying(false);
      }
    });
    ws.on("interaction", () => {
      onActivate();
    });

    const observer = new MutationObserver(() => {
      const next = getWaveColors();
      ws.setOptions({
        waveColor: next.waveColor,
        progressColor: next.progressColor,
        cursorColor: next.cursorColor,
      });
    });
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["class"],
    });

    const loadAudio = async () => {
      try {
        const bytes = await fetchAudio();
        if (cancelled) return;
        const blob = new Blob([bytes], { type: "audio/wav" });
        const url = URL.createObjectURL(blob);
        blobUrlRef.current = url;
        await ws.load(url);
      } catch {
        if (!cancelled) setLoading(false);
      }
    };
    void loadAudio();

    return () => {
      cancelled = true;
      observer.disconnect();
      ws.destroy();
      wsRef.current = null;
      if (blobUrlRef.current) {
        URL.revokeObjectURL(blobUrlRef.current);
        blobUrlRef.current = null;
      }
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cacheKey]);

  useEffect(() => {
    if (!isActive && wsRef.current && wsRef.current.isPlaying()) {
      wsRef.current.pause();
    }
  }, [isActive]);

  const handleTogglePlay = (e: React.MouseEvent) => {
    e.stopPropagation();
    const ws = wsRef.current;
    if (!ws || loading) return;
    if (ws.isPlaying()) {
      ws.pause();
    } else {
      onActivate();
      void ws.play();
    }
  };

  const handleDownload = (e: React.MouseEvent) => {
    e.stopPropagation();
    if (!blobUrlRef.current) return;
    const a = document.createElement("a");
    a.href = blobUrlRef.current;
    a.download = `${(downloadFilename || label).replace(/[^a-zA-Z0-9_-]+/g, "_")}.wav`;
    document.body.appendChild(a);
    a.click();
    a.remove();
  };

  return (
    <div className="flex items-center gap-3.5 flex-1 min-w-0">
      <button
        type="button"
        disabled={loading}
        onClick={handleTogglePlay}
        className={cn(
          "h-9 w-9 rounded-full shrink-0 flex items-center justify-center transition-all cursor-pointer disabled:opacity-50",
          playing
            ? "bg-foreground text-background scale-105"
            : "bg-muted/80 text-foreground hover:bg-foreground hover:text-background",
        )}
        aria-label={playing ? `Pause ${label}` : `Play ${label}`}
      >
        {loading ? (
          <RiLoader4Line className="h-4 w-4 animate-spin" />
        ) : playing ? (
          <RiPauseFill className="h-4 w-4" />
        ) : (
          <RiPlayFill className="h-4 w-4 ml-0.5" />
        )}
      </button>

      <div className="w-28 sm:w-36 shrink-0 min-w-0">
        <div className="text-xs font-medium text-foreground truncate">{label}</div>
        <div className="text-[10px] font-mono text-muted-foreground/75 flex items-center gap-1.5 truncate">
          <span>{formatDuration(displayDuration)}</span>
          {subtitle && (
            <>
              <span>·</span>
              <span className="truncate">{subtitle}</span>
            </>
          )}
        </div>
      </div>

      <div className="flex-1 min-w-0 relative" onClick={(e) => e.stopPropagation()}>
        <div ref={containerRef} className="w-full" />
        {loading && (
          <div className="absolute inset-0 flex items-center pointer-events-none">
            <div className="w-full h-[1px] bg-foreground/20 animate-pulse" />
          </div>
        )}
      </div>

      {/* Live Loop Audition Toggle */}
      <button
        type="button"
        onClick={(e) => {
          e.stopPropagation();
          setLoopEnabled((v) => !v);
        }}
        title={loopEnabled ? "Loop audition enabled" : "Enable loop audition"}
        className={cn(
          "h-7 w-7 rounded-md flex items-center justify-center transition-colors cursor-pointer shrink-0",
          loopEnabled
            ? "bg-muted text-foreground"
            : "text-muted-foreground/50 hover:text-foreground hover:bg-muted/50",
        )}
      >
        <RiInfinityLine className="h-3.5 w-3.5" />
      </button>

      {/* Download WAV */}
      <button
        type="button"
        disabled={loading}
        onClick={handleDownload}
        title="Download WAV"
        className="h-7 w-7 rounded-md flex items-center justify-center text-muted-foreground/60 hover:text-foreground hover:bg-muted/50 transition-colors cursor-pointer shrink-0 disabled:opacity-30"
      >
        <RiDownloadLine className="h-3.5 w-3.5" />
      </button>
    </div>
  );
}
