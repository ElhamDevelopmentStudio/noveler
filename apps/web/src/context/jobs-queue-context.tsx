import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { toast } from "sonner";
import { API_BASE_URL } from "@/services/api-client";
import {
  cancelBackgroundJob,
  clearFinishedBackgroundJobs,
  dismissBackgroundJob,
  downloadBackgroundJobArtifact,
  listUnifiedJobs,
  retryBackgroundJob,
  type UnifiedJobItem,
  type UnifiedJobsResponse,
} from "@/services/jobs";
import { useAuth } from "@/context/auth-context";
import { showLocalBrowserNotification } from "@/lib/fcm";

export type JobsConnectionState = "live" | "polling" | "reconnecting" | "error";

interface JobsQueueContextValue {
  jobs: UnifiedJobItem[];
  activeCount: number;
  completedCount: number;
  failedCount: number;
  hasActive: boolean;
  isLoading: boolean;
  connectionState: JobsConnectionState;
  error: string | null;
  isOpen: boolean;
  setIsOpen: (open: boolean) => void;
  refreshJobs: () => Promise<void>;
  openAndRefresh: () => Promise<void>;
  retryJob: (jobId: string) => Promise<void>;
  cancelJob: (jobId: string, source?: string) => Promise<void>;
  dismissJob: (jobId: string) => Promise<void>;
  clearFinished: () => Promise<void>;
  downloadArtifact: (job: UnifiedJobItem) => Promise<void>;
}

const JobsQueueContext = createContext<JobsQueueContextValue | undefined>(undefined);

