import { useEffect, useMemo, useRef, useState } from "react";
import useSWR from "swr";
import WaveSurfer from "wavesurfer.js";
import {
  RiArrowLeftLine,
  RiCheckLine,
  RiCloseLine,
  RiDownload2Line,
  RiEditLine,
  RiFileCopyLine,
  RiForward5Line,
  RiLoader4Line,
  RiPauseFill,
  RiPlayFill,
  RiReplay5Line,
  RiSearchLine,
  RiSparkling2Line,
  RiStopCircleLine,
} from "@remixicon/react";
import { toast } from "sonner";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import {
  cancelSttJob,
  downloadSttExport,
  fetchSttAudioArrayBuffer,
  getSttJob,
  polishSttJob,
  updateSttJob,
  type SttSegment,
} from "@/services/speech-to-text";
import { cn } from "@/lib/utils";

const PLAYBACK_RATES = [0.75, 1, 1.25, 1.5, 2];

function getWaveColors() {
  const isDark =
    typeof document !== "undefined" && document.documentElement.classList.contains("dark");
  return isDark
    ? {
        waveColor: "rgba(255, 255, 255, 0.28)",
        progressColor: "#ffffff",
        cursorColor: "rgba(255, 255, 255, 0.65)",
      }
    : {
        waveColor: "rgba(9, 9, 11, 0.22)",
        progressColor: "#09090b",
        cursorColor: "rgba(9, 9, 11, 0.55)",
      };
}

function formatClock(sec?: number | null): string {
  if (sec === null || sec === undefined || !Number.isFinite(sec)) return "00:00";
  const total = Math.max(0, Math.floor(sec));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h > 0) {
    return `${h.toString().padStart(2, "0")}:${m.toString().padStart(2, "0")}:${s
      .toString()
      .padStart(2, "0")}`;
  }
  return `${m.toString().padStart(2, "0")}:${s.toString().padStart(2, "0")}`;
}

function resolveSpeakerLabel(speakerId: string, speakerNames: Record<string, string>): string {
  const custom = speakerNames[speakerId]?.trim();
  if (custom) return custom;
  const m = /^SPEAKER_(\d+)$/i.exec(speakerId);
  if (m) return `Speaker ${Number(m[1]) + 1}`;
  return speakerId;
}

interface SttTranscriptEditorProps {
  jobId: string;
  onBack: () => void;
  onJobUpdated?: () => void;
}

