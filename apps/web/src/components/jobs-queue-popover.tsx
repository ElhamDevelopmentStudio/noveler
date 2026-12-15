import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { toast } from "sonner";
import {
  RiCheckLine,
  RiCloseLine,
  RiDeleteBinLine,
  RiDownload2Line,
  RiErrorWarningLine,
  RiExternalLinkLine,
  RiLoader4Line,
  RiNotification3Line,
  RiNotificationOffLine,
  RiRefreshLine,
  RiStackLine,
  RiStopCircleLine,
} from "@remixicon/react";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { ScrollFade } from "@/components/ui/scroll-fade";
import { useJobsQueue } from "@/context/jobs-queue-context";
import type { UnifiedJobItem } from "@/services/jobs";
import {
  disablePushNotifications,
  enablePushNotifications,
  isNotificationsEnabled,
  isNotificationsSupported,
} from "@/lib/fcm";
import { cn } from "@/lib/utils";

type FilterTab = "all" | "active" | "completed" | "failed";

function formatRelativeTime(iso: string | null): string {
  if (!iso) return "";
  const diffSec = Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 1000));
  if (diffSec < 10) return "just now";
  if (diffSec < 60) return `${diffSec}s ago`;
  const diffMin = Math.floor(diffSec / 60);
  if (diffMin < 60) return `${diffMin}m ago`;
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr < 24) return `${diffHr}h ago`;
  return `${Math.floor(diffHr / 24)}d ago`;
}

function StatusIcon({ status }: { status: UnifiedJobItem["status"] }) {
  if (status === "running" || status === "queued") {
    return <RiLoader4Line className="h-4 w-4 text-primary animate-spin shrink-0" />;
  }
  if (status === "completed") {
    return <RiCheckLine className="h-4 w-4 text-emerald-600 dark:text-emerald-400 shrink-0" />;
  }
  if (status === "failed") {
    return <RiErrorWarningLine className="h-4 w-4 text-destructive shrink-0" />;
  }
  return <RiStopCircleLine className="h-4 w-4 text-muted-foreground shrink-0" />;
}

