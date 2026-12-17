import { useEffect, useState, useCallback } from "react";
import {
  RiCheckboxCircleLine,
  RiDeleteBinLine,
  RiDownload2Line,
  RiErrorWarningLine,
  RiLoader4Line,
  RiPlayCircleLine,
  RiRefreshLine,
} from "@remixicon/react";
import { toast } from "sonner";
import type {
  CreatePackagingJobRequest,
  PackagingJob,
} from "@novelova/shared-types";
import { Button } from "@/components/ui/button";
import {
  createPackagingJob,
  deletePackagingJob,
  downloadPackagingVolume,
  listPackagingJobs,
  resumePackagingJob,
} from "@/services/projects";

interface PackagingJobsPanelProps {
  projectId: string;
  mode: "all_synthesized" | "selected" | "range";
  selectedChapterIds: string[];
  rangeStart: number;
  rangeEnd: number;
  hasReadyAudio: boolean;
  open: boolean;
}

function formatDurationMs(ms: number): string {
  const totalSec = Math.max(0, Math.round(ms / 1000));
  const hrs = Math.floor(totalSec / 3600);
  const mins = Math.floor((totalSec % 3600) / 60);
  const secs = totalSec % 60;
  if (hrs > 0) return `${hrs}h ${mins}m`;
  if (mins > 0) return `${mins}m ${secs}s`;
  return `${secs}s`;
}

function formatBytes(bytes: number): string {
  if (!bytes) return "0 MB";
  const mb = bytes / (1024 * 1024);
  if (mb >= 1024) return `${(mb / 1024).toFixed(2)} GB`;
  return `${mb.toFixed(1)} MB`;
}

