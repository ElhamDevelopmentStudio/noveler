import React, { useEffect, useRef, useState } from "react";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import {
  RiAlertLine,
  RiCheckboxCircleLine,
  RiFileTextLine,
  RiLoader4Line,
  RiTerminalBoxLine,
  RiUploadCloud2Line,
} from "@remixicon/react";
import type { ColabAccount, ColabGpuType } from "@novelova/shared-types";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import {
  createColabAccount,
  testColabCredentials,
  updateColabAccount,
} from "@/services/colab";

const GPU_OPTIONS: { value: ColabGpuType; label: string; hint: string }[] = [
  { value: "T4", label: "T4 (16 GB)", hint: "Fast & lowest compute unit burn" },
  { value: "L4", label: "L4 (24 GB)", hint: "Balanced speed & VRAM" },
  { value: "A100", label: "A100 (40/80 GB)", hint: "Maximum batch throughput" },
  { value: "H100", label: "H100 (80 GB)", hint: "Highest tier (Pro+)" },
];

const colabAccountSchema = z.object({
  label: z.string().trim().min(1, "Account label is required.").max(100),
  credentials_json: z.string().optional(),
  default_gpu: z.enum(["T4", "L4", "A100", "H100"]),
  priority: z.number().int().min(1).max(100),
  is_active: z.boolean(),
});

type ColabAccountFormValues = z.infer<typeof colabAccountSchema>;

interface AddColabAccountDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSuccess: () => void;
  editingAccount?: ColabAccount | null;
}

