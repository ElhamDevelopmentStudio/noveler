import { useState } from "react";
import useSWR from "swr";
import { RiEqualizerLine, RiFolderLine, RiMicLine, RiSparklingLine } from "@remixicon/react";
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
  return "design";
}

export function VoiceCreationPage() {
  const [mode, setModeState] = useState<CreationMode>(loadInitialMode);
  const [editingDraft, setEditingDraft] = useState<Voice | null>(null);
  const [inspectorOpen, setInspectorOpen] = useState(true);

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
      <AppHeader breadcrumbs={[{ label: "Voice Creation" }]} />

      {/* Unified Architectural Studio Sub-Header (OpenAI Audio / Hume AI / ElevenLabs pattern) */}
      <div className="sticky top-0 z-20 h-13 border-b border-border/60 bg-background/85 backdrop-blur-md px-5 sm:px-8 flex items-center justify-between gap-4">
        {/* Left: Clean Underline Mode Tabs */}
        <div className="flex items-center gap-1 h-full">
          <button
            type="button"
            onClick={() => setMode("design")}
            className={cn(
              "relative h-full inline-flex items-center gap-1.5 px-3 text-xs font-medium transition-colors cursor-pointer",
              mode === "design"
                ? "text-foreground"
                : "text-muted-foreground hover:text-foreground",
            )}
          >
            <RiSparklingLine className="h-3.5 w-3.5" />
            <span>Voice Design</span>
            {mode === "design" && (
              <span className="absolute inset-x-2 bottom-0 h-[2px] rounded-full bg-foreground" />
            )}
          </button>

          <button
            type="button"
            onClick={() => setMode("clone")}
            className={cn(
              "relative h-full inline-flex items-center gap-1.5 px-3 text-xs font-medium transition-colors cursor-pointer",
              mode === "clone"
                ? "text-foreground"
                : "text-muted-foreground hover:text-foreground",
            )}
          >
            <RiMicLine className="h-3.5 w-3.5" />
            <span>Instant Voice Clone</span>
            {mode === "clone" && (
              <span className="absolute inset-x-2 bottom-0 h-[2px] rounded-full bg-foreground" />
            )}
          </button>
        </div>

        {/* Right: Drafts & Inspector Toggle */}
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setMode((m) => (m === "drafts" ? "design" : "drafts"))}
            className={cn(
              "inline-flex items-center gap-1.5 h-8 px-3 rounded-lg border text-xs font-medium transition-colors cursor-pointer",
              mode === "drafts"
                ? "bg-muted text-foreground border-border"
                : "border-transparent text-muted-foreground hover:text-foreground hover:bg-muted/50",
            )}
          >
            <RiFolderLine className="h-3.5 w-3.5" />
            <span>Drafts</span>
            {drafts.length > 0 && (
              <span className="ml-0.5 px-1.5 py-0.2 rounded-full bg-muted text-[10px] font-mono text-foreground/80">
                {drafts.length}
              </span>
            )}
          </button>

          {mode === "design" && (
            <button
              type="button"
              onClick={() => setInspectorOpen((o) => !o)}
              className={cn(
                "inline-flex items-center gap-1.5 h-8 px-3 rounded-lg border text-xs font-medium transition-colors cursor-pointer",
                inspectorOpen
                  ? "bg-muted text-foreground border-border"
                  : "border-border/60 text-muted-foreground hover:text-foreground hover:bg-muted/50",
              )}
              title="Toggle Settings & History rail"
            >
              <RiEqualizerLine className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">Settings</span>
            </button>
          )}
        </div>
      </div>

      {/* Main Workspace */}
      {mode === "design" ? (
        <VoiceDesignPanel
          initialDraft={editingDraft}
          inspectorOpen={inspectorOpen}
          onToggleInspector={() => setInspectorOpen((o) => !o)}
          onVoicesSaved={() => {
            void mutateDrafts();
          }}
          onDraftsChanged={() => void mutateDrafts()}
        />
      ) : mode === "clone" ? (
        <main className="flex-1 w-full px-6 sm:px-8 py-10">
          <InstantVoiceClonePanel
            onVoiceSaved={(_voice, dest) => {
              if (dest === "draft") void mutateDrafts();
            }}
          />
        </main>
      ) : (
        <main className="flex-1 w-full px-6 sm:px-8 py-10">
          <StudioDraftsDrawer
            drafts={drafts}
            onLoadDraft={(draft) => {
              setEditingDraft(draft);
              setMode("design");
            }}
            onDraftsChanged={() => void mutateDrafts()}
          />
        </main>
      )}
    </div>
  );
}
