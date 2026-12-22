import useSWR from "swr";
import { checkHealthStatus } from "@/services/health";

export function DiskAlertBanner() {
  const { data } = useSWR("system-health-disk-guard", checkHealthStatus, {
    refreshInterval: 60_000,
    revalidateOnFocus: true,
    dedupingInterval: 30_000,
  });

  if (!data?.diskWarning) {
    return null;
  }

  return (
    <div
      role="alert"
      className="w-full bg-destructive text-destructive-foreground px-4 py-2.5 text-sm font-medium flex items-center justify-center gap-2.5 border-b border-destructive/40"
    >
      <svg
        xmlns="http://www.w3.org/2000/svg"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
        className="h-4 w-4 shrink-0"
        aria-hidden="true"
      >
        <path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3" />
        <path d="M12 9v4" />
        <path d="M12 17h.01" />
      </svg>
      <span>
        {data.diskWarningMessage ||
          `VPS disk space critical (${data.disk?.usedPercent ?? 90}%+ used). All synthesis and heavy storage actions are paused until space is freed.`}
      </span>
    </div>
  );
}
