import { useEffect, useState } from "react";
import { toast } from "sonner";
import {
  RiAddLine,
  RiAlertLine,
  RiArrowDownLine,
  RiArrowUpLine,
  RiCheckLine,
  RiCheckboxCircleLine,
  RiCloudLine,
  RiCpuLine,
  RiDeleteBinLine,
  RiEditLine,
  RiFileCopyLine,
  RiFlashlightLine,
  RiLoader4Line,
  RiPulseLine,
  RiQuestionLine,
  RiTerminalBoxLine,
} from "@remixicon/react";
import type { ColabAccount, ColabPoolSummary } from "@novelova/shared-types";
import { Button } from "@/components/ui/button";
import { useConfirm } from "@/components/ui/confirm-dialog";
import { cn } from "@/lib/utils";
import {
  deleteColabAccount,
  getColabAccounts,
  getColabPoolSummary,
  testColabAccount,
  updateColabAccount,
} from "@/services/colab";
import { AddColabAccountDialog } from "./add-colab-account-dialog";

export function ColabSettingsTab() {
  const [accounts, setAccounts] = useState<ColabAccount[]>([]);
  const [summary, setSummary] = useState<ColabPoolSummary | null>(null);
  const [isLoading, setIsLoading] = useState(true);

  const [isDialogOpen, setIsDialogOpen] = useState(false);
  const [editingAccount, setEditingAccount] = useState<ColabAccount | null>(null);

  const [testingMap, setTestingMap] = useState<
    Record<string, { isTesting: boolean; result?: string; error?: string }>
  >({});
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [isGuideOpen, setIsGuideOpen] = useState(false);

  const confirm = useConfirm();

  const loadData = async () => {
    try {
      setIsLoading(true);
      const [accs, sum] = await Promise.all([getColabAccounts(), getColabPoolSummary()]);
      setAccounts(accs);
      setSummary(sum);
    } catch (err) {
      console.error("Failed to load Colab settings:", err);
      toast.error(err instanceof Error ? err.message : "Failed to load Colab accounts.");
    } finally {
      setIsLoading(false);
    }
  };

  useEffect(() => {
    loadData();
  }, []);

  const handleToggleActive = async (account: ColabAccount) => {
    try {
      await updateColabAccount(account.id, { is_active: !account.is_active });
      loadData();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to update account status.");
    }
  };

  const handlePriorityShift = async (account: ColabAccount, direction: "up" | "down") => {
    const currentIndex = accounts.findIndex((a) => a.id === account.id);
    if (currentIndex === -1) return;
    const targetIndex = direction === "up" ? currentIndex - 1 : currentIndex + 1;
    if (targetIndex < 0 || targetIndex >= accounts.length) return;

    const targetAccount = accounts[targetIndex];
    try {
      await Promise.all([
        updateColabAccount(account.id, { priority: targetAccount.priority }),
        updateColabAccount(targetAccount.id, { priority: account.priority }),
      ]);
      loadData();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to reorder priority.");
    }
  };

  const handleTestAccount = async (account: ColabAccount) => {
    setTestingMap((prev) => ({
      ...prev,
      [account.id]: { isTesting: true },
    }));

    try {
      const res = await testColabAccount(account.id);
      setTestingMap((prev) => ({
        ...prev,
        [account.id]: { isTesting: false, result: res.message },
      }));
      loadData();
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : "Connection failed.";
      setTestingMap((prev) => ({
        ...prev,
        [account.id]: { isTesting: false, error: msg },
      }));
    }
  };

  const handleDelete = async (accountId: string) => {
    const confirmed = await confirm({
      title: "Remove Google Colab account?",
      description:
        "This account will be removed from your server-side GPU pool. You can reconnect it anytime.",
      confirmLabel: "Remove account",
      variant: "destructive",
    });
    if (!confirmed) return;

    try {
      await deleteColabAccount(accountId);
      toast.success("Google Colab account removed.");
      loadData();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to remove Colab account.");
    }
  };

  const copyToClipboard = (text: string, id: string) => {
    navigator.clipboard.writeText(text);
    setCopiedId(id);
    setTimeout(() => setCopiedId(null), 2000);
  };

  if (isLoading) {
    return (
      <div className="py-12 text-center text-sm text-muted-foreground shimmer-text">
        Loading Google Colab GPU pool settings...
      </div>
    );
  }

  return (
    <div className="w-full space-y-8">
      {/* Header */}
      <div className="pb-3 border-b border-border flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="text-sm font-semibold uppercase tracking-wider text-muted-foreground">
            Google Colab GPU Pool
          </h2>
          <p className="text-xs text-muted-foreground mt-0.5">
            Run instant server-side GPU jobs on Google Colab without waiting in Kaggle queues.
          </p>
        </div>

        <Button
          type="button"
          size="sm"
          onClick={() => {
            setEditingAccount(null);
            setIsDialogOpen(true);
          }}
          className="h-9 px-4 bg-black text-white hover:bg-black/90 dark:bg-white dark:text-black dark:hover:bg-white/90 transition-all font-medium text-xs gap-1.5"
        >
          <RiAddLine className="h-4 w-4" />
          Add Colab Account
        </Button>
      </div>

      {/* Pool Metrics */}
      {summary && (
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
          <div className="p-4 rounded-xl border border-border bg-card/60 space-y-1">
            <div className="flex items-center justify-between text-muted-foreground text-xs font-medium">
              <span>Total Compute Units</span>
              <RiFlashlightLine className="h-4 w-4 text-primary" />
            </div>
            <div className="text-2xl font-bold text-foreground">
              {summary.total_compute_units.toFixed(1)}{" "}
              <span className="text-xs font-normal text-muted-foreground">CU</span>
            </div>
            <p className="text-[11px] text-muted-foreground">
              {summary.active_accounts} of {summary.total_accounts} accounts active in pool
            </p>
          </div>

          <div className="p-4 rounded-xl border border-border bg-card/60 space-y-1">
            <div className="flex items-center justify-between text-muted-foreground text-xs font-medium">
              <span>Ready Now</span>
              <RiPulseLine className="h-4 w-4 text-emerald-500" />
            </div>
            <div className="text-2xl font-bold text-foreground">
              {summary.available_accounts}{" "}
              <span className="text-xs font-normal text-muted-foreground">available</span>
            </div>
            <p className="text-[11px] text-muted-foreground">
              {summary.in_use_accounts} running &bull; {summary.exhausted_accounts} exhausted
            </p>
          </div>

          <div className="p-4 rounded-xl border border-border bg-card/60 space-y-1">
            <div className="flex items-center justify-between text-muted-foreground text-xs font-medium">
              <span>Server-Side Auto-Cleanup</span>
              <RiCloudLine className="h-4 w-4 text-primary" />
            </div>
            <div className="text-2xl font-bold text-foreground">
              Zero <span className="text-xs font-normal text-muted-foreground">local load</span>
            </div>
            <p className="text-[11px] text-muted-foreground">
              VMs auto-unassign immediately when R2 outputs finish
            </p>
          </div>
        </div>
      )}

      {/* Account List */}
      <div className="space-y-3">
        <div className="flex items-center justify-between">
          <h3 className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
            Connected Accounts ({accounts.length})
          </h3>
          <button
            type="button"
            onClick={() => setIsGuideOpen((v) => !v)}
            className="text-xs text-muted-foreground hover:text-foreground inline-flex items-center gap-1 transition-colors"
          >
            <RiQuestionLine className="h-3.5 w-3.5" />
            {isGuideOpen ? "Hide setup guide" : "How to connect via CLI"}
          </button>
        </div>

        {isGuideOpen && (
          <div className="p-4 rounded-xl border border-border bg-muted/20 space-y-3 text-xs">
            <div className="flex items-center gap-2 font-medium text-foreground">
              <RiTerminalBoxLine className="h-4 w-4 text-primary" />
              One-command setup from your laptop
            </div>
            <p className="text-muted-foreground">
              Authenticate once with <span className="font-mono text-foreground">colab login</span>{" "}
              locally, then import your encrypted OAuth2 token into your Novelova server profile:
            </p>
            <div className="flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-background border border-border font-mono text-[11px]">
              <span className="truncate">
                novelova colab import-local --label primary-pro --gpu T4
              </span>
              <button
                type="button"
                onClick={() =>
                  copyToClipboard(
                    "novelova colab import-local --label primary-pro --gpu T4",
                    "cli-import",
                  )
                }
                className="text-muted-foreground hover:text-foreground shrink-0"
                title="Copy command"
              >
                {copiedId === "cli-import" ? (
                  <RiCheckLine className="h-4 w-4 text-emerald-500" />
                ) : (
                  <RiFileCopyLine className="h-4 w-4" />
                )}
              </button>
            </div>
          </div>
        )}

        {accounts.length === 0 ? (
          <div className="p-8 rounded-xl border border-dashed border-border text-center space-y-3 bg-card/30">
            <RiCpuLine className="h-8 w-8 text-muted-foreground/50 mx-auto" />
            <div className="space-y-1">
              <p className="text-sm font-medium text-foreground">No Google Colab accounts yet</p>
              <p className="text-xs text-muted-foreground max-w-md mx-auto">
                Add a Google Colab account to dispatch VoiceDesign & GPU jobs directly from the
                Novelova server with zero Kaggle queue delays.
              </p>
            </div>
            <Button
              type="button"
              size="sm"
              onClick={() => {
                setEditingAccount(null);
                setIsDialogOpen(true);
              }}
              className="h-9 px-4 bg-black text-white hover:bg-black/90 dark:bg-white dark:text-black dark:hover:bg-white/90 text-xs gap-1.5"
            >
              <RiAddLine className="h-4 w-4" />
              Connect First Colab Account
            </Button>
          </div>
        ) : (
          <div className="space-y-3">
            {accounts.map((account, idx) => {
              const testState = testingMap[account.id];
              const statusColor =
                account.status === "available"
                  ? "bg-emerald-500/15 text-emerald-500 border-emerald-500/20"
                  : account.status === "in_use"
                    ? "bg-amber-500/15 text-amber-500 border-amber-500/20"
                    : "bg-destructive/15 text-destructive border-destructive/20";

              return (
                <div
                  key={account.id}
                  className={cn(
                    "p-4 rounded-xl border transition-all space-y-3",
                    account.is_active
                      ? "border-border bg-card/70"
                      : "border-border/50 bg-muted/20 opacity-70",
                  )}
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="space-y-1 min-w-0">
                      <div className="flex items-center gap-2 flex-wrap">
                        <span className="text-sm font-semibold text-foreground">
                          {account.label}
                        </span>
                        <span className="px-2 py-0.5 rounded-md text-[10px] font-mono font-semibold bg-primary/10 text-primary border border-primary/20">
                          {account.default_gpu}
                        </span>
                        <span
                          className={cn(
                            "px-2 py-0.5 rounded-full text-[10px] font-medium border capitalize",
                            statusColor,
                          )}
                        >
                          {account.status.replace("_", " ")}
                        </span>
                        {!account.is_active && (
                          <span className="px-2 py-0.5 rounded-full text-[10px] font-medium bg-muted text-muted-foreground">
                            Paused
                          </span>
                        )}
                      </div>

                      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-muted-foreground font-mono">
                        <span>Token: {account.credentials_masked}</span>
                        <span>Priority: #{account.priority}</span>
                        {account.compute_units_balance !== null &&
                          account.compute_units_balance !== undefined && (
                            <span className="text-foreground font-medium">
                              {account.compute_units_balance.toFixed(2)} CU
                            </span>
                          )}
                        <span>Active VMs: {account.active_assignments}</span>
                      </div>
                    </div>

                    <div className="flex items-center gap-1.5 flex-wrap">
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        disabled={idx === 0}
                        onClick={() => handlePriorityShift(account, "up")}
                        title="Move up priority"
                        className="h-8 w-8"
                      >
                        <RiArrowUpLine className="h-4 w-4" />
                      </Button>
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        disabled={idx === accounts.length - 1}
                        onClick={() => handlePriorityShift(account, "down")}
                        title="Move down priority"
                        className="h-8 w-8"
                      >
                        <RiArrowDownLine className="h-4 w-4" />
                      </Button>

                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={testState?.isTesting}
                        onClick={() => handleTestAccount(account)}
                        className="h-8 text-xs px-2.5"
                      >
                        {testState?.isTesting ? (
                          <RiLoader4Line className="h-3.5 w-3.5 animate-spin" />
                        ) : (
                          "Test"
                        )}
                      </Button>

                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        onClick={() => handleToggleActive(account)}
                        className="h-8 text-xs px-2.5"
                      >
                        {account.is_active ? "Pause" : "Resume"}
                      </Button>

                      <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        onClick={() => {
                          setEditingAccount(account);
                          setIsDialogOpen(true);
                        }}
                        title="Edit account"
                        className="h-8 w-8"
                      >
                        <RiEditLine className="h-4 w-4" />
                      </Button>

                      <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        onClick={() => handleDelete(account.id)}
                        title="Remove account"
                        className="h-8 w-8 text-muted-foreground hover:text-destructive"
                      >
                        <RiDeleteBinLine className="h-4 w-4" />
                      </Button>
                    </div>
                  </div>

                  {testState?.result && (
                    <div className="px-3 py-2 rounded-lg bg-emerald-500/10 border border-emerald-500/20 text-emerald-500 text-xs flex items-center gap-2">
                      <RiCheckboxCircleLine className="h-4 w-4 shrink-0" />
                      <span>{testState.result}</span>
                    </div>
                  )}

                  {testState?.error && (
                    <div className="px-3 py-2 rounded-lg bg-destructive/10 border border-destructive/20 text-destructive text-xs flex items-center gap-2">
                      <RiAlertLine className="h-4 w-4 shrink-0" />
                      <span>{testState.error}</span>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>

      <AddColabAccountDialog
        open={isDialogOpen}
        onOpenChange={setIsDialogOpen}
        onSuccess={loadData}
        editingAccount={editingAccount}
      />
    </div>
  );
}
