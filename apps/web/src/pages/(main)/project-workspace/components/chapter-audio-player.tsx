import { useState, useRef, useCallback, useEffect, useMemo } from "react";
import { Link } from "react-router-dom";
import {
  RiPlayFill,
  RiPauseFill,
  RiSkipBackLine,
  RiSkipForwardLine,
  RiVolumeUpLine,
  RiVolumeMuteLine,
  RiFocus3Line,
  RiSparklingLine,
  RiLoader4Line,
  RiErrorWarningLine,
  RiCloseLine,
  RiSettings4Line,
  RiTelegram2Line,
  RiCheckLine,
  RiExternalLinkLine,
  RiEqualizerLine,
} from "@remixicon/react";
import { toast } from "sonner";
import type { UseChapterAudioReturn } from "./use-chapter-audio";
import type { ChapterPreflightAudioResponse, ScriptSegment } from "@novelova/shared-types";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { downloadChapterAudacityStems, sendChapterToTelegram } from "@/services/chapters";
import { ModelCacheModal } from "./model-cache-modal";

interface ChapterAudioPlayerProps {
  audio: UseChapterAudioReturn;
  projectId?: string;
  chapterId?: string;
  chapterTitle?: string;
  chapterNumber?: number;
  segments?: ScriptSegment[];
  onOpenGenerateModal?: () => void;
  onResumeRemaining?: () => void;
}

function formatTime(seconds: number): string {
  if (isNaN(seconds) || seconds <= 0) return "0:00";
  const mins = Math.floor(seconds / 60);
  const secs = Math.floor(seconds % 60);
  return `${mins}:${secs.toString().padStart(2, "0")}`;
}

