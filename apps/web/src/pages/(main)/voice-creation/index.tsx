import { useState } from "react";
import useSWR from "swr";
import { RiFolderLine, RiMicLine, RiSparklingLine } from "@remixicon/react";
import type { Voice } from "@novelova/shared-types";
import { AppHeader } from "@/components/app-header";
import { getVoices } from "@/services/voices";
import { InstantVoiceClonePanel } from "./components/instant-voice-clone-panel";
import { VoiceDesignPanel } from "./components/voice-design-panel";
import { StudioDraftsDrawer } from "./components/studio-drafts-drawer";
import { cn } from "@/lib/utils";

type CreationMode = "clone" | "design" | "drafts";

const MODE_STORAGE_KEY = "novelova:voice-creation:mode";

function loadInitialMode(): CreationMode {
  try {
    const saved = window.localStorage.getItem(MODE_STORAGE_KEY);
    if (saved === "clone" || saved === "design" || saved === "drafts") return saved;
  } catch {
    // ignore storage errors
  }
  return "clone";
}

export function VoiceCreationPage() {
  const [mode, setModeState] = useState<CreationMode>(loadInitialMode);
  const [editingDraft, setEditingDraft] = useState<Voice | null>(null);

  const setMode = (next: CreationMode | ((prev: CreationMode) => CreationMode)) => {
    setModeState((prev) => {
      const resolved = typeof next === "function" ? next(prev) : next;
      try {
        window.localStorage.setItem(MODE_STORAGE_KEY, resolved);
      } catch {
        // ignore storage errors
      }
      return resolved;
    });
  };

  const { data: drafts = [], mutate: mutateDrafts } = useSWR("voice-creation-drafts", () =>
    getVoices(undefined, "draft"),
  );

  return (
    <div className="min-h-screen bg-background text-foreground flex flex-col">
      <AppHeader
        breadcrumbs={[{ label: "Voice Creation" }]}
        actions={
          <button
            type="button"
            onClick={() => setMode((m) => (m === "drafts" ? "design" : "drafts"))}
            className={cn(
              "inline-flex items-center gap-1.5 h-8 px-3 rounded-lg border text-xs font-medium transition-colors cursor-pointer",
              mode === "drafts"
                ? "bg-foreground text-background border-foreground"
                : "border-border/80 text-muted-foreground hover:text-foreground hover:bg-muted",
            )}
          >
            <RiFolderLine className="h-3.5 w-3.5" />
            <span>Drafts ({drafts.length})</span>
          </button>
        }
      />

      <main className="flex-1 w-full px-6 sm:px-8 py-10 sm:py-14 space-y-8">
        {/* Clean Title + Mode Switcher */}
        <div className="max-w-3xl mx-auto flex flex-col sm:flex-row sm:items-end justify-between gap-4">
          <div className="space-y-1">
            <h1 className="font-display text-2xl sm:text-3xl font-medium tracking-tight text-foreground">
              Voice Creation
            </h1>
            <p className="text-sm text-muted-foreground">
              Clone a voice from reference audio or design one from a prompt.
            </p>
          </div>

          <div className="inline-flex rounded-xl border border-border/80 bg-muted/40 p-1 self-start sm:self-auto">
            <button
              type="button"
              onClick={() => setMode("clone")}
              className={cn(
                "inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg text-xs font-medium transition-colors cursor-pointer",
                mode === "clone"
                  ? "bg-card text-foreground shadow-2xs"
                  : "text-muted-foreground hover:text-foreground",
              )}
            >
              <RiMicLine className="h-3.5 w-3.5" />
              <span>Instant Voice Clone</span>
            </button>
            <button
              type="button"
              onClick={() => setMode("design")}
              className={cn(
                "inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg text-xs font-medium transition-colors cursor-pointer",
                mode === "design"
                  ? "bg-card text-foreground shadow-2xs"
                  : "text-muted-foreground hover:text-foreground",
              )}
            >
              <RiSparklingLine className="h-3.5 w-3.5" />
              <span>Voice Design</span>
            </button>
          </div>
        </div>

        {/* Active Panel */}
        {mode === "clone" ? (
          <InstantVoiceClonePanel
            onVoiceSaved={(_voice, dest) => {
              if (dest === "draft") void mutateDrafts();
            }}
          />
        ) : mode === "design" ? (
          <VoiceDesignPanel
            initialDraft={editingDraft}
            onVoicesSaved={() => {
              void mutateDrafts();
            }}
            onDraftsChanged={() => void mutateDrafts()}
          />
        ) : (
          <StudioDraftsDrawer
            drafts={drafts}
            onLoadDraft={(draft) => {
              setEditingDraft(draft);
              setMode("design");
            }}
            onDraftsChanged={() => void mutateDrafts()}
          />
        )}
      </main>
    </div>
  );
}