export function PackagingJobsPanel({
  projectId,
  mode,
  selectedChapterIds,
  rangeStart,
  rangeEnd,
  hasReadyAudio,
  open,
}: PackagingJobsPanelProps) {
  const [format, setFormat] = useState<"m4b" | "mp3_zip" | "epub3_readalong">("m4b");
  const [splitStrategy, setSplitStrategy] = useState<"single" | "chapter_count" | "max_duration">(
    "max_duration",
  );
  const [chaptersPerVolume, setChaptersPerVolume] = useState<number>(50);
  const [maxDurationHours, setMaxDurationHours] = useState<number>(10);
  const [aacBitrate, setAacBitrate] = useState<"64k" | "96k" | "128k">("96k");
  const [jobs, setJobs] = useState<PackagingJob[]>([]);
  const [isStarting, setIsStarting] = useState(false);
  const [downloadingVolId, setDownloadingVolId] = useState<string | null>(null);

  const refreshJobs = useCallback(async () => {
    try {
      const res = await listPackagingJobs(projectId);
      setJobs(res.jobs || []);
    } catch {
      // ignore transient poll errors
    }
  }, [projectId]);

  useEffect(() => {
    if (!open || !projectId) return;
    refreshJobs();
  }, [open, projectId, refreshJobs]);

  const hasActiveJob = jobs.some((j) => j.status === "pending" || j.status === "running");

  useEffect(() => {
    if (!open || !hasActiveJob) return;
    const timer = window.setInterval(refreshJobs, 2500);
    return () => window.clearInterval(timer);
  }, [open, hasActiveJob, refreshJobs]);

  const handleStartAsyncExport = async () => {
    setIsStarting(true);
    try {
      const payload: CreatePackagingJobRequest = {
        mode,
        format,
        split_strategy: splitStrategy,
        aac_bitrate: aacBitrate,
        chapters_per_volume: splitStrategy === "chapter_count" ? chaptersPerVolume : null,
        max_duration_minutes:
          splitStrategy === "max_duration" ? Math.max(15, Math.round(maxDurationHours * 60)) : null,
        chapter_ids: mode === "selected" ? selectedChapterIds : undefined,
        range_start: mode === "range" ? rangeStart : undefined,
        range_end: mode === "range" ? rangeEnd : undefined,
      };
      const job = await createPackagingJob(projectId, payload);
      setJobs((prev) => [job, ...prev]);
      toast.success(`Started async ${format.toUpperCase()} export (${job.total_volumes} volume(s)).`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to start packaging job.");
    } finally {
      setIsStarting(false);
    }
  };

  const handleResume = async (jobId: string) => {
    try {
      const updated = await resumePackagingJob(projectId, jobId);
      setJobs((prev) => prev.map((j) => (j.id === jobId ? updated : j)));
      toast.success("Resuming packaging job...");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to resume job.");
    }
  };

  const handleDelete = async (jobId: string) => {
    try {
      await deletePackagingJob(projectId, jobId);
      setJobs((prev) => prev.filter((j) => j.id !== jobId));
      toast.success("Packaging job deleted.");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to delete job.");
    }
  };

  const handleDownloadVolume = async (job: PackagingJob, volumeId: string, filename: string) => {
    setDownloadingVolId(volumeId);
    try {
      await downloadPackagingVolume(projectId, job.id, volumeId, filename, job.format);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to download volume.");
    } finally {
      setDownloadingVolId(null);
    }
  };

  return (
    <div className="rounded-xl border border-border bg-muted/20 p-3.5 space-y-3 text-xs">
      <div className="flex items-center justify-between gap-2">
        <div>
          <h4 className="font-semibold text-foreground">
            Async Multi-Volume Export (M4B &amp; MP3 ZIP)
          </h4>
          <p className="text-[11px] text-muted-foreground">
            Built for large audiobooks. Splits into clean volumes with verified chapter markers and resume support.
          </p>
        </div>
        <Button
          type="button"
          size="sm"
          onClick={handleStartAsyncExport}
          disabled={!hasReadyAudio || isStarting}
          className="h-7 px-3 text-[11px] shrink-0 gap-1.5"
        >
          {isStarting ? (
            <>
              <RiLoader4Line className="h-3.5 w-3.5 animate-spin" />
              <span>Starting…</span>
            </>
          ) : (
            <>
              <RiPlayCircleLine className="h-3.5 w-3.5" />
              <span>Start Async Export</span>
            </>
          )}
        </Button>
      </div>

      {/* Format, Split Strategy & Bitrate Controls */}
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
        <div className="space-y-1">
          <label className="text-[11px] font-medium text-muted-foreground block">Format</label>
          <select
            value={format}
            onChange={(e) =>
              setFormat(e.target.value as "m4b" | "mp3_zip" | "epub3_readalong")
            }
            className="w-full h-8 px-2 rounded-lg border border-input bg-card text-foreground text-xs"
          >
            <option value="m4b">Chaptered M4B (Apple Books / ABS)</option>
            <option value="epub3_readalong">Read-Along EPUB3 (Synchronized Text + Audio)</option>
            <option value="mp3_zip">MP3 ZIP Archive (ID3v2.3)</option>
          </select>
        </div>

        <div className="space-y-1">
          <label className="text-[11px] font-medium text-muted-foreground block">
            Volume Splitting
          </label>
          <select
            value={splitStrategy}
            onChange={(e) =>
              setSplitStrategy(e.target.value as "single" | "chapter_count" | "max_duration")
            }
            className="w-full h-8 px-2 rounded-lg border border-input bg-card text-foreground text-xs"
          >
            <option value="max_duration">By Max Duration (closest without exceeding)</option>
            <option value="chapter_count">By Chapter Count</option>
            <option value="single">Single Volume</option>
          </select>
        </div>

        <div className="space-y-1">
          {splitStrategy === "max_duration" ? (
            <>
              <label className="text-[11px] font-medium text-muted-foreground block">
                Max Hours / Volume
              </label>
              <input
                type="number"
                min={0.5}
                max={40}
                step={0.5}
                value={maxDurationHours}
                onChange={(e) => setMaxDurationHours(Math.max(0.5, Number(e.target.value) || 10))}
                className="w-full h-8 px-2 rounded-lg border border-input bg-card text-foreground font-mono text-xs"
              />
            </>
          ) : splitStrategy === "chapter_count" ? (
            <>
              <label className="text-[11px] font-medium text-muted-foreground block">
                Chapters / Volume
              </label>
              <input
                type="number"
                min={1}
                max={500}
                step={5}
                value={chaptersPerVolume}
                onChange={(e) => setChaptersPerVolume(Math.max(1, Number(e.target.value) || 50))}
                className="w-full h-8 px-2 rounded-lg border border-input bg-card text-foreground font-mono text-xs"
              />
            </>
          ) : (
            <>
              <label className="text-[11px] font-medium text-muted-foreground block">
                AAC Bitrate
              </label>
              <select
                value={aacBitrate}
                onChange={(e) => setAacBitrate(e.target.value as "64k" | "96k" | "128k")}
                disabled={format !== "m4b"}
                className="w-full h-8 px-2 rounded-lg border border-input bg-card text-foreground text-xs disabled:opacity-50"
              >
                <option value="64k">64 kbps (compact)</option>
                <option value="96k">96 kbps (balanced speech)</option>
                <option value="128k">128 kbps (studio)</option>
              </select>
            </>
          )}
        </div>
      </div>

      {/* Recent Async Export Jobs */}
      {jobs.length > 0 && (
        <div className="space-y-2 pt-1 border-t border-border/70">
          {jobs.slice(0, 3).map((job) => (
            <div
              key={job.id}
              className="rounded-lg border border-border bg-card p-2.5 space-y-2"
            >
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2 min-w-0">
                  {job.status === "completed" ? (
                    <RiCheckboxCircleLine className="h-3.5 w-3.5 text-emerald-500 shrink-0" />
                  ) : job.status === "failed" ? (
                    <RiErrorWarningLine className="h-3.5 w-3.5 text-destructive shrink-0" />
                  ) : (
                    <RiLoader4Line className="h-3.5 w-3.5 animate-spin text-foreground shrink-0" />
                  )}
                  <span className="font-medium text-foreground truncate">
                    {job.format.toUpperCase()} · {job.completed_volumes}/{job.total_volumes} vol
                    {job.total_volumes === 1 ? "" : "s"}
                  </span>
                  <span className="text-[11px] text-muted-foreground truncate">
                    {job.current_step}
                  </span>
                </div>
                <div className="flex items-center gap-1 shrink-0">
                  {job.status === "failed" && (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={() => handleResume(job.id)}
                      className="h-6 px-2 text-[11px] gap-1"
                    >
                      <RiRefreshLine className="h-3 w-3" />
                      Resume
                    </Button>
                  )}
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={() => handleDelete(job.id)}
                    className="h-6 w-6 p-0 text-muted-foreground hover:text-destructive"
                    title="Delete export job"
                  >
                    <RiDeleteBinLine className="h-3.5 w-3.5" />
                  </Button>
                </div>
              </div>

              {job.volumes.length > 0 && (
                <div className="space-y-1">
                  {job.volumes.map((vol) => (
                    <div
                      key={vol.id}
                      className="flex items-center justify-between gap-2 px-2 py-1 rounded bg-muted/40 text-[11px]"
                    >
                      <div className="min-w-0 truncate">
                        <span className="font-medium text-foreground">
                          Vol {vol.volume_index}
                        </span>{" "}
                        <span className="text-muted-foreground">
                          (Ch {vol.chapter_start}–{vol.chapter_end} ·{" "}
                          {formatDurationMs(vol.actual_duration_ms || vol.expected_duration_ms)}
                          {vol.size_bytes > 0 ? ` · ${formatBytes(vol.size_bytes)}` : ""})
                        </span>
                      </div>
                      {vol.status === "completed" ? (
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          disabled={downloadingVolId === vol.id}
                          onClick={() => handleDownloadVolume(job, vol.id, vol.filename)}
                          className="h-6 px-2 text-[11px] gap-1 shrink-0"
                        >
                          {downloadingVolId === vol.id ? (
                            <RiLoader4Line className="h-3 w-3 animate-spin" />
                          ) : (
                            <RiDownload2Line className="h-3 w-3" />
                          )}
                          <span>Download</span>
                        </Button>
                      ) : (
                        <span className="text-[10px] uppercase tracking-wider text-muted-foreground">
                          {vol.status}
                        </span>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
