import { useState } from "react";
import useSWR from "swr";
import {
  RiEqualizerLine,
  RiFolderLine,
  RiSoundModuleLine,
  RiSparklingLine,
  RiStarLine,
} from "@remixicon/react";
import type { SFXItem } from "@novelova/shared-types";
import { AppHeader } from "@/components/app-header";
import { getSFXItems } from "@/services/sfx";
import { SfxCreatePanel } from "./components/sfx-create-panel";
import { SfxLibraryView } from "./components/sfx-library-view";
import { cn } from "@/lib/utils";

type SfxStudioTab = "create" | "bank" | "favorites" | "drafts";

const TAB_STORAGE_KEY = "novelova:sound-effects:tab";

function loadInitialTab(): SfxStudioTab {
  try {
    const saved = window.localStorage.getItem(TAB_STORAGE_KEY);
    if (saved === "create" || saved === "bank" || saved === "favorites" || saved === "drafts") {
      return saved;
    }
  } catch {
    // ignore
  }
  return "create";
}

export function SoundEffectsPage() {
  const [tab, setTabState] = useState<SfxStudioTab>(loadInitialTab);
  const [inspectorOpen, setInspectorOpen] = useState(true);
  const [reusedItem, setReusedItem] = useState<SFXItem | null>(null);

  const setTab = (next: SfxStudioTab) => {
    setTabState(next);
    try {
      window.localStorage.setItem(TAB_STORAGE_KEY, next);
    } catch {
      // ignore
    }
  };

  const { data: bankItems = [], mutate: mutateBank } = useSWR("sfx-studio-bank", () =>
    getSFXItems(undefined, undefined, { status: "bank" }),
  );
  const { data: draftItems = [], mutate: mutateDrafts } = useSWR("sfx-studio-drafts", () =>
    getSFXItems(undefined, undefined, { status: "draft" }),
  );
  const { data: favoriteItems = [], mutate: mutateFavorites } = useSWR("sfx-studio-favorites", () =>
    getSFXItems(undefined, undefined, { status: "all", favoriteOnly: true }),
  );

  const refreshAll = () => {
    void mutateBank();
    void mutateDrafts();
    void mutateFavorites();
  };

  return (
    <div className="min-h-screen bg-background text-foreground flex flex-col">
      <AppHeader breadcrumbs={[{ label: "Sound Effects" }]} />

      {/* Unified Architectural Studio Sub-Header */}
      <div className="sticky top-0 z-20 h-13 border-b border-border/60 bg-background/85 backdrop-blur-md px-5 sm:px-8 flex items-center justify-between gap-4">
        <div className="flex items-center gap-1 h-full overflow-x-auto">
          <button
            type="button"
            onClick={() => setTab("create")}
            className={cn(
              "relative h-full inline-flex items-center gap-1.5 px-3 text-xs font-medium transition-colors cursor-pointer shrink-0",
              tab === "create" ? "text-foreground" : "text-muted-foreground hover:text-foreground",
            )}
          >
            <RiSparklingLine className="h-3.5 w-3.5" />
            <span>Create</span>
            {tab === "create" && (
              <span className="absolute inset-x-2 bottom-0 h-[2px] rounded-full bg-foreground" />
            )}
          </button>

          <button
            type="button"
            onClick={() => setTab("bank")}
            className={cn(
              "relative h-full inline-flex items-center gap-1.5 px-3 text-xs font-medium transition-colors cursor-pointer shrink-0",
              tab === "bank" ? "text-foreground" : "text-muted-foreground hover:text-foreground",
            )}
          >
            <RiSoundModuleLine className="h-3.5 w-3.5" />
            <span>Sound Bank</span>
            {bankItems.length > 0 && (
              <span className="text-[10px] font-mono text-muted-foreground">
                {bankItems.length}
              </span>
            )}
            {tab === "bank" && (
              <span className="absolute inset-x-2 bottom-0 h-[2px] rounded-full bg-foreground" />
            )}
          </button>

          <button
            type="button"
            onClick={() => setTab("favorites")}
            className={cn(
              "relative h-full inline-flex items-center gap-1.5 px-3 text-xs font-medium transition-colors cursor-pointer shrink-0",
              tab === "favorites"
                ? "text-foreground"
                : "text-muted-foreground hover:text-foreground",
            )}
          >
            <RiStarLine className="h-3.5 w-3.5" />
            <span>Favorites</span>
            {favoriteItems.length > 0 && (
              <span className="text-[10px] font-mono text-muted-foreground">
                {favoriteItems.length}
              </span>
            )}
            {tab === "favorites" && (
              <span className="absolute inset-x-2 bottom-0 h-[2px] rounded-full bg-foreground" />
            )}
          </button>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          <button
            type="button"
            onClick={() => setTab(tab === "drafts" ? "create" : "drafts")}
            className={cn(
              "inline-flex items-center gap-1.5 h-8 px-3 rounded-lg border text-xs font-medium transition-colors cursor-pointer",
              tab === "drafts"
                ? "bg-muted text-foreground border-border"
                : "border-transparent text-muted-foreground hover:text-foreground hover:bg-muted/50",
            )}
          >
            <RiFolderLine className="h-3.5 w-3.5" />
            <span>Drafts</span>
            {draftItems.length > 0 && (
              <span className="ml-0.5 px-1.5 py-0.2 rounded-full bg-muted text-[10px] font-mono text-foreground/80">
                {draftItems.length}
              </span>
            )}
          </button>

          {tab === "create" && (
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

      {tab === "create" ? (
        <SfxCreatePanel
          initialItem={reusedItem}
          inspectorOpen={inspectorOpen}
          onToggleInspector={() => setInspectorOpen((o) => !o)}
          onLibraryChanged={refreshAll}
        />
      ) : (
        <main className="flex-1 w-full">
          <SfxLibraryView
            mode={tab}
            items={tab === "bank" ? bankItems : tab === "favorites" ? favoriteItems : draftItems}
            onChanged={refreshAll}
            onUsePrompt={(item) => {
              setReusedItem(item);
              setTab("create");
            }}
          />
        </main>
      )}
    </div>
  );
}
