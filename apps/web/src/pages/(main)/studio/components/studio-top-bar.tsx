import { useState } from "react";
import { Link } from "react-router-dom";
import {
  RiArrowLeftLine,
  RiEqualizerLine,
  RiLoader4Line,
  RiRefreshLine,
  RiSparklingLine,
} from "@remixicon/react";
import { toast } from "sonner";
import type { Chapter, Project } from "@novelova/shared-types";
import { Button } from "@/components/ui/button";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { ThemeToggle } from "@/components/theme-toggle";
import {
  downloadChapterAudacityStems,
  rebuildChapterMaster,
} from "@/services/chapters";
import { ChapterProductionStatusPopover } from "../../project-workspace/components/chapter-production-status-popover";

interface StudioTopBarProps {
  project: Project;
  chapters: Chapter[];
  chapter: Chapter;
  onSelectChapter: (chapterId: string) => void;
  onChapterMutate: () => void;
  onOpenGenerate: (segmentScope: "all" | "missing_and_stale") => void;
}

export function StudioTopBar({
  project,
  chapters,
  chapter,
  onSelectChapter,
  onChapterMutate,
  onOpenGenerate,
}: StudioTopBarProps) {
  const [rebuilding, setRebuilding] = useState(false);
  const [exportingStems, setExportingStems] = useState(false);

  const needsMasterRebuild =
    chapter.production_status?.final_master.state === "needs_rebuild" ||
    (chapter.production_status?.final_master.state === "missing" &&
      (chapter.production_status?.speech.missing_count ?? 1) === 0);

  const handleRebuild = async () => {
    if (rebuilding) return;
    setRebuilding(true);
    try {
      await rebuildChapterMaster(project.id, chapter.id);
      toast.success("Chapter master rebuilt from active takes.");
      onChapterMutate();
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to rebuild chapter master.");
    } finally {
      setRebuilding(false);
    }
  };

  const handleExportStems = async () => {
    if (exportingStems) return;
    setExportingStems(true);
    try {
      await downloadChapterAudacityStems(
        project.id,
        chapter.id,
        `chapter_${chapter.chapter_number}_stems.zip`,
      );
      toast.success("Audacity stems ZIP downloaded.");
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to export Audacity stems.");
    } finally {
      setExportingStems(false);
    }
  };

  return (
    <header className="h-12 shrink-0 border-b border-border/80 bg-white dark:bg-[#0c0a09] px-3 sm:px-4 flex items-center justify-between gap-3 select-none">
      {/* Left: Back to Project + Chapter Switcher */}
      <div className="flex items-center gap-2.5 min-w-0">
        <Link
          to={`/projects/${project.id}`}
          className="inline-flex items-center gap-1.5 px-2 py-1 rounded-lg text-xs font-medium text-muted-foreground hover:text-foreground hover:bg-muted transition-colors shrink-0"
          title="Back to Project Script Workspace"
        >
          <RiArrowLeftLine className="h-4 w-4" />
          <span className="hidden sm:inline">Project</span>
        </Link>

        <div className="h-4 w-[1px] bg-border shrink-0" />

        <span className="text-xs font-medium text-muted-foreground truncate max-w-[140px] hidden md:inline">
          {project.title}
        </span>

        <NativeSelect
          value={chapter.id}
          onChange={(e) => onSelectChapter(e.target.value)}
          className="h-8 text-xs font-medium max-w-[240px]"
          aria-label="Select chapter"
        >
          {chapters.map((c) => (
            <NativeSelectOption key={c.id} value={c.id}>
              {`Ch. ${c.chapter_number}: ${c.title}`}
            </NativeSelectOption>
          ))}
        </NativeSelect>

        {chapter.production_status && (
          <ChapterProductionStatusPopover
            projectId={project.id}
            chapterId={chapter.id}
            chapterNumber={chapter.chapter_number}
            status={chapter.production_status}
            onOpenGenerateMissingAndStale={() => onOpenGenerate("missing_and_stale")}
            onOpenGenerateAll={() => onOpenGenerate("all")}
            onVerified={onChapterMutate}
          />
        )}
      </div>

      {/* Right: Rebuild Master + Export Stems + Theme */}
      <div className="flex items-center gap-2 shrink-0">
        <Button
          type="button"
          size="sm"
          variant={needsMasterRebuild ? "default" : "outline"}
          disabled={rebuilding}
          onClick={handleRebuild}
          className="h-8 px-3 text-xs gap-1.5"
          title="Stitch all active segment takes into the playable chapter master WAV on CPU"
        >
          {rebuilding ? (
            <RiLoader4Line className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <RiRefreshLine className="h-3.5 w-3.5" />
          )}
          <span className="hidden sm:inline">
            {needsMasterRebuild ? "Rebuild Master" : "Rebuild Mix"}
          </span>
        </Button>

        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={exportingStems || !chapter.audio_url}
          onClick={handleExportStems}
          className="h-8 px-3 text-xs gap-1.5"
          title="Download multi-track Audacity WAV stems ZIP"
        >
          {exportingStems ? (
            <RiLoader4Line className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <RiEqualizerLine className="h-3.5 w-3.5" />
          )}
          <span className="hidden md:inline">Stems</span>
        </Button>

        <Link
          to="/arena"
          className="inline-flex items-center gap-1.5 h-8 px-2.5 rounded-md border border-border/70 text-xs font-medium text-muted-foreground hover:text-foreground hover:bg-muted transition-colors"
          title="Open Voice & Model A/B Arena"
        >
          <RiSparklingLine className="h-3.5 w-3.5 text-emerald-600 dark:text-emerald-400" />
          <span className="hidden lg:inline">Arena</span>
        </Link>

        <ThemeToggle />
      </div>
    </header>
  );
}
