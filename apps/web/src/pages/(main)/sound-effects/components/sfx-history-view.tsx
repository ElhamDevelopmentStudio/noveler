import { useEffect, useState } from "react";
import {
  RiArrowUpLine,
  RiInfinityLine,
  RiLoader4Line,
  RiSparklingLine,
  RiStarFill,
  RiStarLine,
} from "@remixicon/react";
import { toast } from "sonner";
import { publishSFXDraft, toggleSFXFavorite } from "@/services/sfx";
import {
  cancelStandaloneSfxJob,
  fetchStandaloneSfxVariationArrayBuffer,
  getStandaloneSfxJob,
  type StandaloneSfxJob,
} from "@/services/sfx-creation";
import type { SfxComposerSeed } from "./sfx-floating-composer";
import { SfxWaveform } from "./sfx-waveform";
import { cn } from "@/lib/utils";

interface SfxHistoryViewProps {
  jobs: StandaloneSfxJob[];
  onJobsChanged: () => void;
  onLibraryChanged: () => void;
  onUsePrompt: (seed: SfxComposerSeed) => void;
}

function formatRelativeTime(iso?: string | null): string {
  if (!iso) return "";
  const diffSec = Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 1000));
  if (diffSec < 60) return "just now";
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)}m ago`;
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)}h ago`;
  return `${Math.floor(diffSec / 86400)}d ago`;
}

