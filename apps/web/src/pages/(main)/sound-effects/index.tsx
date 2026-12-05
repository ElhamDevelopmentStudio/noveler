import { useState } from "react";
import useSWR from "swr";
import type { SFXItem } from "@novelova/shared-types";
import { AppHeader } from "@/components/app-header";
import { getSFXItems } from "@/services/sfx";
import { listStandaloneSfxJobs } from "@/services/sfx-creation";
import { SfxFloatingComposer, type SfxComposerSeed } from "./components/sfx-floating-composer";
import { SfxHistoryView } from "./components/sfx-history-view";
import { SfxLibraryView } from "./components/sfx-library-view";
import { cn } from "@/lib/utils";

type SfxStudioTab = "bank" | "history" | "favorites" | "drafts";

const TAB_STORAGE_KEY = "novelova:sound-effects:tab";

function loadInitialTab(): SfxStudioTab {
  try {
    const saved = window.localStorage.getItem(TAB_STORAGE_KEY);
    if (saved === "bank" || saved === "history" || saved === "favorites" || saved === "drafts") {
      return saved;
    }
  } catch {
    // ignore
  }
  return "bank";
}

export function SoundEffectsPage() {
  const [tab, setTabState] = useState<SfxStudioTab>(loadInitialTab);
  const [composerSeed, setComposerSeed] = useState<SfxComposerSeed | null>(null);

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
  const { data: historyJobs = [], mutate: mutateJobs } = useSWR(
    "sfx-creation-standalone-jobs",
    () => listStandaloneSfxJobs(20),
  );

  const refreshLibrary = () => {
    void mutateBank();
    void mutateDrafts();
    void mutateFavorites();
  };

  const handleUseItemPrompt = (item: SFXItem) => {
    const cfg = (item.design_settings_json || {}) as Record<string, unknown>;
    setComposerSeed({
      prompt: item.prompt || item.name,
      looping: Boolean(item.is_looping),
      durationAuto: typeof cfg.duration_auto === "boolean" ? cfg.duration_auto : true,
      durationSeconds: typeof cfg.duration_seconds === "number" ? cfg.duration_seconds : undefined,
      promptInfluence: typeof cfg.prompt_influence === "number" ? cfg.prompt_influence : undefined,
      modelId: typeof cfg.model_id === "string" ? cfg.model_id : undefined,
      category: item.category === "atmosphere" ? "atmosphere" : "foley",
    });
  };

  const tabs: { id: SfxStudioTab; label: string; count?: number }[] = [
    { id: "bank", label: "Sound Bank", count: bankItems.length },
    { id: "history", label: "History", count: historyJobs.length },
    { id: "favorites", label: "Favorites", count: favoriteItems.length },
    { id: "drafts", label: "Drafts", count: draftItems.length },
  ];

  return (
    <div className="min-h-screen bg-background text-foreground flex flex-col">
      <AppHeader breadcrumbs={[{ label: "Sound Effects" }]} />

      {/* Clean Single-Column Studio Canvas (ElevenLabs Sound Effects Reference) */}
      <main className="flex-1 w-full max-w-5xl mx-auto px-6 sm:px-10 pt-8 pb-48 space-y-6">
        <div className="space-y-4">
          <h1 className="font-display text-2xl font-medium tracking-tight text-foreground">
            Sound Effects
          </h1>

          {/* Crisp Underline Tabs */}
          <div className="flex items-center gap-6 border-b border-border/50 overflow-x-auto">
            {tabs.map((t) => (
              <button
                key={t.id}
                type="button"
                onClick={() => setTab(t.id)}
                className={cn(
                  "relative pb-2.5 text-xs font-medium transition-colors cursor-pointer inline-flex items-center gap-1.5 shrink-0",
                  tab === t.id
                    ? "text-foreground"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                <span>{t.label}</span>
                {typeof t.count === "number" && t.count > 0 && (
                  <span className="text-[10px] font-mono text-muted-foreground/75">
                    {t.count}
                  </span>
                )}
                {tab === t.id && (
                  <span className="absolute inset-x-0 bottom-0 h-[2px] rounded-full bg-foreground" />
                )}
              </button>
            ))}
          </div>
        </div>

        {/* Active Tab Content */}
        {tab === "history" ? (
          <SfxHistoryView
            jobs={historyJobs}
            onJobsChanged={() => void mutateJobs()}
            onLibraryChanged={refreshLibrary}
            onUsePrompt={(seed) => setComposerSeed(seed)}
          />
        ) : (
          <SfxLibraryView
            mode={tab}
            items={tab === "bank" ? bankItems : tab === "favorites" ? favoriteItems : draftItems}
            onChanged={refreshLibrary}
            onUsePrompt={handleUseItemPrompt}
          />
        )}
      </main>

      {/* Persistent Floating Bottom Composer Dock */}
      <SfxFloatingComposer
        externalSeed={composerSeed}
        onJobStarted={(started) => {
          void mutateJobs();
          if (started.auto_drafted) refreshLibrary();
          setTab("history");
        }}
      />
    </div>
  );
}