export function AddColabAccountDialog({
  open,
  onOpenChange,
  onSuccess,
  editingAccount,
}: AddColabAccountDialogProps) {
  const isEditing = Boolean(editingAccount);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const [isDragging, setIsDragging] = useState(false);
  const [dropNotice, setDropNotice] = useState<string | null>(null);
  const [isTesting, setIsTesting] = useState(false);
  const [testResult, setTestResult] = useState<string | null>(null);
  const [testError, setTestError] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);

  const {
    register,
    handleSubmit,
    reset,
    setValue,
    watch,
    formState: { errors, isSubmitting },
  } = useForm<ColabAccountFormValues>({
    resolver: zodResolver(colabAccountSchema),
    defaultValues: {
      label: "",
      credentials_json: "",
      default_gpu: "T4",
      priority: 1,
      is_active: true,
    },
  });

  const watchedLabel = watch("label");
  const watchedCreds = watch("credentials_json") || "";
  const watchedGpu = watch("default_gpu");

  useEffect(() => {
    if (editingAccount) {
      reset({
        label: editingAccount.label,
        credentials_json: "",
        default_gpu: editingAccount.default_gpu || "T4",
        priority: editingAccount.priority,
        is_active: editingAccount.is_active,
      });
    } else {
      reset({
        label: "",
        credentials_json: "",
        default_gpu: "T4",
        priority: 1,
        is_active: true,
      });
    }
    setDropNotice(null);
    setTestResult(null);
    setTestError(null);
    setFormError(null);
  }, [editingAccount, open, reset]);

  const handleJsonContent = (content: string, filename?: string) => {
    try {
      const parsed = JSON.parse(content);
      if (parsed.refresh_token && parsed.client_id && parsed.client_secret) {
        setValue("credentials_json", JSON.stringify(parsed, null, 2), { shouldValidate: true });
        if (!watchedLabel.trim() && parsed.account) {
          setValue("label", String(parsed.account));
        }
        setDropNotice(
          filename
            ? `Loaded OAuth2 token from ${filename}`
            : "Loaded valid Google Colab OAuth2 credentials JSON",
        );
        setTestError(null);
        setFormError(null);
      } else {
        setFormError(
          "Invalid OAuth2 token JSON. Expected 'refresh_token', 'client_id', and 'client_secret'.",
        );
      }
    } catch {
      setFormError("Failed to parse JSON. Make sure you dropped a valid OAuth2 token .json file.");
    }
  };

  const handleFileDrop = (e: React.DragEvent) => {
    e.preventDefault();
    setIsDragging(false);
    const file = e.dataTransfer.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = (event) => {
      const text = event.target?.result as string;
      if (text) handleJsonContent(text, file.name);
    };
    reader.readAsText(file);
  };

  const handleFileInputChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = (event) => {
      const text = event.target?.result as string;
      if (text) handleJsonContent(text, file.name);
    };
    reader.readAsText(file);
  };

  const handleTest = async () => {
    if (!watchedCreds.trim()) {
      setTestError("Paste or drop your Google Colab OAuth2 credentials JSON first to verify.");
      return;
    }
    setIsTesting(true);
    setTestResult(null);
    setTestError(null);
    try {
      const res = await testColabCredentials(watchedCreds.trim(), watchedLabel.trim() || "colab");
      setTestResult(res.message);
    } catch (err: unknown) {
      setTestError(err instanceof Error ? err.message : "Verification failed.");
    } finally {
      setIsTesting(false);
    }
  };

  const onSubmit = async (values: ColabAccountFormValues) => {
    setFormError(null);
    const credsTrimmed = (values.credentials_json || "").trim();

    if (!isEditing && !credsTrimmed) {
      setFormError("OAuth2 credentials JSON is required when adding a new Colab account.");
      return;
    }

    try {
      if (isEditing && editingAccount) {
        await updateColabAccount(editingAccount.id, {
          label: values.label.trim(),
          credentials_json: credsTrimmed || undefined,
          default_gpu: values.default_gpu,
          priority: values.priority,
          is_active: values.is_active,
          verify_first: Boolean(credsTrimmed),
        });
      } else {
        await createColabAccount({
          label: values.label.trim(),
          credentials_json: credsTrimmed,
          default_gpu: values.default_gpu,
          priority: values.priority,
          is_active: values.is_active,
          verify_first: true,
        });
      }
      onSuccess();
      onOpenChange(false);
    } catch (err: unknown) {
      setFormError(err instanceof Error ? err.message : "Failed to save Colab account.");
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg bg-card border-border text-foreground p-6 max-h-[90vh] overflow-y-auto">
        <DialogHeader className="space-y-1">
          <DialogTitle className="text-base font-semibold">
            {isEditing ? "Edit Google Colab Account" : "Add Google Colab Account"}
          </DialogTitle>
          <DialogDescription className="text-xs text-muted-foreground">
            {isEditing
              ? "Update account label, default GPU tier, priority, or rotate OAuth2 credentials."
              : "Connect a Google Colab account so Novelova can launch GPU jobs directly from the server."}
          </DialogDescription>
        </DialogHeader>

        <form onSubmit={handleSubmit(onSubmit)} className="space-y-5 pt-2">
          {!isEditing && (
            <div className="space-y-3">
              <div className="p-3 rounded-xl border border-border bg-muted/30 flex items-start gap-2.5 text-xs">
                <RiTerminalBoxLine className="h-4 w-4 text-primary shrink-0 mt-0.5" />
                <div className="space-y-1">
                  <p className="font-medium text-foreground">Fastest way via Novelova CLI</p>
                  <p className="text-[11px] text-muted-foreground">
                    Already logged into <span className="font-mono text-foreground">colab</span> on
                    your machine? Run{" "}
                    <code className="px-1.5 py-0.5 rounded bg-background border border-border font-mono text-[11px] text-foreground">
                      novelova colab import-local
                    </code>{" "}
                    to securely upload your encrypted token in one step.
                  </p>
                </div>
              </div>

              <div
                onDragOver={(e) => {
                  e.preventDefault();
                  setIsDragging(true);
                }}
                onDragLeave={() => setIsDragging(false)}
                onDrop={handleFileDrop}
                onClick={() => fileInputRef.current?.click()}
                className={cn(
                  "p-4 rounded-xl border border-dashed text-center cursor-pointer transition-all duration-150 flex flex-col items-center justify-center gap-1.5",
                  isDragging
                    ? "border-primary bg-primary/5 text-primary"
                    : "border-border hover:border-foreground/40 bg-muted/20",
                )}
              >
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".json"
                  className="hidden"
                  onChange={handleFileInputChange}
                />
                <RiUploadCloud2Line className="h-5 w-5 text-muted-foreground" />
                <div className="text-xs font-medium">
                  Drag & drop your Colab OAuth2{" "}
                  <span className="font-mono text-primary font-semibold">token.json</span> file
                </div>
                <p className="text-[11px] text-muted-foreground">
                  Or paste the JSON directly below
                </p>
              </div>
            </div>
          )}

          {dropNotice && (
            <div className="px-3 py-2 rounded-lg bg-emerald-500/10 border border-emerald-500/20 text-emerald-500 text-xs flex items-center gap-2">
              <RiFileTextLine className="h-4 w-4 shrink-0" />
              <span className="font-medium">{dropNotice}</span>
            </div>
          )}

          {testResult && (
            <div className="p-3 rounded-lg bg-emerald-500/10 border border-emerald-500/20 text-emerald-500 text-xs flex items-start gap-2">
              <RiCheckboxCircleLine className="h-4 w-4 shrink-0 mt-0.5" />
              <span>{testResult}</span>
            </div>
          )}

          {(testError || formError) && (
            <div className="p-3 rounded-lg bg-destructive/10 border border-destructive/20 text-destructive text-xs flex items-start gap-2">
              <RiAlertLine className="h-4 w-4 shrink-0 mt-0.5" />
              <span>{testError || formError}</span>
            </div>
          )}

          <div className="space-y-4">
            {/* Label */}
            <div className="space-y-1">
              <label
                htmlFor="colab-label"
                className="block text-xs font-medium text-muted-foreground"
              >
                Account Label
              </label>
              <input
                id="colab-label"
                type="text"
                placeholder="e.g. primary-pro or personal@gmail.com"
                {...register("label")}
                className="w-full bg-transparent px-0 py-2 text-sm text-foreground placeholder:text-muted-foreground/40 outline-none border-0 border-b border-border hover:border-foreground/40 focus:border-b-2 focus:border-foreground transition-all"
              />
              {errors.label && (
                <p className="text-[11px] text-destructive">{errors.label.message}</p>
              )}
            </div>

            {/* Default GPU Tier */}
            <div className="space-y-1.5">
              <label className="block text-xs font-medium text-muted-foreground">
                Default GPU Accelerator
              </label>
              <div className="grid grid-cols-2 gap-2">
                {GPU_OPTIONS.map((gpu) => (
                  <button
                    key={gpu.value}
                    type="button"
                    onClick={() => setValue("default_gpu", gpu.value)}
                    className={cn(
                      "p-2.5 rounded-lg border text-left transition-all",
                      watchedGpu === gpu.value
                        ? "border-primary bg-primary/10 text-foreground"
                        : "border-border bg-background/40 text-muted-foreground hover:border-foreground/40",
                    )}
                  >
                    <div className="text-xs font-semibold font-mono">{gpu.label}</div>
                    <div className="text-[10px] text-muted-foreground mt-0.5">{gpu.hint}</div>
                  </button>
                ))}
              </div>
            </div>

            {/* OAuth2 Credentials JSON */}
            <div className="space-y-1">
              <div className="flex items-center justify-between">
                <label
                  htmlFor="colab-creds"
                  className="block text-xs font-medium text-muted-foreground"
                >
                  Google OAuth2 Token JSON
                </label>
                {isEditing && (
                  <span className="text-[11px] text-muted-foreground/70">
                    Leave blank to keep existing ({editingAccount?.credentials_masked})
                  </span>
                )}
              </div>
              <textarea
                id="colab-creds"
                rows={4}
                placeholder='{"refresh_token": "1//...", "client_id": "...", "client_secret": "...", "token_uri": "https://oauth2.googleapis.com/token"}'
                {...register("credentials_json")}
                className="w-full rounded-lg border border-border bg-background/60 p-2.5 text-xs font-mono text-foreground placeholder:text-muted-foreground/40 outline-none focus:border-foreground transition-all resize-y"
              />
            </div>

            {/* Priority & Active */}
            <div className="grid grid-cols-2 gap-4 items-center">
              <div className="space-y-1">
                <label
                  htmlFor="colab-priority"
                  className="block text-xs font-medium text-muted-foreground"
                >
                  Pool Priority (1 = highest)
                </label>
                <input
                  id="colab-priority"
                  type="number"
                  min={1}
                  max={100}
                  {...register("priority", { valueAsNumber: true })}
                  className="w-full bg-transparent px-0 py-1.5 text-sm font-mono text-foreground outline-none border-0 border-b border-border focus:border-b-2 focus:border-foreground"
                />
              </div>

              <label className="flex items-center gap-2 text-xs text-foreground cursor-pointer pt-4">
                <input
                  type="checkbox"
                  {...register("is_active")}
                  className="h-4 w-4 rounded border-border accent-primary"
                />
                <span>Active in server GPU pool</span>
              </label>
            </div>
          </div>

          <div className="flex items-center justify-between gap-2 pt-2 border-t border-border">
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={isTesting || !watchedCreds.trim()}
              onClick={handleTest}
              className="text-xs h-9"
            >
              {isTesting ? (
                <>
                  <RiLoader4Line className="h-3.5 w-3.5 animate-spin mr-1.5" />
                  Verifying...
                </>
              ) : (
                "Test Credentials"
              )}
            </Button>

            <div className="flex items-center gap-2">
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={() => onOpenChange(false)}
                className="text-xs h-9"
              >
                Cancel
              </Button>
              <Button
                type="submit"
                size="sm"
                disabled={isSubmitting}
                className="text-xs h-9 px-4 bg-black text-white hover:bg-black/90 dark:bg-white dark:text-black dark:hover:bg-white/90"
              >
                {isSubmitting ? (
                  <>
                    <RiLoader4Line className="h-3.5 w-3.5 animate-spin mr-1.5" />
                    Saving...
                  </>
                ) : isEditing ? (
                  "Save Changes"
                ) : (
                  "Connect Account"
                )}
              </Button>
            </div>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