export function SfxHistoryView({
  jobs,
  onJobsChanged,
  onLibraryChanged,
  onUsePrompt,
}: SfxHistoryViewProps) {
  const [activePlayKey, setActivePlayKey] = useState<string | null>(null);
  const [favMap, setFavMap] = useState<Record<string, boolean>>({});
  const [bankedMap, setBankedMap] = useState<Record<string, boolean>>({});
  const [cancellingId, setCancellingId] = useState<string | null>(null);

  // Poll any active running jobs every 4s
  const hasRunning = jobs.some((j) => j.status === "running" || j.status === "queued");
  useEffect(() => {
    if (!hasRunning) return;
    const timer = window.setInterval(async () => {
      const running = jobs.filter((j) => j.status === "running" || j.status === "queued");
      let anyFinished = false;
      await Promise.all(
        running.map(async (j) => {
          try {
            const fresh = await getStandaloneSfxJob(j.job_id);
            if (fresh.status === "complete" || fresh.status === "failed") {
              anyFinished = true;
            }
          } catch {
            // ignore transient poll error
          }
        }),
      );
      onJobsChanged();
      if (anyFinished) onLibraryChanged();
    }, 4000);
    return () => window.clearInterval(timer);
  }, [hasRunning, jobs, onJobsChanged, onLibraryChanged]);

  const handleCancel = async (jobId: string) => {
    setCancellingId(jobId);
    try {
      await cancelStandaloneSfxJob(jobId);
      toast.info("Generation cancelled and Colab GPU released.");
      onJobsChanged();
      onLibraryChanged();
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to cancel job.");
    } finally {
      setCancellingId(null);
    }
  };

  const handleToggleFav = async (draftSfxId?: string | null) => {
    if (!draftSfxId) return;
    try {
      const updated = await toggleSFXFavorite(draftSfxId);
      setFavMap((prev) => ({ ...prev, [draftSfxId]: Boolean(updated.is_favorite) }));
      onLibraryChanged();
      toast.success(updated.is_favorite ? "Added to Favorites" : "Removed from Favorites");
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to update favorite.");
    }
  };

  const handlePromoteToBank = async (draftSfxId?: string | null) => {
    if (!draftSfxId) return;
    try {
      await publishSFXDraft(draftSfxId);
      setBankedMap((prev) => ({ ...prev, [draftSfxId]: true }));
      onLibraryChanged();
      toast.success("Moved to Sound Bank");
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to move to Sound Bank.");
    }
  };

  if (jobs.length === 0) {
    return (
      <div className="rounded-xl border border-dashed border-border/60 py-16 px-6 text-center space-y-2">
        <p className="text-sm font-medium text-foreground/85">No generations yet</p>
        <p className="text-xs text-muted-foreground max-w-md mx-auto">
          Describe any sound effect in the composer below to generate 3 takes with automatic
          draft saving.
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {jobs.map((job) => {
        const isRunning = job.status === "running" || job.status === "queued";
        return (
          <div
            key={job.job_id}
            className="rounded-xl border border-border/60 bg-muted/[0.1] overflow-hidden"
          >
            {/* Prompt Header Bar (ElevenLabs History pattern) */}
            <div className="px-4 py-3 border-b border-border/45 flex items-center justify-between gap-4">
              <div className="min-w-0 space-y-0.5">
                <div className="flex items-center gap-2 flex-wrap">
                  <span className="text-xs font-medium text-foreground truncate max-w-xl">
                    {job.original_prompt || job.prompt}
                  </span>
                  {job.looping && (
                    <span className="inline-flex items-center gap-1 text-[10px] font-mono text-muted-foreground">
                      <RiInfinityLine className="h-3 w-3" />
                      Loop
                    </span>
                  )}
                </div>
                <div className="text-[11px] text-muted-foreground flex items-center gap-2">
                  <span>{job.model_name || job.model_id}</span>
                  <span>·</span>
                  <span>{formatRelativeTime(job.created_at)}</span>
                  {job.auto_drafted && (
                    <>
                      <span>·</span>
                      <span className="text-emerald-400/90">Auto-saved to Drafts</span>
                    </>
                  )}
                </div>
              </div>

              <div className="flex items-center gap-2 shrink-0">
                {isRunning ? (
                  <>
                    <span className="text-[11px] text-muted-foreground hidden sm:inline">
                      {job.stage || "Generating on Colab..."}
                    </span>
                    <RiLoader4Line className="h-3.5 w-3.5 animate-spin text-muted-foreground" />
                    <button
                      type="button"
                      disabled={cancellingId === job.job_id}
                      onClick={() => void handleCancel(job.job_id)}
                      className="h-7 px-2.5 rounded-md border border-border/70 text-[11px] text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors cursor-pointer"
                    >
                      Cancel
                    </button>
                  </>
                ) : (
                  <button
                    type="button"
                    onClick={() =>
                      onUsePrompt({
                        prompt: job.prompt,
                        looping: job.looping,
                        durationAuto: job.duration_auto,
                        durationSeconds: job.duration_seconds,
                        promptInfluence: job.prompt_influence,
                        modelId: job.model_id,
                        category: job.category === "atmosphere" ? "atmosphere" : "foley",
                      })
                    }
                    className="inline-flex items-center gap-1 text-[11px] text-muted-foreground hover:text-foreground transition-colors cursor-pointer"
                  >
                    <RiSparklingLine className="h-3 w-3" />
                    <span>Use prompt</span>
                  </button>
                )}
              </div>
            </div>

            {job.status === "failed" && job.error && job.variations.length === 0 && (
              <div className="px-4 py-3 text-xs text-rose-400/90">{job.error}</div>
            )}

            {/* 3 WaveSurfer.js Takes */}
            {job.variations.length > 0 && (
              <div className="divide-y divide-border/35">
                {job.variations.map((v) => {
                  const playKey = `${job.job_id}:${v.index}`;
                  const isFav = v.draft_sfx_id
                    ? (favMap[v.draft_sfx_id] ?? Boolean(v.is_favorite))
                    : false;
                  const isBanked = v.draft_sfx_id ? Boolean(bankedMap[v.draft_sfx_id]) : false;

                  return (
                    <div
                      key={playKey}
                      className="flex items-center gap-3 px-4 py-2.5 hover:bg-muted/[0.18] transition-colors"
                    >
                      <SfxWaveform
                        cacheKey={`sfx-job:${playKey}`}
                        fetchAudio={() =>
                          fetchStandaloneSfxVariationArrayBuffer(job.job_id, v.index)
                        }
                        label={`#${v.index + 1}`}
                        durationSeconds={v.duration_seconds}
                        isLooping={Boolean(v.is_looping ?? job.looping)}
                        isActive={activePlayKey === playKey}
                        onActivate={() => setActivePlayKey(playKey)}
                        downloadFilename={`sfx_${job.job_id}_take_${v.index + 1}`}
                      />

                      {v.draft_sfx_id && (
                        <div className="flex items-center gap-1 shrink-0">
                          <button
                            type="button"
                            disabled={isBanked}
                            onClick={() => void handlePromoteToBank(v.draft_sfx_id)}
                            title={isBanked ? "In Sound Bank" : "Add to Sound Bank"}
                            className={cn(
                              "h-7 px-2.5 rounded-md border text-[11px] font-medium transition-colors cursor-pointer inline-flex items-center gap-1",
                              isBanked
                                ? "border-emerald-500/30 text-emerald-400/90 bg-emerald-500/10 cursor-default"
                                : "border-border/70 text-foreground/85 hover:bg-muted",
                            )}
                          >
                            <RiArrowUpLine className="h-3 w-3" />
                            <span>{isBanked ? "In Bank" : "Bank"}</span>
                          </button>

                          <button
                            type="button"
                            onClick={() => void handleToggleFav(v.draft_sfx_id)}
                            title={isFav ? "Remove from Favorites" : "Add to Favorites"}
                            className={cn(
                              "h-7 w-7 rounded-md flex items-center justify-center transition-colors cursor-pointer",
                              isFav
                                ? "text-amber-400 hover:bg-muted/60"
                                : "text-muted-foreground/50 hover:text-amber-400 hover:bg-muted/60",
                            )}
                          >
                            {isFav ? (
                              <RiStarFill className="h-3.5 w-3.5" />
                            ) : (
                              <RiStarLine className="h-3.5 w-3.5" />
                            )}
                          </button>
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