export function JobsQueueProvider({ children }: { children: ReactNode }) {
  const { isAuthenticated } = useAuth();
  const [jobs, setJobs] = useState<UnifiedJobItem[]>([]);
  const [activeCount, setActiveCount] = useState(0);
  const [completedCount, setCompletedCount] = useState(0);
  const [failedCount, setFailedCount] = useState(0);
  const [isLoading, setIsLoading] = useState(false);
  const [connectionState, setConnectionState] = useState<JobsConnectionState>("polling");
  const [error, setError] = useState<string | null>(null);
  const [isOpen, setIsOpen] = useState(false);

  // Track previous statuses to emit transition toasts + browser notifications
  const prevStatusesRef = useRef<Map<string, string>>(new Map());
  const initializedRef = useRef(false);
  const hasActiveRef = useRef(false);

  const downloadArtifact = useCallback(async (job: UnifiedJobItem) => {
    try {
      await downloadBackgroundJobArtifact(
        job.id,
        job.artifact_filename || "novelova-export.zip",
      );
      toast.success(`Downloaded ${job.artifact_filename || "export"}`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to download artifact");
    }
  }, []);

  const retryJobRef = useRef<((jobId: string) => Promise<void>) | null>(null);

  const applySnapshot = useCallback(
    (snapshot: UnifiedJobsResponse) => {
      const nextItems = snapshot.items || [];
      setJobs(nextItems);
      setActiveCount(snapshot.active_count || 0);
      setCompletedCount(snapshot.completed_count || 0);
      setFailedCount(snapshot.failed_count || 0);
      hasActiveRef.current = Boolean(snapshot.has_active);
      setError(null);

      // Emit transition notifications only after initial hydration
      if (initializedRef.current) {
        const prevMap = prevStatusesRef.current;
        for (const item of nextItems) {
          const prevStatus = prevMap.get(item.id);
          const wasActive = prevStatus === "queued" || prevStatus === "running";
          if (!wasActive) continue;

          if (item.status === "completed") {
            toast.success(item.title, {
              description: item.current_step || "Completed",
              action: item.download_url
                ? {
                    label: "Download",
                    onClick: () => {
                      void downloadArtifact(item);
                    },
                  }
                : undefined,
            });
            showLocalBrowserNotification(
              `Completed: ${item.title}`,
              item.current_step || "Your background job is ready.",
              item.project_id ? `/projects/${item.project_id}` : "/projects",
            );
          } else if (item.status === "failed") {
            toast.error(`Failed: ${item.title}`, {
              description: item.error_message || "Something went wrong.",
              action: item.can_retry
                ? {
                    label: "Retry",
                    onClick: () => {
                      void retryJobRef.current?.(item.id);
                    },
                  }
                : undefined,
            });
            showLocalBrowserNotification(
              `Failed: ${item.title}`,
              item.error_message || "Background job failed.",
              item.project_id ? `/projects/${item.project_id}` : "/projects",
            );
          }
        }
      }

      const nextMap = new Map<string, string>();
      for (const item of nextItems) {
        nextMap.set(item.id, item.status);
      }
      prevStatusesRef.current = nextMap;
      initializedRef.current = true;
    },
    [downloadArtifact],
  );

  const refreshJobs = useCallback(async () => {
    if (!isAuthenticated) return;
    try {
      const data = await listUnifiedJobs(40);
      applySnapshot(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load jobs");
      setConnectionState("error");
    }
  }, [isAuthenticated, applySnapshot]);

  const openAndRefresh = useCallback(async () => {
    setIsOpen(true);
    await refreshJobs();
  }, [refreshJobs]);

  const retryJob = useCallback(
    async (jobId: string) => {
      try {
        await retryBackgroundJob(jobId);
        toast.info("Job re-queued for retry");
        await refreshJobs();
      } catch (err) {
        toast.error(err instanceof Error ? err.message : "Failed to retry job");
      }
    },
    [refreshJobs],
  );
  retryJobRef.current = retryJob;

  const cancelJob = useCallback(
    async (jobId: string, source?: string) => {
      try {
        await cancelBackgroundJob(jobId, source);
        toast.info("Job cancelled");
        await refreshJobs();
      } catch (err) {
        toast.error(err instanceof Error ? err.message : "Failed to cancel job");
      }
    },
    [refreshJobs],
  );

  const dismissJob = useCallback(
    async (jobId: string) => {
      // Optimistic removal
      setJobs((prev) => prev.filter((j) => j.id !== jobId));
      try {
        await dismissBackgroundJob(jobId);
        await refreshJobs();
      } catch (err) {
        toast.error(err instanceof Error ? err.message : "Failed to dismiss job");
        await refreshJobs();
      }
    },
    [refreshJobs],
  );

  const clearFinished = useCallback(async () => {
    try {
      const res = await clearFinishedBackgroundJobs();
      if (res.cleared > 0) {
        toast.success(`Cleared ${res.cleared} finished job(s)`);
      }
      await refreshJobs();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to clear finished jobs");
    }
  }, [refreshJobs]);

  // Initial hydration + SSE live stream + automatic polling fallback
  useEffect(() => {
    if (!isAuthenticated) {
      setJobs([]);
      setActiveCount(0);
      setCompletedCount(0);
      setFailedCount(0);
      setError(null);
      initializedRef.current = false;
      prevStatusesRef.current.clear();
      return;
    }

    let cancelled = false;
    let sseAbort: AbortController | null = null;
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
    let pollTimer: ReturnType<typeof setInterval> | null = null;
    let reconnectAttempt = 0;

    const startPollingFallback = () => {
      if (pollTimer) return;
      setConnectionState("polling");
      pollTimer = setInterval(() => {
        if (!cancelled) {
          void refreshJobs();
        }
      }, hasActiveRef.current ? 3500 : 12000);
    };

    const stopPollingFallback = () => {
      if (pollTimer) {
        clearInterval(pollTimer);
        pollTimer = null;
      }
    };

    const connectSSE = async () => {
      if (cancelled) return;
      const token = localStorage.getItem("token");
      if (!token) {
        startPollingFallback();
        return;
      }

      sseAbort = new AbortController();
      try {
        const res = await fetch(`${API_BASE_URL}/jobs/events?limit=40`, {
          method: "GET",
          headers: {
            Authorization: `Bearer ${token}`,
            Accept: "text/event-stream",
          },
          signal: sseAbort.signal,
        });

        if (!res.ok || !res.body) {
          throw new Error(`SSE HTTP ${res.status}`);
        }

        reconnectAttempt = 0;
        stopPollingFallback();
        setConnectionState("live");

        const reader = res.body.getReader();
        const decoder = new TextDecoder("utf-8");
        let buffer = "";

        while (!cancelled) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const frames = buffer.split("\n\n");
          buffer = frames.pop() || "";

          for (const frame of frames) {
            const dataLine = frame
              .split("\n")
              .find((line) => line.startsWith("data:"));
            if (!dataLine) continue;
            const jsonStr = dataLine.slice(5).trim();
            if (!jsonStr) continue;
            try {
              const snapshot = JSON.parse(jsonStr) as UnifiedJobsResponse;
              applySnapshot(snapshot);
            } catch {
              // Ignore malformed keepalive frames
            }
          }
        }
      } catch (err) {
        if (cancelled) return;
        if ((err as Error)?.name === "AbortError") return;
        startPollingFallback();
      }

      if (!cancelled) {
        reconnectAttempt += 1;
        const delayMs = Math.min(2000 * Math.pow(1.6, reconnectAttempt - 1), 20000);
        setConnectionState("reconnecting");
        reconnectTimer = setTimeout(() => {
          void connectSSE();
        }, delayMs);
      }
    };

    // Hydrate immediately so UI shows persisted jobs right after page refresh
    setIsLoading(true);
    void refreshJobs().finally(() => {
      if (!cancelled) setIsLoading(false);
    });
    void connectSSE();

    const handleVisibilityOrOnline = () => {
      if (document.visibilityState === "visible" && !cancelled) {
        void refreshJobs();
      }
    };
    document.addEventListener("visibilitychange", handleVisibilityOrOnline);
    window.addEventListener("online", handleVisibilityOrOnline);

    return () => {
      cancelled = true;
      if (sseAbort) sseAbort.abort();
      if (reconnectTimer) clearTimeout(reconnectTimer);
      stopPollingFallback();
      document.removeEventListener("visibilitychange", handleVisibilityOrOnline);
      window.removeEventListener("online", handleVisibilityOrOnline);
    };
  }, [isAuthenticated, refreshJobs, applySnapshot]);

  const value = useMemo<JobsQueueContextValue>(
    () => ({
      jobs,
      activeCount,
      completedCount,
      failedCount,
      hasActive: activeCount > 0,
      isLoading,
      connectionState,
      error,
      isOpen,
      setIsOpen,
      refreshJobs,
      openAndRefresh,
      retryJob,
      cancelJob,
      dismissJob,
      clearFinished,
      downloadArtifact,
    }),
    [
      jobs,
      activeCount,
      completedCount,
      failedCount,
      isLoading,
      connectionState,
      error,
      isOpen,
      refreshJobs,
      openAndRefresh,
      retryJob,
      cancelJob,
      dismissJob,
      clearFinished,
      downloadArtifact,
    ],
  );

  return <JobsQueueContext.Provider value={value}>{children}</JobsQueueContext.Provider>;
}

export function useJobsQueue(): JobsQueueContextValue {
  const ctx = useContext(JobsQueueContext);
  if (!ctx) {
    throw new Error("useJobsQueue must be used within a JobsQueueProvider");
  }
  return ctx;
}