export function SttTranscriptEditor({
  jobId,
  onBack,
  onJobUpdated,
}: SttTranscriptEditorProps) {
  const {
    data: job,
    isLoading,
    mutate,
  } = useSWR(["stt-job", jobId], () => getSttJob(jobId), {
    refreshInterval: (latest) =>
      latest && (latest.status === "running" || latest.status === "queued") ? 2500 : 0,
  });

  // Title editing
  const [editingTitle, setEditingTitle] = useState(false);
  const [titleDraft, setTitleDraft] = useState("");

  // Search & speaker filter
  const [searchQuery, setSearchQuery] = useState("");
  const [speakerFilter, setSpeakerFilter] = useState<string | null>(null);

  // Speaker rename state
  const [renamingSpeaker, setRenamingSpeaker] = useState<string | null>(null);
  const [speakerDraft, setSpeakerDraft] = useState("");

  // Inline segment edit state
  const [editingSegId, setEditingSegId] = useState<string | null>(null);
  const [segTextDraft, setSegTextDraft] = useState("");
  const [savingEdit, setSavingEdit] = useState(false);

  // Polish & Cancel states
  const [polishing, setPolishing] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [copied, setCopied] = useState(false);

  // WaveSurfer.js docked player state
  const waveContainerRef = useRef<HTMLDivElement | null>(null);
  const wsRef = useRef<WaveSurfer | null>(null);
  const blobUrlRef = useRef<string | null>(null);
  const [audioLoading, setAudioLoading] = useState(true);
  const [audioError, setAudioError] = useState(false);
  const [isPlaying, setIsPlaying] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [playbackRate, setPlaybackRate] = useState(1);

  const segments: SttSegment[] = useMemo(() => job?.segments ?? [], [job?.segments]);
  const speakerNames = useMemo(() => job?.speaker_names ?? {}, [job?.speaker_names]);

  const speakers = useMemo(() => {
    const seen = new Set<string>();
    for (const s of segments) {
      seen.add(s.speaker || "SPEAKER_00");
    }
    return Array.from(seen);
  }, [segments]);

  const filteredSegments = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return segments.filter((s) => {
      if (speakerFilter && s.speaker !== speakerFilter) return false;
      if (!q) return true;
      return s.text.toLowerCase().includes(q);
    });
  }, [segments, searchQuery, speakerFilter]);

  // Mount WaveSurfer.js thin-bar player once job is complete
  useEffect(() => {
    const container = waveContainerRef.current;
    if (!container || !job || job.status !== "complete") return;

    let cancelled = false;
    setAudioLoading(true);
    setAudioError(false);
    setIsPlaying(false);
    setCurrentTime(0);

    const colors = getWaveColors();
    const ws = WaveSurfer.create({
      container,
      height: 36,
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
      setAudioLoading(false);
      if (dur && Number.isFinite(dur)) setDuration(dur);
    });
    ws.on("play", () => {
      if (!cancelled) setIsPlaying(true);
    });
    ws.on("pause", () => {
      if (!cancelled) setIsPlaying(false);
    });
    ws.on("finish", () => {
      if (!cancelled) setIsPlaying(false);
    });
    ws.on("timeupdate", (t) => {
      if (!cancelled) setCurrentTime(t);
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

    fetchSttAudioArrayBuffer(job.job_id)
      .then((buf) => {
        if (cancelled) return;
        const blob = new Blob([buf]);
        const url = URL.createObjectURL(blob);
        blobUrlRef.current = url;
        void ws.load(url);
      })
      .catch(() => {
        if (!cancelled) {
          setAudioLoading(false);
          setAudioError(true);
        }
      });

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
  }, [job?.job_id, job?.status]);

  const seekToSeconds = (sec: number, autoPlay = true) => {
    const ws = wsRef.current;
    if (!ws) return;
    const clamped = Math.max(0, Math.min(duration || 999999, sec));
    ws.setTime(clamped);
    setCurrentTime(clamped);
    if (autoPlay && !ws.isPlaying()) {
      void ws.play();
    }
  };

  const togglePlay = () => {
    const ws = wsRef.current;
    if (!ws) return;
    void ws.playPause();
  };

  const cycleSpeed = () => {
    const idx = PLAYBACK_RATES.indexOf(playbackRate);
    const next = PLAYBACK_RATES[(idx + 1) % PLAYBACK_RATES.length];
    setPlaybackRate(next);
    wsRef.current?.setPlaybackRate(next, true);
  };

  const handleSaveTitle = async () => {
    if (!job) return;
    const trimmed = titleDraft.trim();
    setEditingTitle(false);
    if (!trimmed || trimmed === job.title) return;
    try {
      const updated = await updateSttJob(job.job_id, { title: trimmed });
      await mutate(updated, false);
      onJobUpdated?.();
    } catch {
      toast.error("Failed to rename transcript.");
    }
  };

  const handleSaveSpeakerRename = async (speakerId: string) => {
    if (!job) return;
    const trimmed = speakerDraft.trim();
    setRenamingSpeaker(null);
    if (!trimmed) return;
    const nextMap = { ...speakerNames, [speakerId]: trimmed };
    try {
      const updated = await updateSttJob(job.job_id, { speaker_names: nextMap });
      await mutate(updated, false);
      toast.success(`Renamed speaker to ${trimmed}`);
    } catch {
      toast.error("Failed to rename speaker.");
    }
  };

  const handleSaveSegmentText = async (segId: string) => {
    if (!job) return;
    const trimmed = segTextDraft.trim();
    if (!trimmed) return;
    setSavingEdit(true);
    try {
      const nextSegments = segments.map((s) => (s.id === segId ? { ...s, text: trimmed } : s));
      const updated = await updateSttJob(job.job_id, { segments: nextSegments });
      await mutate(updated, false);
      setEditingSegId(null);
      toast.success("Transcript edit saved.");
    } catch {
      toast.error("Failed to save edit.");
    } finally {
      setSavingEdit(false);
    }
  };

  const handlePolish = async () => {
    if (!job) return;
    setPolishing(true);
    try {
      const updated = await polishSttJob(job.job_id);
      await mutate(updated, false);
      toast.success("Transcript polished with LLM.");
    } catch {
      toast.error("Failed to polish transcript.");
    } finally {
      setPolishing(false);
    }
  };

  const handleCancel = async () => {
    if (!job) return;
    setCancelling(true);
    try {
      const updated = await cancelSttJob(job.job_id);
      await mutate(updated, false);
      onJobUpdated?.();
      toast.info("Transcription cancelled and Colab GPU released.");
    } catch {
      toast.error("Failed to cancel transcription.");
    } finally {
      setCancelling(false);
    }
  };

  const handleCopyFullText = async () => {
    if (!job) return;
    const lines = segments.map(
      (s) =>
        `[${formatClock(s.start)}] ${resolveSpeakerLabel(s.speaker, speakerNames)}: ${s.text}`,
    );
    await navigator.clipboard.writeText(lines.join("\n\n") || job.full_text);
    setCopied(true);
    toast.success("Transcript copied to clipboard.");
    window.setTimeout(() => setCopied(false), 1800);
  };

  const handleExport = async (fmt: "txt" | "srt" | "vtt" | "json") => {
    if (!job) return;
    try {
      await downloadSttExport(job.job_id, fmt, job.title);
      toast.success(`Exported .${fmt}`);
    } catch {
      toast.error(`Failed to export .${fmt}`);
    }
  };

  if (isLoading && !job) {
    return (
      <div className="py-20 text-center text-xs text-muted-foreground">
        Loading transcript...
      </div>
    );
  }

  if (!job) {
    return (
      <div className="py-20 text-center space-y-3">
        <p className="text-sm text-muted-foreground">Transcript not found.</p>
        <Button variant="outline" size="sm" onClick={onBack}>
          Back to Speech to Text
        </Button>
      </div>
    );
  }

  const isRunning = job.status === "running" || job.status === "queued";

  return (
    <div className="flex flex-col min-h-[calc(100vh-4rem)]">
      {/* Main Editorial Transcript Canvas */}
      <div className="flex-1 w-full max-w-4xl mx-auto px-5 sm:px-8 pt-6 pb-36 space-y-6">
        {/* Top Action Bar */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border/50 pb-4">
          <div className="flex items-center gap-3 min-w-0 flex-1">
            <Button
              variant="ghost"
              size="icon"
              onClick={onBack}
              className="size-8 shrink-0"
              aria-label="Back to transcripts"
            >
              <RiArrowLeftLine className="size-4" />
            </Button>

            <div className="min-w-0 flex-1">
              {editingTitle ? (
                <Input
                  value={titleDraft}
                  onChange={(e) => setTitleDraft(e.target.value)}
                  onBlur={() => void handleSaveTitle()}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") void handleSaveTitle();
                    if (e.key === "Escape") setEditingTitle(false);
                  }}
                  autoFocus
                  className="h-8 text-base font-medium max-w-md"
                />
              ) : (
                <button
                  type="button"
                  onClick={() => {
                    setTitleDraft(job.title);
                    setEditingTitle(true);
                  }}
                  className="group inline-flex items-center gap-1.5 text-left max-w-full cursor-pointer"
                >
                  <h1 className="font-display text-xl font-medium tracking-tight text-foreground truncate">
                    {job.title}
                  </h1>
                  <RiEditLine className="size-3.5 text-muted-foreground opacity-0 group-hover:opacity-100 transition-opacity shrink-0" />
                </button>
              )}

              <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground mt-0.5">
                <span>{job.model_name || job.model_id}</span>
                {job.detected_language && (
                  <>
                    <span>·</span>
                    <span className="uppercase">{job.detected_language}</span>
                  </>
                )}
                {job.duration_seconds ? (
                  <>
                    <span>·</span>
                    <span className="font-mono">{formatClock(job.duration_seconds)}</span>
                  </>
                ) : null}
                {speakers.length > 0 && (
                  <>
                    <span>·</span>
                    <span>
                      {speakers.length} {speakers.length === 1 ? "speaker" : "speakers"}
                    </span>
                  </>
                )}
              </div>
            </div>
          </div>

          {/* Right Toolbar */}
          {job.status === "complete" && (
            <div className="flex items-center gap-2 shrink-0">
              <Button
                variant="outline"
                size="sm"
                onClick={handlePolish}
                disabled={polishing}
                className="h-8 text-xs gap-1.5"
              >
                {polishing ? (
                  <RiLoader4Line className="size-3.5 animate-spin" />
                ) : (
                  <RiSparkling2Line className="size-3.5" />
                )}
                Polish
              </Button>

              <Button
                variant="outline"
                size="sm"
                onClick={handleCopyFullText}
                className="h-8 text-xs gap-1.5"
              >
                {copied ? (
                  <RiCheckLine className="size-3.5" />
                ) : (
                  <RiFileCopyLine className="size-3.5" />
                )}
                Copy
              </Button>

              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button size="sm" className="h-8 text-xs gap-1.5">
                    <RiDownload2Line className="size-3.5" />
                    Export
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end" className="w-44">
                  <DropdownMenuItem onClick={() => void handleExport("txt")} className="text-xs">
                    Plain Text (.txt)
                  </DropdownMenuItem>
                  <DropdownMenuItem onClick={() => void handleExport("srt")} className="text-xs">
                    SubRip Subtitles (.srt)
                  </DropdownMenuItem>
                  <DropdownMenuItem onClick={() => void handleExport("vtt")} className="text-xs">
                    WebVTT Captions (.vtt)
                  </DropdownMenuItem>
                  <DropdownMenuItem onClick={() => void handleExport("json")} className="text-xs">
                    Word-Level JSON (.json)
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            </div>
          )}
        </div>

        {/* Running State */}
        {isRunning && (
          <div className="rounded-2xl border border-border/60 bg-card/40 p-8 text-center space-y-4">
            <RiLoader4Line className="size-6 mx-auto animate-spin text-foreground" />
            <div className="space-y-1">
              <p className="text-sm font-medium text-foreground">
                {job.stage || "Transcribing audio on Google Colab GPU..."}
              </p>
              <p className="text-xs text-muted-foreground">
                Safe to leave or refresh — your transcript is saved automatically when ready.
              </p>
            </div>
            <Button
              variant="outline"
              size="sm"
              onClick={handleCancel}
              disabled={cancelling}
              className="h-8 text-xs gap-1.5"
            >
              <RiStopCircleLine className="size-3.5" />
              {cancelling ? "Cancelling..." : "Cancel & Release GPU"}
            </Button>
          </div>
        )}

        {/* Failed State */}
        {job.status === "failed" && (
          <div className="rounded-2xl border border-destructive/40 bg-destructive/5 p-6 space-y-2">
            <p className="text-sm font-medium text-destructive">Transcription failed</p>
            <p className="text-xs text-muted-foreground break-words">
              {job.error || "An unexpected error occurred on the Colab GPU worker."}
            </p>
          </div>
        )}

        {/* Completed Transcript Editor */}
        {job.status === "complete" && (
          <>
            {/* Speaker Chips (click to filter, pencil to rename) + Search */}
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex flex-wrap items-center gap-2">
                {speakers.length > 1 && (
                  <button
                    type="button"
                    onClick={() => setSpeakerFilter(null)}
                    className={cn(
                      "h-7 px-2.5 rounded-full text-xs border transition-colors cursor-pointer",
                      speakerFilter === null
                        ? "border-foreground bg-foreground text-background"
                        : "border-border/60 text-muted-foreground hover:text-foreground",
                    )}
                  >
                    All
                  </button>
                )}

                {speakers.map((spk) => {
                  const label = resolveSpeakerLabel(spk, speakerNames);
                  const isRenaming = renamingSpeaker === spk;
                  return isRenaming ? (
                    <div key={spk} className="inline-flex items-center gap-1">
                      <Input
                        value={speakerDraft}
                        onChange={(e) => setSpeakerDraft(e.target.value)}
                        onBlur={() => void handleSaveSpeakerRename(spk)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") void handleSaveSpeakerRename(spk);
                          if (e.key === "Escape") setRenamingSpeaker(null);
                        }}
                        autoFocus
                        className="h-7 w-32 text-xs px-2"
                      />
                    </div>
                  ) : (
                    <div
                      key={spk}
                      className={cn(
                        "inline-flex items-center gap-1.5 h-7 pl-1 pr-2 rounded-full border text-xs transition-colors",
                        speakerFilter === spk
                          ? "border-foreground bg-muted text-foreground"
                          : "border-border/60 bg-background/60 text-foreground/85 hover:border-foreground/40",
                      )}
                    >
                      <button
                        type="button"
                        onClick={() =>
                          setSpeakerFilter((prev) => (prev === spk ? null : spk))
                        }
                        className="inline-flex items-center gap-1.5 cursor-pointer"
                      >
                        <Avatar className="size-5">
                          <AvatarFallback seed={`${job.job_id}-${spk}`} />
                        </Avatar>
                        <span>{label}</span>
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setSpeakerDraft(label);
                          setRenamingSpeaker(spk);
                        }}
                        className="text-muted-foreground hover:text-foreground p-0.5 cursor-pointer"
                        title={`Rename ${label}`}
                      >
                        <RiEditLine className="size-3" />
                      </button>
                    </div>
                  );
                })}
              </div>

              <div className="relative w-full sm:w-56">
                <RiSearchLine className="size-3.5 text-muted-foreground absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
                <Input
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Search transcript..."
                  className="h-8 pl-8 text-xs bg-background"
                />
              </div>
            </div>

            {/* Speaker-Grouped Transcript Blocks */}
            <div className="space-y-5">
              {filteredSegments.length === 0 ? (
                <p className="text-xs text-muted-foreground py-8 text-center">
                  No matching segments found.
                </p>
              ) : (
                filteredSegments.map((seg) => {
                  const isActiveSeg = currentTime >= seg.start && currentTime <= seg.end;
                  const isEditing = editingSegId === seg.id;
                  const speakerLabel = resolveSpeakerLabel(seg.speaker, speakerNames);

                  return (
                    <div
                      key={seg.id}
                      className={cn(
                        "group rounded-xl px-4 py-3 transition-colors border",
                        isActiveSeg
                          ? "border-border bg-muted/35"
                          : "border-transparent hover:bg-muted/20",
                      )}
                    >
                      {/* Segment Header */}
                      <div className="flex items-center justify-between gap-2 mb-1.5">
                        <div className="flex items-center gap-2">
                          <Avatar className="size-5">
                            <AvatarFallback seed={`${job.job_id}-${seg.speaker}`} />
                          </Avatar>
                          <button
                            type="button"
                            onClick={() => {
                              setSpeakerDraft(speakerLabel);
                              setRenamingSpeaker(seg.speaker);
                            }}
                            className="text-xs font-medium text-foreground hover:underline cursor-pointer"
                            title="Click to rename speaker"
                          >
                            {speakerLabel}
                          </button>
                          <button
                            type="button"
                            onClick={() => seekToSeconds(seg.start)}
                            className="text-[11px] font-mono text-muted-foreground hover:text-foreground cursor-pointer"
                          >
                            {formatClock(seg.start)}
                          </button>
                        </div>

                        {!isEditing && (
                          <button
                            type="button"
                            onClick={() => {
                              setEditingSegId(seg.id);
                              setSegTextDraft(seg.text);
                            }}
                            className="opacity-0 group-hover:opacity-100 text-muted-foreground hover:text-foreground p-1 rounded transition-opacity cursor-pointer"
                            title="Edit segment"
                          >
                            <RiEditLine className="size-3.5" />
                          </button>
                        )}
                      </div>

                      {/* Segment Body: Inline Editor OR Clickable Word-Sync Karaoke */}
                      {isEditing ? (
                        <div className="space-y-2 pl-7">
                          <textarea
                            value={segTextDraft}
                            onChange={(e) => setSegTextDraft(e.target.value)}
                            rows={3}
                            className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-1 focus:ring-ring"
                          />
                          <div className="flex items-center gap-2">
                            <Button
                              size="sm"
                              onClick={() => void handleSaveSegmentText(seg.id)}
                              disabled={savingEdit}
                              className="h-7 text-xs px-3"
                            >
                              {savingEdit ? "Saving..." : "Save"}
                            </Button>
                            <Button
                              variant="ghost"
                              size="sm"
                              onClick={() => setEditingSegId(null)}
                              className="h-7 text-xs px-2.5"
                            >
                              <RiCloseLine className="size-3.5 mr-1" />
                              Cancel
                            </Button>
                          </div>
                        </div>
                      ) : (
                        <p className="pl-7 text-[15px] leading-relaxed text-foreground/90">
                          {seg.words && seg.words.length > 0 ? (
                            seg.words.map((w, idx) => {
                              const isActiveWord =
                                isPlaying && currentTime >= w.start && currentTime <= w.end;
                              return (
                                <span key={`${seg.id}-w-${idx}`}>
                                  <span
                                    onClick={() => seekToSeconds(w.start)}
                                    className={cn(
                                      "rounded px-0.5 py-0.5 cursor-pointer transition-colors hover:bg-muted",
                                      isActiveWord &&
                                        "bg-foreground text-background font-medium",
                                    )}
                                  >
                                    {w.word}
                                  </span>{" "}
                                </span>
                              );
                            })
                          ) : (
                            <span
                              onClick={() => seekToSeconds(seg.start)}
                              className="cursor-pointer"
                            >
                              {seg.text}
                            </span>
                          )}
                        </p>
                      )}
                    </div>
                  );
                })
              )}
            </div>
          </>
        )}
      </div>

      {/* Docked Bottom WaveSurfer.js Thin-Bar Player */}
      {job.status === "complete" && (
        <div className="fixed bottom-0 inset-x-0 z-30 border-t border-border/60 bg-background/95 backdrop-blur-md">
          <div className="max-w-4xl mx-auto px-5 sm:px-8 py-3 flex items-center gap-3 sm:gap-4">
            <div className="flex items-center gap-1 shrink-0">
              <button
                type="button"
                onClick={() => seekToSeconds(currentTime - 5, isPlaying)}
                className="p-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted transition-colors cursor-pointer"
                title="Back 5s"
              >
                <RiReplay5Line className="size-4" />
              </button>

              <button
                type="button"
                onClick={togglePlay}
                disabled={audioLoading || audioError}
                className="size-9 rounded-full bg-foreground text-background flex items-center justify-center hover:opacity-90 disabled:opacity-40 transition-opacity cursor-pointer"
                aria-label={isPlaying ? "Pause" : "Play"}
              >
                {audioLoading ? (
                  <RiLoader4Line className="size-4 animate-spin" />
                ) : isPlaying ? (
                  <RiPauseFill className="size-4" />
                ) : (
                  <RiPlayFill className="size-4 ml-0.5" />
                )}
              </button>

              <button
                type="button"
                onClick={() => seekToSeconds(currentTime + 5, isPlaying)}
                className="p-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted transition-colors cursor-pointer"
                title="Forward 5s"
              >
                <RiForward5Line className="size-4" />
              </button>
            </div>

            <span className="text-[11px] font-mono text-muted-foreground w-10 text-right shrink-0">
              {formatClock(currentTime)}
            </span>

            <div className="flex-1 min-w-0">
              {audioError ? (
                <p className="text-xs text-muted-foreground text-center">
                  Audio preview unavailable
                </p>
              ) : (
                <div ref={waveContainerRef} className="w-full" />
              )}
            </div>

            <span className="text-[11px] font-mono text-muted-foreground w-10 shrink-0">
              {formatClock(duration || job.duration_seconds)}
            </span>

            <button
              type="button"
              onClick={cycleSpeed}
              className="h-7 px-2 rounded-md border border-border/60 text-[11px] font-mono text-foreground hover:bg-muted transition-colors shrink-0 cursor-pointer"
              title="Playback speed"
            >
              {playbackRate}x
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
