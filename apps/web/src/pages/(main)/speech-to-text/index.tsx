import { useNavigate, useParams } from "react-router-dom";
import useSWR from "swr";
import {
  RiDeleteBinLine,
  RiDownload2Line,
  RiFileTextLine,
  RiLoader4Line,
} from "@remixicon/react";
import { toast } from "sonner";
import { AppHeader } from "@/components/app-header";
import {
  deleteSttJob,
  downloadSttExport,
  listSttJobs,
  type TranscriptionJob,
} from "@/services/speech-to-text";
import { SttTranscriptEditor } from "./components/stt-transcript-editor";
import { SttUploadDock } from "./components/stt-upload-dock";
import { cn } from "@/lib/utils";

function formatClock(sec?: number | null): string {
  if (!sec || !Number.isFinite(sec)) return "—";
  const total = Math.max(0, Math.round(sec));
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${m}:${s.toString().padStart(2, "0")}`;
}

function formatRelativeDate(iso: string): string {
  try {
    const d = new Date(iso);
    return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
  } catch {
    return "";
  }
}

export function SpeechToTextPage() {
  const { jobId } = useParams<{ jobId?: string }>();
  const navigate = useNavigate();

  const { data: jobs = [], mutate } = useSWR("stt-jobs-list", () => listSttJobs(30), {
    refreshInterval: (latest) =>
      latest?.some((j) => j.status === "running" || j.status === "queued") ? 4000 : 0,
  });

  const handleDelete = async (e: React.MouseEvent, job: TranscriptionJob) => {
    e.stopPropagation();
    try {
      await deleteSttJob(job.job_id);
      await mutate();
      toast.success("Transcript deleted.");
    } catch {
      toast.error("Failed to delete transcript.");
    }
  };

  const handleQuickExport = async (e: React.MouseEvent, job: TranscriptionJob) => {
    e.stopPropagation();
    try {
      await downloadSttExport(job.job_id, "txt", job.title);
    } catch {
      toast.error("Failed to export transcript.");
    }
  };

  if (jobId) {
    return (
      <div className="min-h-screen bg-background text-foreground flex flex-col">
        <AppHeader
          breadcrumbs={[
            { label: "Speech to Text", to: "/speech-to-text" },
            { label: "Transcript" },
          ]}
        />
        <SttTranscriptEditor
          jobId={jobId}
          onBack={() => navigate("/speech-to-text")}
          onJobUpdated={() => void mutate()}
        />
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-background text-foreground flex flex-col">
      <AppHeader breadcrumbs={[{ label: "Speech to Text" }]} />

      <main className="flex-1 w-full max-w-5xl mx-auto px-6 sm:px-10 pt-8 pb-20 space-y-8">
        <div className="space-y-1">
          <h1 className="font-display text-2xl font-medium tracking-tight text-foreground">
            Speech to Text
          </h1>
          <p className="text-xs text-muted-foreground">
            Transcribe audio & video with speaker diarization, word-level playback sync, and LLM polish.
          </p>
        </div>

        {/* Upload / Live Record Composer */}
        <SttUploadDock
          onJobStarted={(job) => {
            void mutate();
            navigate(`/speech-to-text/${job.job_id}`);
          }}
        />

        {/* Recent Transcripts Library */}
        <section className="space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="text-xs font-medium uppercase tracking-wider text-muted-foreground">
              Recent Transcripts
            </h2>
            {jobs.length > 0 && (
              <span className="text-[11px] font-mono text-muted-foreground">
                {jobs.length}
              </span>
            )}
          </div>

          {jobs.length === 0 ? (
            <div className="rounded-xl border border-border/50 bg-card/20 py-14 text-center space-y-2">
              <RiFileTextLine className="size-6 mx-auto text-muted-foreground/60" />
              <p className="text-sm font-medium text-foreground">No transcripts yet</p>
              <p className="text-xs text-muted-foreground">
                Upload an audio/video file or record your mic above to create your first transcript.
              </p>
            </div>
          ) : (
            <div className="divide-y divide-border/50 rounded-xl border border-border/60 bg-card/30 overflow-hidden">
              {jobs.map((job) => {
                const isRunning = job.status === "running" || job.status === "queued";
                return (
                  <div
                    key={job.job_id}
                    onClick={() => navigate(`/speech-to-text/${job.job_id}`)}
                    className="group flex items-center justify-between gap-4 px-4 py-3.5 hover:bg-muted/30 transition-colors cursor-pointer"
                  >
                    <div className="min-w-0 flex-1 space-y-0.5">
                      <div className="flex items-center gap-2">
                        <p className="text-sm font-medium text-foreground truncate">
                          {job.title}
                        </p>
                        {isRunning && (
                          <span className="inline-flex items-center gap-1 rounded-full bg-muted px-2 py-0.5 text-[10px] text-foreground shrink-0">
                            <RiLoader4Line className="size-3 animate-spin" />
                            {job.stage || "Running"}
                          </span>
                        )}
                        {job.status === "failed" && (
                          <span className="inline-flex items-center rounded-full bg-destructive/15 text-destructive px-2 py-0.5 text-[10px] shrink-0">
                            Failed
                          </span>
                        )}
                      </div>
                      <p className="text-xs text-muted-foreground truncate">
                        {job.full_text
                          ? job.full_text
                          : job.status === "failed"
                            ? job.error || "Transcription failed"
                            : "Processing on Colab GPU..."}
                      </p>
                    </div>

                    <div className="hidden sm:flex items-center gap-4 text-[11px] text-muted-foreground shrink-0">
                      <span>{job.model_name || job.model_id}</span>
                      <span className="font-mono w-10 text-right">
                        {formatClock(job.duration_seconds)}
                      </span>
                      <span className="w-12 text-right">{formatRelativeDate(job.created_at)}</span>
                    </div>

                    <div className="flex items-center gap-1 shrink-0">
                      {job.status === "complete" && (
                        <button
                          type="button"
                          onClick={(e) => void handleQuickExport(e, job)}
                          className={cn(
                            "p-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted transition-colors cursor-pointer",
                          )}
                          title="Download .txt"
                        >
                          <RiDownload2Line className="size-4" />
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={(e) => void handleDelete(e, job)}
                        className="p-1.5 rounded-md text-muted-foreground hover:text-destructive hover:bg-muted transition-colors cursor-pointer"
                        title="Delete transcript"
                      >
                        <RiDeleteBinLine className="size-4" />
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </section>
      </main>
    </div>
  );
}
