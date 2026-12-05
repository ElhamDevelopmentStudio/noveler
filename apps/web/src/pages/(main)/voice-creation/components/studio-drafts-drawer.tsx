import { useRef, useState } from "react";
import {
  RiDeleteBinLine,
  RiEditLine,
  RiLoader4Line,
  RiPauseFill,
  RiPlayFill,
  RiUpload2Line,
} from "@remixicon/react";
import { toast } from "sonner";
import type { Voice } from "@novelova/shared-types";
import { Button } from "@/components/ui/button";
import { deleteVoice, publishVoiceDraft } from "@/services/voices";

interface StudioDraftsDrawerProps {
  drafts: Voice[];
  onLoadDraft: (draft: Voice) => void;
  onDraftsChanged: () => void;
}

export function StudioDraftsDrawer({
  drafts,
  onLoadDraft,
  onDraftsChanged,
}: StudioDraftsDrawerProps) {
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const [playingId, setPlayingId] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const togglePlay = (draft: Voice) => {
    const el = audioRef.current;
    if (!el) return;
    if (playingId === draft.id) {
      el.pause();
      setPlayingId(null);
      return;
    }
    el.src = draft.audio_url;
    void el.play();
    setPlayingId(draft.id);
  };

  const handlePublish = async (draft: Voice) => {
    setBusyId(draft.id);
    try {
      await publishVoiceDraft(draft.id);
      toast.success(`Published "${draft.name}" to Voice Bank`);
      onDraftsChanged();
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to publish draft.");
    } finally {
      setBusyId(null);
    }
  };

  const handleDelete = async (draft: Voice) => {
    setBusyId(draft.id);
    try {
      await deleteVoice(draft.id);
      toast.success(`Deleted draft "${draft.name}"`);
      onDraftsChanged();
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to delete draft.");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="max-w-3xl mx-auto rounded-2xl border border-border/80 bg-card p-5 space-y-4">
      <audio ref={audioRef} onEnded={() => setPlayingId(null)} className="hidden" />
      <div className="flex items-center justify-between">
        <div>
          <div className="text-sm font-medium text-foreground">Voice Studio Drafts</div>
          <p className="text-xs text-muted-foreground">
            Saved privately here until you publish them to your Voice Bank.
          </p>
        </div>
      </div>

      {drafts.length === 0 ? (
        <div className="py-8 text-center text-xs text-muted-foreground">
          No Studio drafts yet. Choose "Save to Voice Studio" after cloning or designing a voice.
        </div>
      ) : (
        <div className="divide-y divide-border/60">
          {drafts.map((d) => (
            <div key={d.id} className="py-3 flex items-center justify-between gap-3">
              <div className="flex items-center gap-3 min-w-0">
                <button
                  type="button"
                  onClick={() => togglePlay(d)}
                  className="h-8 w-8 rounded-full bg-muted hover:bg-muted/80 text-foreground flex items-center justify-center shrink-0 cursor-pointer"
                >
                  {playingId === d.id ? (
                    <RiPauseFill className="h-3.5 w-3.5" />
                  ) : (
                    <RiPlayFill className="h-3.5 w-3.5 ml-0.5" />
                  )}
                </button>
                <div className="min-w-0">
                  <div className="text-xs font-medium text-foreground truncate">{d.name}</div>
                  <div className="text-[11px] text-muted-foreground truncate">
                    {d.source_type === "design" ? "Voice Design" : "Instant Clone"}
                    {d.duration_seconds ? ` · ${d.duration_seconds}s` : ""}
                  </div>
                </div>
              </div>

              <div className="flex items-center gap-1.5 shrink-0">
                {d.source_type === "design" && (
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    onClick={() => onLoadDraft(d)}
                    className="h-7 px-2 text-xs gap-1"
                  >
                    <RiEditLine className="h-3.5 w-3.5" />
                    <span>Edit</span>
                  </Button>
                )}
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={busyId === d.id}
                  onClick={() => void handlePublish(d)}
                  className="h-7 px-2.5 text-xs gap-1"
                >
                  {busyId === d.id ? (
                    <RiLoader4Line className="h-3 w-3 animate-spin" />
                  ) : (
                    <RiUpload2Line className="h-3.5 w-3.5" />
                  )}
                  <span>Move to Bank</span>
                </Button>
                <button
                  type="button"
                  disabled={busyId === d.id}
                  onClick={() => void handleDelete(d)}
                  className="p-1.5 rounded-md text-muted-foreground hover:text-destructive cursor-pointer"
                  title="Delete draft"
                >
                  <RiDeleteBinLine className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