export function ChapterAudioPlayer({
  audio,
  projectId,
  chapterId,
  chapterTitle,
  chapterNumber,
  segments,
  onOpenGenerateModal,
  onResumeRemaining,
}: ChapterAudioPlayerProps) {
  const progressBarRef = useRef<HTMLDivElement>(null);
  const confirm = useConfirm();
  const [localTime, setLocalTime] = useState(0);
  const [isScrubbing, setIsScrubbing] = useState(false);
  const [scrubTime, setScrubTime] = useState<number | null>(null);
  const seekThrottleRef = useRef<NodeJS.Timeout | null>(null);

  const [hoverTime, setHoverTime] = useState<number | null>(null);
  const [hoverPosition, setHoverPosition] = useState<number>(0);
  const [isSendingTelegram, setIsSendingTelegram] = useState(false);
  const [isExportingStems, setIsExportingStems] = useState(false);
  const [telegramStatus, setTelegramStatus] = useState<{
    type: "success" | "error" | "unconfigured";
    message: string;
  } | null>(null);

  const [modelCacheModalOpen, setModelCacheModalOpen] = useState(false);
  const [pendingPreflight, setPendingPreflight] = useState<ChapterPreflightAudioResponse | null>(null);

  const {
    isGenerated,
    isGenerating,
    generationError,
    audioPlaybackError,
    accountUsed,
    isPlaying,
    duration,
    playbackRate,
    volume,
    isMuted,
    autoScroll,
    audioUrl,
    alignments,
    auditioningSegmentId,
    auditionTake,
    stopAudition,
    togglePlayPause,
    seek,
    skipNext,
    skipPrev,
    cyclePlaybackRate,
    setVolume,
    toggleMute,
    toggleAutoScroll,
    startGeneration,
    resetAudio,
    clearGenerationError,
    audioRef,
  } = audio;

  const completedTakesCount = alignments.filter((a) => Boolean(a.audio_url)).length;
  const totalTakesCount = alignments.length;
  const firstPlayableTake = alignments.find((a) => Boolean(a.audio_url));

  const handleInitiateGeneration = async () => {
    if (onOpenGenerateModal) {
      onOpenGenerateModal();
      return;
    }
    if (audio.preflightGeneration) {
      const preflight = await audio.preflightGeneration();
      if (preflight && preflight.requires_decision) {
        setPendingPreflight(preflight);
        setModelCacheModalOpen(true);
        return;
      }
    }
    await startGeneration({ cacheToDataset: true });
  };

  const handleConfirmModelCache = async (options: { cacheToDataset: boolean }) => {
    await startGeneration({
      ttsModel: pendingPreflight?.model_id,
      cacheToDataset: options.cacheToDataset,
    });
  };

  // Reset scrubber & local time on chapter change
  useEffect(() => {
    setLocalTime(0);
    setIsScrubbing(false);
    setScrubTime(null);
    if (seekThrottleRef.current) {
      clearTimeout(seekThrottleRef.current);
      seekThrottleRef.current = null;
    }
  }, [chapterId]);

  const calculateTimeFromClientX = useCallback(
    (clientX: number) => {
      const bar = progressBarRef.current;
      if (!bar || duration <= 0) return 0;
      const rect = bar.getBoundingClientRect();
      const clickX = Math.max(0, Math.min(clientX - rect.left, rect.width));
      const percentage = clickX / rect.width;
      return percentage * duration;
    },
    [duration],
  );

  const handlePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!isGenerated || duration <= 0) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    setIsScrubbing(true);
    const targetTime = calculateTimeFromClientX(e.clientX);
    setScrubTime(targetTime);
    setLocalTime(targetTime);
    seek(targetTime);
  };

  const handlePointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!isGenerated || duration <= 0) return;
    const bar = progressBarRef.current;
    if (bar) {
      const rect = bar.getBoundingClientRect();
      const clickX = Math.max(0, Math.min(e.clientX - rect.left, rect.width));
      setHoverPosition(clickX);
      setHoverTime((clickX / rect.width) * duration);
    }
    if (!isScrubbing) return;
    const moveTime = calculateTimeFromClientX(e.clientX);
    setScrubTime(moveTime);
    setLocalTime(moveTime);

    // Throttle audio seek to 60ms to prevent audio decode stalls and crackles
    if (!seekThrottleRef.current) {
      seekThrottleRef.current = setTimeout(() => {
        seek(moveTime);
        seekThrottleRef.current = null;
      }, 60);
    }
  };

  const handlePointerUp = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!isScrubbing) return;
    if (e.currentTarget.hasPointerCapture(e.pointerId)) {
      e.currentTarget.releasePointerCapture(e.pointerId);
    }
    setIsScrubbing(false);
    setScrubTime(null);
    if (seekThrottleRef.current) {
      clearTimeout(seekThrottleRef.current);
      seekThrottleRef.current = null;
    }
    const finalTime = calculateTimeFromClientX(e.clientX);
    setLocalTime(finalTime);
    seek(finalTime);
  };

  const handlePointerLeave = () => {
    if (!isScrubbing) {
      setHoverTime(null);
    }
  };

  const handleScrubberKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (!isGenerated || duration <= 0) return;
    const base = scrubTime !== null ? scrubTime : localTime;
    let nextTime: number | null = null;
    if (e.key === "ArrowRight") nextTime = Math.min(duration, base + 5);
    else if (e.key === "ArrowLeft") nextTime = Math.max(0, base - 5);
    else if (e.key === "PageUp") nextTime = Math.min(duration, base + 15);
    else if (e.key === "PageDown") nextTime = Math.max(0, base - 15);
    else if (e.key === "Home") nextTime = 0;
    else if (e.key === "End") nextTime = duration;
    if (nextTime !== null) {
      e.preventDefault();
      setLocalTime(nextTime);
      seek(nextTime);
    }
  };

  const handleConfirmCancelGeneration = async () => {
    const confirmed = await confirm({
      title: "Cancel audio synthesis?",
      description:
        "This stops the active chapter audio generation and clears in-progress synthesis state.",
      confirmLabel: "Cancel synthesis",
      variant: "destructive",
    });
    if (confirmed) {
      resetAudio();
    }
  };

  const hoveredSegment = useMemo(() => {
    if (hoverTime === null || alignments.length === 0) return null;
    const timeMs = Math.round(hoverTime * 1000);
    const align = alignments.find((s) => timeMs >= s.start_ms && timeMs < s.end_ms);
    if (!align) return null;
    const scriptSeg = segments?.find((s) => s.id === align.segment_id);
    return {
      orderIndex: align.order_index,
      speaker: scriptSeg?.speaker || (scriptSeg?.is_dialogue ? "Dialogue" : "Narrator"),
    };
  }, [hoverTime, alignments, segments]);

  const handleSendTelegram = async () => {
    if (!projectId || !chapterId || isSendingTelegram) return;
    setIsSendingTelegram(true);
    setTelegramStatus(null);

    try {
      const res = await sendChapterToTelegram(projectId, chapterId, !isGenerated);
      setTelegramStatus({
        type: "success",
        message: res.is_preview
          ? `Delivered Chapter ${res.chapter_number} preview to Telegram!`
          : `Delivered Chapter ${res.chapter_number} master audio to Telegram!`,
      });
      setTimeout(() => {
        setTelegramStatus((curr) => (curr?.type === "success" ? null : curr));
      }, 5000);
    } catch (err: unknown) {
      const axiosErr = err as {
        response?: { data?: { error?: { message?: string; code?: string }; message?: string } };
        message?: string;
      };
      const code = axiosErr.response?.data?.error?.code;
      const msg =
        axiosErr.response?.data?.error?.message ||
        axiosErr.response?.data?.message ||
        axiosErr.message ||
        "Failed to deliver audio to Telegram.";

      if (code === "TELEGRAM_NOT_CONFIGURED" || msg.toLowerCase().includes("not configured")) {
        setTelegramStatus({
          type: "unconfigured",
          message: "Telegram not configured. Open Profile Settings > Telegram to connect your bot.",
        });
      } else {
        setTelegramStatus({
          type: "error",
          message: msg,
        });
      }
    } finally {
      setIsSendingTelegram(false);
    }
  };

  const currentDisplayTime = isScrubbing && scrubTime !== null ? scrubTime : localTime;
  const progressPercent =
    isGenerated && duration > 0 ? (currentDisplayTime / duration) * 100 : 0;

  return (
    <div className="w-full bg-white/95 dark:bg-[#0c0d10]/95 backdrop-blur-md border-t border-neutral-200/60 dark:border-white/[0.06] select-none z-30 transition-all relative">
      {/* Real HTML5 audio element */}
      <audio
        ref={audioRef}
        src={audioUrl || undefined}
        preload="auto"
        onTimeUpdate={() => {
          if (audioRef.current && !isScrubbing) {
            setLocalTime(audioRef.current.currentTime);
          }
        }}
        className="hidden"
      />

      {/* Floating Quota / Generation Error Notification Card */}
      {(generationError || audioPlaybackError) && (
        <div className="absolute -top-20 left-4 right-4 sm:left-12 sm:right-12 z-50 animate-in fade-in slide-in-from-bottom-2 duration-200 pointer-events-auto">
          <div className="bg-neutral-900/95 dark:bg-neutral-100/95 backdrop-blur-md text-white dark:text-neutral-900 px-4 py-2.5 rounded-xl shadow-xl border border-neutral-700/50 dark:border-neutral-300/50 flex flex-wrap sm:flex-nowrap items-center justify-between gap-3 text-xs">
            <div className="flex items-center gap-2 min-w-0">
              <RiErrorWarningLine className="h-4 w-4 shrink-0 text-amber-400 dark:text-amber-600" />
              <span className="line-clamp-2 sm:line-clamp-1 font-medium select-text">
                {generationError || audioPlaybackError}
              </span>
            </div>

            <div className="flex items-center gap-2 shrink-0">
              {onResumeRemaining && (
                <button
                  type="button"
                  onClick={() => {
                    clearGenerationError();
                    onResumeRemaining();
                  }}
                  className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-amber-400 text-neutral-950 hover:bg-amber-300 font-semibold transition-colors text-[11px] cursor-pointer"
                >
                  <RiSparklingLine className="h-3 w-3" />
                  <span>Resume Remaining</span>
                </button>
              )}

              <Link
                to="/profile?tab=kaggle"
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-white/10 dark:bg-neutral-900/10 hover:bg-white/20 dark:hover:bg-neutral-900/20 font-semibold transition-colors text-[11px]"
              >
                <RiSettings4Line className="h-3 w-3" />
                <span>Compute Settings</span>
              </Link>

              <button
                type="button"
                onClick={clearGenerationError}
                aria-label="Dismiss error"
                className="p-1 rounded-md hover:bg-white/10 dark:hover:bg-neutral-900/10 transition-colors cursor-pointer"
                title="Dismiss"
              >
                <RiCloseLine className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Hairline Timeline Scrubber Bar with VoiceStudio markers */}
      <div
        ref={progressBarRef}
        role="slider"
        tabIndex={isGenerated ? 0 : -1}
        aria-label="Chapter audio timeline"
        aria-valuemin={0}
        aria-valuemax={Math.round(duration)}
        aria-valuenow={Math.round(scrubTime !== null ? scrubTime : localTime)}
        aria-valuetext={`${formatTime(scrubTime !== null ? scrubTime : localTime)} of ${formatTime(duration)}`}
        aria-disabled={!isGenerated}
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        onPointerCancel={handlePointerUp}
        onPointerLeave={handlePointerLeave}
        onKeyDown={handleScrubberKeyDown}
        className={`relative touch-none focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${
          isScrubbing ? "h-[6px]" : "h-[4px] hover:h-[6px] focus-visible:h-[6px]"
        } w-full transition-[height,background-color] ${
          isGenerated
            ? "cursor-pointer bg-neutral-200/80 dark:bg-neutral-800/80"
            : "cursor-default bg-neutral-100 dark:bg-neutral-900/60"
        }`}
        title={isGenerated ? "Click, drag, or use arrow keys to scrub audio" : "Audio not generated yet"}
      >
        {/* Segment boundary tick marks (VoiceStudio-style timeline markers) */}
        {isGenerated && duration > 0 && alignments.length > 1 && alignments.length <= 160 && (
          <div className="absolute inset-0 pointer-events-none overflow-hidden flex">
            {alignments.map((seg) => {
              const leftPct = (seg.start_ms / (duration * 1000)) * 100;
              return (
                <div
                  key={seg.segment_id}
                  className="absolute top-0 bottom-0 w-[1px] bg-neutral-400/25 dark:bg-neutral-600/25"
                  style={{ left: `${leftPct}%` }}
                />
              );
            })}
          </div>
        )}

        {/* Progress fill */}
        {isGenerated && (
          <div
            className="absolute top-0 bottom-0 left-0 bg-neutral-900 dark:bg-neutral-100 pointer-events-none"
            style={{ width: `${Math.min(100, Math.max(0, progressPercent))}%` }}
          />
        )}

        {/* Hover Scrub Preview */}
        {isGenerated && hoverTime !== null && (
          <div
            className="absolute top-0 bottom-0 left-0 bg-neutral-400/20 dark:bg-white/15 pointer-events-none"
            style={{ width: `${hoverPosition}px` }}
          />
        )}

        {/* Hover Time & Speaker Tooltip */}
        {isGenerated && hoverTime !== null && (
          <div
            className="absolute -top-8 -translate-x-1/2 bg-neutral-900 text-white dark:bg-neutral-100 dark:text-neutral-900 text-[10px] font-mono font-medium px-2 py-0.5 rounded shadow-lg pointer-events-none z-40 whitespace-nowrap flex items-center gap-1.5"
            style={{ left: `${hoverPosition}px` }}
          >
            <span>{formatTime(hoverTime)}</span>
            {hoveredSegment?.speaker && (
              <>
                <span className="opacity-40">·</span>
                <span className="font-sans font-semibold opacity-90 max-w-[120px] truncate">
                  {hoveredSegment.speaker}
                </span>
              </>
            )}
          </div>
        )}
      </div>

      {/* ElevenLabs-Style Responsive Transport Bar (flex prevents center/right collisions) */}
      <div className="h-14 px-3 sm:px-5 flex items-center justify-between gap-2 min-w-0 bg-white dark:bg-[#0c0a09]">
        {/* Left: Follow-line toggle & subtle status */}
        <div className="flex items-center gap-2 min-w-0 shrink">
          <button
            type="button"
            onClick={toggleAutoScroll}
            className={`p-1.5 rounded-lg transition-colors duration-150 cursor-pointer shrink-0 ${
              autoScroll
                ? "text-neutral-950 dark:text-white bg-neutral-100 dark:bg-neutral-800"
                : "text-neutral-400 hover:text-neutral-700 dark:hover:text-neutral-200 hover:bg-neutral-100/60 dark:hover:bg-neutral-900"
            }`}
            title={autoScroll ? "Follow active line: ON" : "Follow active line: OFF"}
          >
            <RiFocus3Line className="h-4 w-4" />
          </button>

          <div className="hidden xl:flex items-center gap-1.5 min-w-0">
            {isGenerating ? (
              <span className="text-[11px] text-neutral-500 flex items-center gap-1.5 font-mono truncate">
                <span className="w-1.5 h-1.5 rounded-full bg-amber-500 animate-pulse shrink-0" />
                <span className="truncate">
                  {accountUsed ? `@${accountUsed}` : "Kaggle GPU"}
                  {totalTakesCount > 0 ? ` · ${completedTakesCount}/${totalTakesCount}` : ""}
                </span>
              </span>
            ) : isGenerated ? (
              <span className="text-xs text-muted-foreground truncate max-w-[180px]">
                {chapterNumber ? `Ch. ${chapterNumber}` : ""}
                {chapterTitle ? ` · ${chapterTitle}` : ""}
              </span>
            ) : (
              <span className="text-xs text-muted-foreground/70 truncate">
                Ready to synthesize
              </span>
            )}
          </div>
        </div>

        {/* Center: Speed, Prev, Large Circular Ink Play/Generate, Next, Timecode */}
        <div className="flex items-center justify-center gap-1.5 sm:gap-2.5 shrink-0">
          {/* Speed Selector */}
          <button
            type="button"
            onClick={cyclePlaybackRate}
            className="px-1.5 py-0.5 rounded-md text-xs font-mono font-medium text-neutral-600 dark:text-neutral-400 hover:text-neutral-950 dark:hover:text-white hover:bg-neutral-100 dark:hover:bg-neutral-800 transition-colors cursor-pointer"
            title="Playback speed"
          >
            {playbackRate.toFixed(1)}x
          </button>

          {/* Previous Segment Button */}
          <button
            type="button"
            onClick={skipPrev}
            disabled={!isGenerated}
            className="p-1.5 rounded-lg text-neutral-500 hover:text-neutral-950 dark:text-neutral-400 dark:hover:text-white disabled:opacity-25 disabled:cursor-not-allowed transition-colors cursor-pointer"
            title="Previous segment (J)"
          >
            <RiSkipBackLine className="h-4 w-4" />
          </button>

          {/* Central Play / Generate Button */}
          {isGenerating ? (
            <div className="flex items-center gap-1.5">
              <div
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full bg-neutral-100 dark:bg-neutral-800 text-neutral-700 dark:text-neutral-300 text-xs font-medium cursor-wait"
                title="Synthesizing audio on Kaggle GPU..."
              >
                <RiLoader4Line className="h-3.5 w-3.5 animate-spin" />
                <span className="hidden sm:inline">Generating...</span>
              </div>
              {firstPlayableTake && (
                <button
                  type="button"
                  onClick={() => {
                    if (auditioningSegmentId) {
                      stopAudition();
                    } else {
                      auditionTake(firstPlayableTake.segment_id, firstPlayableTake.audio_url);
                    }
                  }}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full bg-emerald-600 hover:bg-emerald-700 active:scale-95 text-white text-xs font-semibold cursor-pointer shadow-2xs transition-[background-color,transform] duration-150"
                  title="Stream generated audio takes in real time while synthesis continues on Kaggle GPU"
                >
                  {auditioningSegmentId ? (
                    <>
                      <RiPauseFill className="h-3.5 w-3.5 fill-current animate-pulse" />
                      <span>Playing Live</span>
                    </>
                  ) : (
                    <>
                      <RiPlayFill className="h-3.5 w-3.5 fill-current" />
                      <span>Stream Live</span>
                    </>
                  )}
                </button>
              )}
              <button
                type="button"
                onClick={handleConfirmCancelGeneration}
                className="px-2 py-1 rounded-full text-[11px] font-medium text-neutral-500 hover:text-neutral-950 dark:hover:text-white hover:bg-neutral-100 dark:hover:bg-neutral-800 transition-colors cursor-pointer"
                title="Cancel and reset generation"
              >
                Cancel
              </button>
            </div>
          ) : !isGenerated ? (
            <button
              type="button"
              onClick={handleInitiateGeneration}
              className="inline-flex items-center gap-1.5 px-4 py-2 rounded-full bg-neutral-950 text-white dark:bg-white dark:text-neutral-950 text-xs font-medium hover:opacity-90 active:scale-[0.97] transition-[opacity,transform] duration-150 cursor-pointer shadow-xs"
              title="Synthesize chapter audio on Kaggle GPU"
            >
              <RiSparklingLine className="h-3.5 w-3.5" />
              <span>Generate</span>
            </button>
          ) : (
            <button
              type="button"
              onClick={togglePlayPause}
              className="w-10 h-10 rounded-full bg-neutral-950 text-white dark:bg-white dark:text-neutral-950 flex items-center justify-center hover:scale-[1.04] active:scale-95 transition-transform duration-150 shadow-xs cursor-pointer"
              title={isPlaying ? "Pause (Spacebar)" : "Play Master Audio (Spacebar)"}
            >
              {isPlaying ? (
                <RiPauseFill className="h-4.5 w-4.5 fill-current" />
              ) : (
                <RiPlayFill className="h-4.5 w-4.5 fill-current translate-x-[1px]" />
              )}
            </button>
          )}

          {/* Next Segment Button */}
          <button
            type="button"
            onClick={skipNext}
            disabled={!isGenerated}
            className="p-1.5 rounded-lg text-neutral-500 hover:text-neutral-950 dark:text-neutral-400 dark:hover:text-white disabled:opacity-25 disabled:cursor-not-allowed transition-colors cursor-pointer"
            title="Next segment (K)"
          >
            <RiSkipForwardLine className="h-4 w-4" />
          </button>

          {/* Elapsed & Total Duration Readout */}
          <div className="hidden sm:block text-xs font-mono text-neutral-600 dark:text-neutral-400 select-none ml-1 tabular-nums whitespace-nowrap shrink-0">
            <span>{isGenerated ? formatTime(currentDisplayTime) : "0:00"}</span>
            <span className="text-neutral-300 dark:text-neutral-600 mx-1">/</span>
            <span className="text-neutral-400">
              {isGenerated ? formatTime(duration) : "--:--"}
            </span>
          </div>
        </div>

        {/* Right: Telegram Drop & ElevenLabs-Style Volume Control */}
        <div className="flex items-center justify-end gap-1.5 sm:gap-2 relative shrink-0">
          {/* Telegram Status Bubble / Toast */}
          {telegramStatus && (
            <div className="absolute bottom-full mb-3 right-0 z-50 flex items-center gap-2 px-3 py-1.5 rounded-xl border border-neutral-200 dark:border-neutral-800 bg-white/95 dark:bg-[#121316]/95 backdrop-blur-md shadow-lg text-xs animate-in fade-in slide-in-from-bottom-1 whitespace-nowrap">
              {telegramStatus.type === "success" && (
                <span className="flex items-center gap-1.5 text-emerald-600 dark:text-emerald-400 font-medium">
                  <RiCheckLine className="h-4 w-4" />
                  <span>{telegramStatus.message}</span>
                </span>
              )}
              {telegramStatus.type === "unconfigured" && (
                <div className="flex items-center gap-2 text-amber-700 dark:text-amber-400">
                  <RiErrorWarningLine className="h-4 w-4 shrink-0" />
                  <span>{telegramStatus.message}</span>
                  <Link
                    to="/profile?tab=telegram"
                    className="inline-flex items-center gap-0.5 underline font-semibold hover:opacity-80 ml-1"
                  >
                    <span>Settings</span>
                    <RiExternalLinkLine className="h-3 w-3" />
                  </Link>
                </div>
              )}
              {telegramStatus.type === "error" && (
                <span className="flex items-center gap-1.5 text-red-600 dark:text-red-400 font-medium">
                  <RiErrorWarningLine className="h-4 w-4" />
                  <span>{telegramStatus.message}</span>
                </span>
              )}
              <button
                type="button"
                onClick={() => setTelegramStatus(null)}
                className="p-0.5 rounded text-neutral-400 hover:text-neutral-700 dark:hover:text-neutral-200 transition-colors cursor-pointer ml-1"
                title="Dismiss"
              >
                <RiCloseLine className="h-3.5 w-3.5" />
              </button>
            </div>
          )}

          {/* Audacity Multi-Track Stems Export Button */}
          {projectId && chapterId && (
            <button
              type="button"
              onClick={async () => {
                setIsExportingStems(true);
                try {
                  const fallback = `Chapter-${chapterNumber ?? 1}-Stems.zip`;
                  await downloadChapterAudacityStems(projectId, chapterId, fallback);
                  toast.success("Audacity stems exported! Unzip and open project.lof in Audacity.");
                } catch (err) {
                  toast.error(
                    err instanceof Error ? err.message : "Failed to export Audacity stems.",
                  );
                } finally {
                  setIsExportingStems(false);
                }
              }}
              disabled={isExportingStems}
              className="inline-flex items-center gap-1.5 p-1.5 xl:px-2.5 xl:py-1 rounded-full text-xs font-medium whitespace-nowrap transition-colors duration-150 cursor-pointer border shadow-2xs bg-white dark:bg-neutral-900 text-neutral-700 dark:text-neutral-300 border-neutral-200 dark:border-neutral-800 hover:border-violet-300 dark:hover:border-violet-700 hover:text-violet-600 dark:hover:text-violet-400 disabled:opacity-50 disabled:cursor-not-allowed"
              title="Export lossless 32-bit float multi-track stems + project.lof + labels.txt for Audacity"
            >
              {isExportingStems ? (
                <RiLoader4Line className="h-3.5 w-3.5 animate-spin text-violet-500 shrink-0" />
              ) : (
                <RiEqualizerLine className="h-3.5 w-3.5 text-violet-500 shrink-0" />
              )}
              <span className="hidden xl:inline">
                {isExportingStems ? "Exporting..." : "Stems"}
              </span>
            </button>
          )}

          {/* Telegram Drop Button */}
          {projectId && chapterId && (
            <button
              type="button"
              onClick={handleSendTelegram}
              disabled={isSendingTelegram}
              className={`inline-flex items-center gap-1.5 p-1.5 xl:px-2.5 xl:py-1 rounded-full text-xs font-medium whitespace-nowrap transition-colors duration-150 cursor-pointer border shadow-2xs ${
                telegramStatus?.type === "success"
                  ? "bg-emerald-50 dark:bg-emerald-950/40 text-emerald-700 dark:text-emerald-400 border-emerald-200 dark:border-emerald-800"
                  : "bg-white dark:bg-neutral-900 text-neutral-700 dark:text-neutral-300 border-neutral-200 dark:border-neutral-800 hover:border-sky-300 dark:hover:border-sky-700 hover:text-sky-600 dark:hover:text-sky-400"
              } disabled:opacity-50 disabled:cursor-not-allowed`}
              title="Deliver chapter audio directly to your Telegram"
            >
              {isSendingTelegram ? (
                <RiLoader4Line className="h-3.5 w-3.5 animate-spin text-sky-500 shrink-0" />
              ) : telegramStatus?.type === "success" ? (
                <RiCheckLine className="h-3.5 w-3.5 text-emerald-500 shrink-0" />
              ) : (
                <RiTelegram2Line className="h-3.5 w-3.5 text-sky-500 shrink-0" />
              )}
              <span className="hidden xl:inline">
                {isSendingTelegram ? "Sending..." : "Telegram"}
              </span>
            </button>
          )}

          <div className="h-4 w-px bg-neutral-200 dark:bg-neutral-800" />

          {/* Mute Button */}
          <button
            type="button"
            onClick={toggleMute}
            className="p-1 text-neutral-400 hover:text-neutral-700 dark:hover:text-neutral-200 transition-colors cursor-pointer"
            title={isMuted ? "Unmute" : "Mute"}
          >
            {isMuted || volume === 0 ? (
              <RiVolumeMuteLine className="h-4 w-4" />
            ) : (
              <RiVolumeUpLine className="h-4 w-4" />
            )}
          </button>

          {/* Volume Slider matching ElevenLabs screenshot: minus, track, plus */}
          <div className="hidden xl:flex items-center gap-1.5 w-24">
            <span className="text-[10px] text-neutral-400 select-none">−</span>
            <input
              type="range"
              min={0}
              max={1}
              step={0.05}
              value={isMuted ? 0 : volume}
              onChange={(e) => setVolume(parseFloat(e.target.value))}
              className="w-full h-1 bg-neutral-200 dark:bg-neutral-700 rounded-lg appearance-none cursor-pointer accent-neutral-900 dark:accent-neutral-100"
              title={`Volume: ${Math.round((isMuted ? 0 : volume) * 100)}%`}
            />
            <span className="text-[10px] text-neutral-400 select-none">+</span>
          </div>
        </div>
      </div>

      {pendingPreflight && (
        <ModelCacheModal
          open={modelCacheModalOpen}
          onOpenChange={setModelCacheModalOpen}
          modelId={pendingPreflight.model_id}
          modelName={pendingPreflight.model_name}
          sizeMb={pendingPreflight.size_mb}
          kaggleAccountUsername={pendingPreflight.kaggle_account_username}
          onConfirm={handleConfirmModelCache}
        />
      )}
    </div>
  );
}