export function JobsQueuePopover() {
  const navigate = useNavigate();
  const {
    jobs,
    activeCount,
    completedCount,
    failedCount,
    hasActive,
    isLoading,
    connectionState,
    error,
    isOpen,
    setIsOpen,
    refreshJobs,
    retryJob,
    cancelJob,
    dismissJob,
    clearFinished,
    downloadArtifact,
  } = useJobsQueue();

  const [tab, setTab] = useState<FilterTab>("all");
  const [notifEnabled, setNotifEnabled] = useState<boolean>(() => isNotificationsEnabled());
  const [togglingNotif, setTogglingNotif] = useState(false);

  const filteredJobs = useMemo(() => {
    if (tab === "active") {
      return jobs.filter((j) => j.status === "queued" || j.status === "running");
    }
    if (tab === "completed") {
      return jobs.filter((j) => j.status === "completed");
    }
    if (tab === "failed") {
      return jobs.filter((j) => j.status === "failed" || j.status === "cancelled");
    }
    return jobs;
  }, [jobs, tab]);

  const handleToggleNotifications = async () => {
    if (togglingNotif) return;
    setTogglingNotif(true);
    try {
      if (notifEnabled) {
        await disablePushNotifications();
        setNotifEnabled(false);
        toast.info("Push notifications muted for this browser");
      } else {
        const res = await enablePushNotifications();
        setNotifEnabled(res.enabled);
        if (res.enabled) {
          toast.success(res.message);
        } else {
          toast.error(res.message);
        }
      }
    } finally {
      setTogglingNotif(false);
    }
  };

  const hasDismissable = jobs.some((j) => j.can_dismiss);

  return (
    <Popover open={isOpen} onOpenChange={setIsOpen}>
      <PopoverTrigger asChild>
        <button
          type="button"
          title={hasActive ? `${activeCount} active background job(s)` : "Background Jobs Queue"}
          aria-label="Open Background Jobs Queue"
          className={cn(
            "relative inline-flex items-center gap-1.5 h-8 px-2.5 rounded-lg border text-xs font-medium transition-colors cursor-pointer",
            hasActive
              ? "border-primary/40 bg-primary/10 text-primary hover:bg-primary/15"
              : "border-border/70 bg-background text-muted-foreground hover:text-foreground hover:bg-muted/60",
          )}
        >
          {hasActive ? (
            <RiLoader4Line className="h-3.5 w-3.5 animate-spin shrink-0" />
          ) : (
            <RiStackLine className="h-3.5 w-3.5 shrink-0" />
          )}
          <span className="hidden sm:inline">Jobs</span>
          {activeCount > 0 && (
            <span className="inline-flex items-center justify-center min-w-[18px] h-[18px] px-1 rounded-full bg-primary text-primary-foreground text-[10px] font-semibold tabular-nums">
              {activeCount}
            </span>
          )}
          {activeCount === 0 && failedCount > 0 && (
            <span className="w-2 h-2 rounded-full bg-destructive shrink-0" />
          )}
        </button>
      </PopoverTrigger>

      <PopoverContent
        align="end"
        sideOffset={8}
        className="w-[380px] sm:w-[420px] p-0 overflow-hidden rounded-xl border border-border shadow-xl bg-popover"
      >
        {/* Header */}
        <div className="flex items-center justify-between px-3.5 py-2.5 border-b border-border bg-muted/30">
          <div className="flex items-center gap-2 min-w-0">
            <span className="text-xs font-semibold text-foreground">Jobs Queue</span>
            <span
              className={cn(
                "inline-flex items-center gap-1 px-1.5 py-0.5 rounded-full text-[10px] font-medium",
                connectionState === "live"
                  ? "bg-emerald-500/10 text-emerald-600 dark:text-emerald-400"
                  : connectionState === "error"
                    ? "bg-destructive/10 text-destructive"
                    : "bg-muted text-muted-foreground",
              )}
              title={`Connection mode: ${connectionState}`}
            >
              <span
                className={cn(
                  "w-1.5 h-1.5 rounded-full",
                  connectionState === "live"
                    ? "bg-emerald-500"
                    : connectionState === "error"
                      ? "bg-destructive"
                      : "bg-amber-500",
                )}
              />
              {connectionState === "live"
                ? "Live"
                : connectionState === "error"
                  ? "Offline"
                  : "Sync"}
            </span>
          </div>

          <div className="flex items-center gap-1">
            {isNotificationsSupported() && (
              <button
                type="button"
                onClick={handleToggleNotifications}
                disabled={togglingNotif}
                title={
                  notifEnabled
                    ? "Push notifications enabled (click to mute)"
                    : "Enable push notifications for completed jobs"
                }
                className={cn(
                  "p-1.5 rounded-md transition-colors cursor-pointer",
                  notifEnabled
                    ? "text-primary bg-primary/10 hover:bg-primary/15"
                    : "text-muted-foreground hover:text-foreground hover:bg-muted",
                )}
              >
                {notifEnabled ? (
                  <RiNotification3Line className="h-3.5 w-3.5" />
                ) : (
                  <RiNotificationOffLine className="h-3.5 w-3.5" />
                )}
              </button>
            )}

            <button
              type="button"
              onClick={() => void refreshJobs()}
              title="Refresh jobs"
              className="p-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted transition-colors cursor-pointer"
            >
              <RiRefreshLine className={cn("h-3.5 w-3.5", isLoading && "animate-spin")} />
            </button>

            {hasDismissable && (
              <button
                type="button"
                onClick={() => void clearFinished()}
                title="Clear finished background jobs"
                className="inline-flex items-center gap-1 px-2 py-1 rounded-md text-[11px] font-medium text-muted-foreground hover:text-foreground hover:bg-muted transition-colors cursor-pointer"
              >
                <RiDeleteBinLine className="h-3 w-3" />
                <span>Clear</span>
              </button>
            )}
          </div>
        </div>

        {/* Filter Tabs */}
        <div className="flex items-center gap-1 px-3 py-1.5 border-b border-border/70 text-[11px]">
          {(
            [
              { id: "all", label: "All", count: jobs.length },
              { id: "active", label: "Active", count: activeCount },
              { id: "completed", label: "Done", count: completedCount },
              { id: "failed", label: "Failed", count: failedCount },
            ] as const
          ).map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => setTab(item.id)}
              className={cn(
                "px-2 py-1 rounded-md font-medium transition-colors cursor-pointer inline-flex items-center gap-1",
                tab === item.id
                  ? "bg-secondary text-foreground"
                  : "text-muted-foreground hover:text-foreground hover:bg-muted/50",
              )}
            >
              <span>{item.label}</span>
              {item.count > 0 && (
                <span className="text-[10px] opacity-75 tabular-nums">{item.count}</span>
              )}
            </button>
          ))}
        </div>

        {/* Error banner */}
        {error && (
          <div className="px-3.5 py-2 bg-destructive/10 border-b border-destructive/20 flex items-center justify-between gap-2 text-[11px] text-destructive">
            <span className="truncate">{error}</span>
            <button
              type="button"
              onClick={() => void refreshJobs()}
              className="underline font-medium shrink-0 cursor-pointer"
            >
              Retry
            </button>
          </div>
        )}

        {/* Jobs List */}
        <ScrollFade className="max-h-[380px]">
          {filteredJobs.length === 0 ? (
            <div className="py-10 px-4 text-center space-y-1">
              <p className="text-xs font-medium text-foreground">
                {tab === "active"
                  ? "No active jobs"
                  : tab === "failed"
                    ? "No failed jobs"
                    : "No background jobs yet"}
              </p>
              <p className="text-[11px] text-muted-foreground">
                Long-running exports, imports, parses, and deletions appear here and continue even
                if you refresh.
              </p>
            </div>
          ) : (
            <ul className="divide-y divide-border/60">
              {filteredJobs.map((job) => {
                const isRunning = job.status === "queued" || job.status === "running";
                const pct = Math.max(0, Math.min(100, Math.round(job.progress_percent || 0)));

                return (
                  <li
                    key={`${job.source}-${job.id}`}
                    className="px-3.5 py-2.5 hover:bg-muted/30 transition-colors space-y-1.5"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="flex items-start gap-2 min-w-0">
                        <div className="mt-0.5">
                          <StatusIcon status={job.status} />
                        </div>
                        <div className="min-w-0">
                          <p className="text-xs font-medium text-foreground truncate">
                            {job.title}
                          </p>
                          <p className="text-[11px] text-muted-foreground truncate">
                            {job.status === "failed" && job.error_message
                              ? job.error_message
                              : job.current_step ||
                                (job.status === "queued"
                                  ? "Queued..."
                                  : job.status === "running"
                                    ? "Processing..."
                                    : job.status)}
                          </p>
                        </div>
                      </div>

                      <div className="flex items-center gap-1 shrink-0">
                        <span className="text-[10px] text-muted-foreground tabular-nums">
                          {formatRelativeTime(job.completed_at || job.updated_at || job.created_at)}
                        </span>
                        {job.can_dismiss && (
                          <button
                            type="button"
                            onClick={() => void dismissJob(job.id)}
                            title="Dismiss"
                            className="p-0.5 rounded text-muted-foreground hover:text-foreground hover:bg-muted cursor-pointer"
                          >
                            <RiCloseLine className="h-3.5 w-3.5" />
                          </button>
                        )}
                      </div>
                    </div>

                    {/* Progress bar for active jobs */}
                    {isRunning && (
                      <div className="flex items-center gap-2 pl-6">
                        <div className="flex-1 h-1.5 rounded-full bg-muted overflow-hidden">
                          <div
                            className="h-full bg-primary rounded-full transition-all duration-300"
                            style={{ width: `${Math.max(4, pct)}%` }}
                          />
                        </div>
                        <span className="text-[10px] text-muted-foreground tabular-nums w-8 text-right">
                          {pct}%
                        </span>
                      </div>
                    )}

                    {/* Contextual actions */}
                    {(job.download_url ||
                      job.can_retry ||
                      job.can_cancel ||
                      (job.status === "completed" && job.project_id)) && (
                      <div className="flex items-center gap-1.5 pl-6 pt-0.5">
                        {job.download_url && (
                          <button
                            type="button"
                            onClick={() => void downloadArtifact(job)}
                            className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-primary text-primary-foreground text-[11px] font-medium hover:opacity-90 transition-opacity cursor-pointer"
                          >
                            <RiDownload2Line className="h-3 w-3" />
                            <span>Download</span>
                          </button>
                        )}
                        {job.status === "completed" && job.project_id && (
                          <button
                            type="button"
                            onClick={() => {
                              setIsOpen(false);
                              navigate(`/projects/${job.project_id}`);
                            }}
                            className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md border border-border bg-background text-[11px] font-medium text-foreground hover:bg-muted transition-colors cursor-pointer"
                          >
                            <RiExternalLinkLine className="h-3 w-3" />
                            <span>Open</span>
                          </button>
                        )}
                        {job.can_retry && (
                          <button
                            type="button"
                            onClick={() => void retryJob(job.id)}
                            className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md border border-border bg-background text-[11px] font-medium text-foreground hover:bg-muted transition-colors cursor-pointer"
                          >
                            <RiRefreshLine className="h-3 w-3" />
                            <span>Retry</span>
                          </button>
                        )}
                        {job.can_cancel && (
                          <button
                            type="button"
                            onClick={() => void cancelJob(job.id)}
                            className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md border border-destructive/30 text-[11px] font-medium text-destructive hover:bg-destructive/10 transition-colors cursor-pointer"
                          >
                            <RiStopCircleLine className="h-3 w-3" />
                            <span>Cancel</span>
                          </button>
                        )}
                      </div>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
        </ScrollFade>
      </PopoverContent>
    </Popover>
  );
}
