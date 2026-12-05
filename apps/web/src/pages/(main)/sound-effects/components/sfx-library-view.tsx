import { useMemo, useState } from "react";
import {
  RiArrowUpLine,
  RiDeleteBinLine,
  RiInfinityLine,
  RiSearchLine,
  RiSparklingLine,
  RiStarFill,
  RiStarLine,
} from "@remixicon/react";
import { toast } from "sonner";
import type { SFXItem } from "@novelova/shared-types";
import {
  deleteSFXItem,
  fetchSfxAudioArrayBuffer,
  publishSFXDraft,
  toggleSFXFavorite,
} from "@/services/sfx";
import { SfxWaveform } from "./sfx-waveform";
import { cn } from "@/lib/utils";

interface SfxLibraryViewProps {
  mode: "bank" | "favorites" | "drafts";
  items: SFXItem[];
  onChanged: () => void;
  onUsePrompt: (item: SFXItem) => void;
}

export function SfxLibraryView({
  mode,
  items,
  onChanged,
  onUsePrompt,
}: SfxLibraryViewProps) {
  const [search, setSearch] = useState("");
  const [categoryFilter, setCategoryFilter] = useState<"all" | "foley" | "atmosphere">("all");
  const [loopingOnly, setLoopingOnly] = useState(false);
  const [activePlayId, setActivePlayId] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return items.filter((item) => {
      if (categoryFilter !== "all" && item.category !== categoryFilter) return false;
      if (loopingOnly && !item.is_looping) return false;
      if (q) {
        const hay = `${item.name} ${item.prompt || ""} ${item.category}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [items, search, categoryFilter, loopingOnly]);

  const handleToggleFavorite = async (item: SFXItem) => {
    setBusyId(item.id);
    try {
      const updated = await toggleSFXFavorite(item.id);
      toast.success(updated.is_favorite ? "Added to Favorites" : "Removed from Favorites");
      onChanged();
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to update favorite.");
    } finally {
      setBusyId(null);
    }
  };

  const handlePublish = async (item: SFXItem) => {
    setBusyId(item.id);
    try {
      await publishSFXDraft(item.id);
      toast.success(`Moved '${item.name}' to Sound Bank`);
      onChanged();
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to move draft to Sound Bank.");
    } finally {
      setBusyId(null);
    }
  };

  const handleDelete = async (item: SFXItem) => {
    setBusyId(item.id);
    try {
      await deleteSFXItem(item.id);
      toast.success(`Deleted '${item.name}'`);
      onChanged();
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to delete sound effect.");
    } finally {
      setBusyId(null);
    }
  };

  const emptyMessage =
    mode === "favorites"
      ? "Star any sound in Create, Sound Bank, or Drafts to collect your favorites here."
      : mode === "drafts"
        ? "Generated sound takes are automatically saved here so nothing is ever lost."
        : "No sound effects in your Sound Bank yet. Generate one in Create or promote a Draft.";

  return (
    <div className="w-full max-w-5xl mx-auto px-6 sm:px-10 py-8 space-y-6">
      {/* Search + Clean Filter Bar */}
      <div className="flex flex-col sm:flex-row sm:items-center gap-3">
        <div className="relative flex-1">
          <RiSearchLine className="h-4 w-4 text-muted-foreground absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder={`Search ${mode === "favorites" ? "favorites" : mode === "drafts" ? "drafts" : "sound bank"}...`}
            className="w-full h-9 rounded-lg border border-border/60 bg-muted/[0.2] pl-9 pr-3 text-xs text-foreground placeholder:text-muted-foreground/60 focus:outline-none focus:border-foreground/35"
          />
        </div>

        <div className="flex items-center gap-2 flex-wrap">
          <div className="inline-flex h-9 rounded-lg border border-border/60 bg-muted/[0.2] p-0.5 text-[11px]">
            {(["all", "foley", "atmosphere"] as const).map((cat) => (
              <button
                key={cat}
                type="button"
                onClick={() => setCategoryFilter(cat)}
                className={cn(
                  "px-2.5 rounded-md capitalize transition-colors cursor-pointer",
                  categoryFilter === cat
                    ? "bg-muted text-foreground font-medium"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                {cat}
              </button>
            ))}
          </div>

          <button
            type="button"
            onClick={() => setLoopingOnly((v) => !v)}
            className={cn(
              "inline-flex items-center gap-1.5 h-9 px-3 rounded-lg border text-[11px] font-medium transition-colors cursor-pointer",
              loopingOnly
                ? "bg-muted text-foreground border-border"
                : "border-border/60 bg-muted/[0.15] text-muted-foreground hover:text-foreground",
            )}
          >
            <RiInfinityLine className="h-3.5 w-3.5" />
            <span>Looping</span>
          </button>
        </div>
      </div>

      {/* Sound List */}
      {filtered.length === 0 ? (
        <div className="rounded-xl border border-dashed border-border/60 py-16 px-6 text-center space-y-2">
          <p className="text-sm font-medium text-foreground/85">Nothing here yet</p>
          <p className="text-xs text-muted-foreground max-w-md mx-auto">{emptyMessage}</p>
        </div>
      ) : (
        <div className="divide-y divide-border/40 rounded-xl border border-border/50 bg-muted/[0.12] overflow-hidden">
          {filtered.map((item) => {
            const isBusy = busyId === item.id;
            return (
              <div
                key={item.id}
                className="flex items-center gap-3 px-4 py-3 hover:bg-muted/[0.2] transition-colors"
              >
                <SfxWaveform
                  cacheKey={`sfx-item:${item.id}`}
                  fetchAudio={() => fetchSfxAudioArrayBuffer(item.id)}
                  label={item.name}
                  subtitle={item.category}
                  durationSeconds={item.duration_seconds}
                  isLooping={Boolean(item.is_looping)}
                  isActive={activePlayId === item.id}
                  onActivate={() => setActivePlayId(item.id)}
                  downloadFilename={item.name}
                />

                {/* Actions */}
                <div className="flex items-center gap-1 shrink-0">
                  {item.prompt && (
                    <button
                      type="button"
                      onClick={() => onUsePrompt(item)}
                      title="Use this prompt in Create"
                      className="h-7 px-2 rounded-md text-[11px] text-muted-foreground hover:text-foreground hover:bg-muted/60 transition-colors cursor-pointer hidden md:inline-flex items-center gap-1"
                    >
                      <RiSparklingLine className="h-3 w-3" />
                      <span>Use</span>
                    </button>
                  )}

                  {mode === "drafts" && (
                    <button
                      type="button"
                      disabled={isBusy}
                      onClick={() => void handlePublish(item)}
                      title="Move to Sound Bank"
                      className="h-7 px-2.5 rounded-md border border-border/70 text-[11px] font-medium text-foreground/90 hover:bg-muted transition-colors cursor-pointer inline-flex items-center gap-1 disabled:opacity-40"
                    >
                      <RiArrowUpLine className="h-3 w-3" />
                      <span>Bank</span>
                    </button>
                  )}

                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => void handleToggleFavorite(item)}
                    title={item.is_favorite ? "Remove from Favorites" : "Add to Favorites"}
                    className={cn(
                      "h-7 w-7 rounded-md flex items-center justify-center transition-colors cursor-pointer disabled:opacity-40",
                      item.is_favorite
                        ? "text-amber-400 hover:bg-muted/60"
                        : "text-muted-foreground/60 hover:text-amber-400 hover:bg-muted/60",
                    )}
                  >
                    {item.is_favorite ? (
                      <RiStarFill className="h-3.5 w-3.5" />
                    ) : (
                      <RiStarLine className="h-3.5 w-3.5" />
                    )}
                  </button>

                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => void handleDelete(item)}
                    title="Delete sound"
                    className="h-7 w-7 rounded-md flex items-center justify-center text-muted-foreground/50 hover:text-rose-400 hover:bg-muted/60 transition-colors cursor-pointer disabled:opacity-40"
                  >
                    <RiDeleteBinLine className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
