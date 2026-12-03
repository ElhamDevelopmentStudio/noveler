import { useState, useEffect, useRef, useMemo, useCallback } from "react";
import useSWR from "swr";
import { toast } from "sonner";
import {
  RiBookmarkLine,
  RiBookmarkFill,
  RiMoreFill,
  RiLoader4Line,
  RiScissorsCutLine,
  RiArrowUpLine,
  RiArrowDownLine,
  RiEditLine,
  RiChat1Line,
  RiLightbulbLine,
  RiTerminalBoxLine,
  RiBookOpenLine,
  RiSparklingLine,
  RiCheckLine,
  RiVolumeUpLine,
  RiFileCopyLine,
  RiFileTextLine,
  RiHistoryLine,
  RiSearchLine,
  RiCloseLine,
  RiArrowDownSLine,
  RiArrowLeftSLine,
  RiArrowRightSLine,
  RiUser3Line,
  RiUploadLine,
  RiLink,
  RiPlayFill,
  RiPauseFill,
  RiEqualizerLine,
  RiFocus3Line,
} from "@remixicon/react";
import type {
  Chapter,
  FoleyCue,
  ScriptSegment,
  ScriptSegmentUpdateDto,
  PronunciationRule,
  TaggingJobOptionsDto,
} from "@novelova/shared-types";
import { API_BASE_URL } from "@/services/api-client";
import {
  getCharacters,
  listPronunciationRules,
} from "@/services/character-and-pronunciation";
import {
  updateSegment,
  splitSegment,
  mergeSegment,
  regenerateSegmentAudio,
} from "@/services/chapters";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";
import { SegmentSpeakerPopover } from "./segment-speaker-popover";
import { EmotionProfilePopover } from "./emotion-profile-popover";
import { SegmentSplitDialog } from "./segment-split-dialog";
import { PronunciationQuickPopover } from "./pronunciation-quick-popover";
import { AttachFoleyPopover } from "./attach-foley-popover";
import { SegmentAtmospherePopover } from "./segment-atmosphere-popover";
import { CreateSFXDialog } from "./create-sfx-dialog";
import {
  findVoiceFilterById,
  playAuditionVoiceFilter,
} from "@/lib/voice-filters-data";
import { BookContentReader } from "./book-content-reader";
import { ChapterTagConfirmDialog } from "./chapter-tag-confirm-dialog";
import { ChapterDialoguePreviewDialog } from "./chapter-dialogue-preview-dialog";
import { UrlImportDialog } from "./url-import-dialog";
import { ScrollFade } from "@/components/ui/scroll-fade";
import { CharacterAvatar } from "@/components/ui/character-avatar";
import { useChapterAudio } from "./use-chapter-audio";
import { ChapterAudioPlayer } from "./chapter-audio-player";
import { GenerateAudioDialog } from "./generate-audio-dialog";
import { ChapterProductionStatusPopover } from "./chapter-production-status-popover";

function TakeFreshnessPill({
  freshness,
  reasons,
}: {
  freshness?: ScriptSegment["take_freshness"];
  reasons?: string[];
}) {
  if (freshness === "stale") {
    const tooltip =
      reasons && reasons.length > 0
        ? `Take out of date: ${reasons.join(" · ")}`
        : "Take is out of date with current script or voice settings";
    return (
      <span
        className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-full text-[10px] font-medium bg-amber-50 text-amber-800 dark:bg-amber-950/40 dark:text-amber-300 border border-amber-200/80 dark:border-amber-800/60 select-none"
        title={tooltip}
      >
        <span className="h-1.5 w-1.5 rounded-full bg-amber-500 shrink-0" />
        <span>Stale</span>
      </span>
    );
  }
  if (freshness === "unverified") {
    return (
      <span
        className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-full text-[10px] font-medium bg-neutral-100 text-neutral-600 dark:bg-neutral-800/80 dark:text-neutral-300 border border-neutral-200/80 dark:border-neutral-700/80 select-none"
        title="Legacy take without a source signature — verify or regenerate"
      >
        <span className="h-1.5 w-1.5 rounded-full bg-neutral-400 shrink-0" />
        <span>Unverified</span>
      </span>
    );
  }
  return null;
}

function escapeRegExp(str: string): string {
  return str.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

interface ChapterCanvasProps {
  projectId: string;
  chapter: Chapter | null;
  chapters?: Chapter[];
  onSelectChapter?: (chapterId: string) => void;
  isLoading?: boolean;
  onChapterMutate?: () => void;
  onTagChapter?: (
    chapterId: string,
    options?: Partial<TaggingJobOptionsDto>,
  ) => void | Promise<void>;
  onFormatChapter?: (chapterId: string) => void | Promise<void>;
  onOpenTaggingHistory?: () => void;
  onSaveChapterText?: (chapterId: string, text: string) => Promise<void>;
}

export function ChapterCanvas({
  projectId,
  chapter,
  chapters,
  onSelectChapter,
  isLoading,
  onChapterMutate,
  onTagChapter,
  onFormatChapter,
  onOpenTaggingHistory,
  onSaveChapterText,
}: ChapterCanvasProps) {
  const [activeTab, setActiveTab] = useState<"book_content" | "parsed_chapters">(
    "parsed_chapters",
  );
  const [fontScale, setFontScale] = useState(0); // -1, 0, 1, 2
  const [localSegments, setLocalSegments] = useState<ScriptSegment[]>([]);
  const [generateModalOpen, setGenerateModalOpen] = useState(false);
  const [generateSegmentScope, setGenerateSegmentScope] = useState<
    "all" | "missing_and_stale"
  >("all");

  // Studio Audio Player & Karaoke Synchronization Hook
  const chapterAudio = useChapterAudio(
    projectId,
    chapter?.id ?? null,
    localSegments,
  );

  const scrollContainerRef = useRef<HTMLDivElement>(null);
  const userScrollingRef = useRef(false);
  const userScrollTimeoutRef = useRef<NodeJS.Timeout | null>(null);
  const [isAutoScrollSuspended, setIsAutoScrollSuspended] = useState(false);

  // Listen for user manual wheel / touch scrolling to temporarily pause auto-scroll (avoids scroll fighting)
  useEffect(() => {
    const container = scrollContainerRef.current;
    if (!container) return;

    const handleUserScroll = () => {
      userScrollingRef.current = true;
      setIsAutoScrollSuspended(true);

      if (userScrollTimeoutRef.current) {
        clearTimeout(userScrollTimeoutRef.current);
      }
      userScrollTimeoutRef.current = setTimeout(() => {
        userScrollingRef.current = false;
        setIsAutoScrollSuspended(false);
      }, 4000);
    };

    container.addEventListener("wheel", handleUserScroll, { passive: true });
    container.addEventListener("touchmove", handleUserScroll, { passive: true });

    return () => {
      container.removeEventListener("wheel", handleUserScroll);
      container.removeEventListener("touchmove", handleUserScroll);
      if (userScrollTimeoutRef.current) {
        clearTimeout(userScrollTimeoutRef.current);
      }
    };
  }, []);

  // VoiceStudio-style Smart Viewport Auto-Scroll (no jumping if line is already comfortably visible)
  const scrollToSegmentElement = useCallback((segmentId: string, smooth = true) => {
    const container = scrollContainerRef.current;
    if (!container) return;

    const activeEl = container.querySelector(
      `[data-segment-id="${segmentId}"]`,
    ) as HTMLElement | null;
    if (!activeEl) return;

    const containerRect = container.getBoundingClientRect();
    const activeRect = activeEl.getBoundingClientRect();

    const relTop = activeRect.top - containerRect.top;
    const relBottom = activeRect.bottom - containerRect.top;
    const containerHeight = containerRect.height;

    // 1. In-View Check: If active line is comfortably inside the viewport (15% to 82%), do NOT scroll
    if (relTop >= containerHeight * 0.15 && relBottom <= containerHeight * 0.82) {
      return;
    }

    // 2. Natural eye-line smooth scroll: position line at ~28% from the top
    const targetScrollTop = container.scrollTop + relTop - containerHeight * 0.28;
    container.scrollTo({
      top: Math.max(0, targetScrollTop),
      behavior: smooth ? "smooth" : "auto",
    });
  }, []);

  // Sync active segment scroll when audio advances
  useEffect(() => {
    if (
      !chapterAudio.autoScroll ||
      !chapterAudio.activeSegmentId ||
      !scrollContainerRef.current ||
      userScrollingRef.current
    ) {
      return;
    }

    scrollToSegmentElement(chapterAudio.activeSegmentId, true);
  }, [chapterAudio.activeSegmentId, chapterAudio.autoScroll, scrollToSegmentElement]);

  // Next / Previous Chapter determination
  const currentChapterIndex = useMemo(() => {
    if (!chapters || !chapter) return -1;
    return chapters.findIndex((c) => c.id === chapter.id);
  }, [chapters, chapter]);

  const prevChapter = useMemo(() => {
    if (!chapters || currentChapterIndex <= 0) return null;
    return chapters[currentChapterIndex - 1];
  }, [chapters, currentChapterIndex]);

  const nextChapter = useMemo(() => {
    if (
      !chapters ||
      currentChapterIndex === -1 ||
      currentChapterIndex >= chapters.length - 1
    )
      return null;
    return chapters[currentChapterIndex + 1];
  }, [chapters, currentChapterIndex]);

  // Inline editing state
  const [editingSegmentId, setEditingSegmentId] = useState<string | null>(null);
  const [editingText, setEditingText] = useState("");
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  // Split dialog state
  const [splitDialogOpen, setSplitDialogOpen] = useState(false);
  const [splitTargetSegment, setSplitTargetSegment] = useState<ScriptSegment | null>(null);

  // Canvas Selection Quick-Action State (Pronunciation & Foley SFX)
  const [selectionState, setSelectionState] = useState<{
    phrase: string;
    rect: { top: number; left: number; width: number; height: number };
    segmentId?: string | null;
  } | null>(null);
  const [quickPopoverOpen, setQuickPopoverOpen] = useState(false);
  const [quickPopoverPhrase, setQuickPopoverPhrase] = useState("");
  const [quickPopoverPosition, setQuickPopoverPosition] = useState<{
    top: number;
    left: number;
  } | null>(null);

  // Canvas Foley SFX Quick-Action State
  const [foleyPopoverOpen, setFoleyPopoverOpen] = useState(false);
  const [foleyTargetPhrase, setFoleyTargetPhrase] = useState("");
  const [foleyTargetSegmentId, setFoleyTargetSegmentId] = useState<string | null>(null);
  const [foleyEditingCue, setFoleyEditingCue] = useState<FoleyCue | null>(null);
  const [foleyPopoverPosition, setFoleyPopoverPosition] = useState<{
    top: number;
    left: number;
  } | null>(null);

  // Atmosphere Ambience Popover State
  const [atmospherePopoverOpen, setAtmospherePopoverOpen] = useState(false);
  const [atmosphereTargetSegment, setAtmosphereTargetSegment] = useState<ScriptSegment | null>(null);

  // Global SFX quick create modal trigger
  const [createSFXOpen, setCreateSFXOpen] = useState(false);
  const [createSFXCategory, setCreateSFXCategory] = useState<"foley" | "atmosphere">("foley");

  // Inline audio preview state for Foley & Atmosphere
  const [activeInlineAudio, setActiveInlineAudio] = useState<{
    key: string;
    audio: HTMLAudioElement;
  } | null>(null);

  // Action status notification
  const [actionNotice, setActionNotice] = useState<string | null>(null);
  const [optionsMenuOpen, setOptionsMenuOpen] = useState(false);
  const [bookmarkedChapterIds, setBookmarkedChapterIds] = useState<string[]>(() => {
    try {
      const raw = localStorage.getItem(`novelova:bookmarks:${projectId}`);
      return raw ? (JSON.parse(raw) as string[]) : [];
    } catch {
      return [];
    }
  });
  const isBookmarked = Boolean(chapter?.id && bookmarkedChapterIds.includes(chapter.id));
  const toggleBookmark = () => {
    if (!chapter?.id) return;
    setBookmarkedChapterIds((prev) => {
      const exists = prev.includes(chapter.id);
      const next = exists ? prev.filter((id) => id !== chapter.id) : [...prev, chapter.id];
      try {
        localStorage.setItem(`novelova:bookmarks:${projectId}`, JSON.stringify(next));
      } catch {
        // ignore storage quota errors
      }
      showNotification(exists ? "Bookmark removed" : "Chapter bookmarked");
      return next;
    });
  };
  const [tagConfirmDialogOpen, setTagConfirmDialogOpen] = useState(false);
  const [dialoguePreviewOpen, setDialoguePreviewOpen] = useState(false);

  // Draft canvas state (for empty chapters or raw text editing)
  const [draftText, setDraftText] = useState("");
  const [isDraftMode, setIsDraftMode] = useState(false);
  const [isSavingDraft, setIsSavingDraft] = useState(false);
  const [urlImportOpen, setUrlImportOpen] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  // Reset draft state when active chapter changes
  useEffect(() => {
    setDraftText("");
    setIsDraftMode(false);
  }, [chapter?.id]);

  const draftWords = useMemo(() => {
    return draftText.trim().split(/\s+/).filter(Boolean).length;
  }, [draftText]);

  const handleFileSelect = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = (event) => {
      const content = event.target?.result as string;
      if (content) {
        setDraftText(content);
        showNotification(`Loaded ${file.name} into chapter draft`);
      }
    };
    reader.readAsText(file);
    e.target.value = "";
  };

  const handleSaveDraft = async () => {
    if (!chapter || !draftText.trim() || isSavingDraft) return;
    setIsSavingDraft(true);
    try {
      if (onSaveChapterText) {
        await onSaveChapterText(chapter.id, draftText);
      }
      setIsDraftMode(false);
      setDraftText("");
      showNotification("Chapter script saved and parsed into speech segments");
      onChapterMutate?.();
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to save chapter text");
    } finally {
      setIsSavingDraft(false);
    }
  };

  // Search & Filter state
  const [searchBarOpen, setSearchBarOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [selectedDelivery, setSelectedDelivery] = useState<
    "all" | "dialogue" | "narration" | "thought" | "system" | "unassigned"
  >("all");
  const [selectedSpeaker, setSelectedSpeaker] = useState<string | null>(null);
  const searchInputRef = useRef<HTMLInputElement>(null);

  // Keyboard shortcut listener for Cmd+F / Ctrl+F search toggle
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "f") {
        e.preventDefault();
        setSearchBarOpen((prev) => {
          const next = !prev;
          if (next) {
            setTimeout(() => {
              searchInputRef.current?.focus();
              searchInputRef.current?.select();
            }, 50);
          }
          return next;
        });
      } else if (e.key === "Escape" && searchBarOpen) {
        if (searchQuery) {
          setSearchQuery("");
        } else {
          setSearchBarOpen(false);
        }
      }
    };

    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [searchBarOpen, searchQuery]);

  // Computed speaker line counts in this chapter
  const chapterSpeakers = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const seg of localSegments) {
      const isSys =
        seg.delivery_type === "system_prompt" ||
        seg.speaker === "System / Interface";
      const isTho =
        seg.delivery_type === "internal_thought" ||
        Boolean(seg.is_internal_thought);
      const isDia =
        !isSys &&
        !isTho &&
        (seg.delivery_type === "dialogue" || Boolean(seg.is_dialogue)) &&
        seg.speaker?.toLowerCase() !== "narrator";

      const spk = seg.speaker?.trim() || (isDia ? "Unassigned" : "Narrator");
      counts[spk] = (counts[spk] || 0) + 1;
    }
    return counts;
  }, [localSegments]);

  // Computed delivery mode counts
  const deliveryCounts = useMemo(() => {
    let dialogue = 0;
    let narration = 0;
    let thought = 0;
    let system = 0;
    let unassigned = 0;

    for (const seg of localSegments) {
      const isSys =
        seg.delivery_type === "system_prompt" ||
        seg.speaker === "System / Interface";
      const isTho =
        seg.delivery_type === "internal_thought" ||
        Boolean(seg.is_internal_thought);
      const isDia =
        !isSys &&
        !isTho &&
        (seg.delivery_type === "dialogue" || Boolean(seg.is_dialogue)) &&
        seg.speaker?.toLowerCase() !== "narrator";

      if (isSys) system++;
      else if (isTho) thought++;
      else if (isDia) {
        dialogue++;
        if (!seg.speaker || seg.speaker === "Unassigned") unassigned++;
      } else {
        narration++;
      }
    }

    return {
      all: localSegments.length,
      dialogue,
      narration,
      thought,
      system,
      unassigned,
    };
  }, [localSegments]);

  // Filtered segments based on search & delivery / speaker filters
  const filteredSegments = useMemo(() => {
    const query = searchQuery.trim().toLowerCase();

    return localSegments.filter((seg) => {
      const isSys =
        seg.delivery_type === "system_prompt" ||
        seg.speaker === "System / Interface";
      const isTho =
        seg.delivery_type === "internal_thought" ||
        Boolean(seg.is_internal_thought);
      const isDia =
        !isSys &&
        !isTho &&
        (seg.delivery_type === "dialogue" || Boolean(seg.is_dialogue)) &&
        seg.speaker?.toLowerCase() !== "narrator";

      // 1. Delivery Filter
      if (selectedDelivery === "dialogue" && !isDia) return false;
      if (selectedDelivery === "narration" && (isDia || isTho || isSys))
        return false;
      if (selectedDelivery === "thought" && !isTho) return false;
      if (selectedDelivery === "system" && !isSys) return false;
      if (
        selectedDelivery === "unassigned" &&
        (!isDia || (Boolean(seg.speaker) && seg.speaker !== "Unassigned"))
      )
        return false;

      // 2. Speaker Filter
      if (selectedSpeaker !== null) {
        const segSpk = seg.speaker?.trim() || (isDia ? "Unassigned" : "Narrator");
        if (segSpk.toLowerCase() !== selectedSpeaker.toLowerCase()) return false;
      }

      // 3. Search Query
      if (query) {
        const textMatches = seg.text.toLowerCase().includes(query);
        const speakerMatches = seg.speaker
          ? seg.speaker.toLowerCase().includes(query)
          : false;
        const emotionMatches =
          (seg.emotion && seg.emotion.toLowerCase().includes(query)) ||
          (seg.emotion_profile?.label &&
            seg.emotion_profile.label.toLowerCase().includes(query));
        if (!textMatches && !speakerMatches && !emotionMatches) return false;
      }

      return true;
    });
  }, [localSegments, searchQuery, selectedDelivery, selectedSpeaker]);

  const isFilterActive = Boolean(
    searchQuery.trim() ||
      selectedDelivery !== "all" ||
      selectedSpeaker !== null,
  );

  const clearAllFilters = () => {
    setSearchQuery("");
    setSelectedDelivery("all");
    setSelectedSpeaker(null);
  };

  const totalDialogueCount = useMemo(
    () => localSegments.filter((s) => s.is_dialogue).length,
    [localSegments],
  );

  const taggedDialogueCount = useMemo(
    () =>
      localSegments.filter(
        (s) => s.is_dialogue && Boolean(s.speaker && s.speaker !== "Narrator"),
      ).length,
    [localSegments],
  );

  const isChapterAlreadyTagged = taggedDialogueCount > 0;

  // Fetch project characters for speaker reassignments
  const { data: charData, mutate: mutateCharacters } = useSWR(
    projectId ? `/projects/${projectId}/characters` : null,
    () => getCharacters(projectId),
  );
  const characters = useMemo(() => charData?.characters || [], [charData?.characters]);

  // O(1) character lookup maps (avoids O(N*M) scans across 500+ segment rows per render)
  const { characterByIdMap, characterByNameMap } = useMemo(() => {
    const byId = new Map<string, (typeof characters)[number]>();
    const byName = new Map<string, (typeof characters)[number]>();
    for (const c of characters) {
      byId.set(c.id, c);
      if (c.name) byName.set(c.name.toLowerCase(), c);
    }
    return { characterByIdMap: byId, characterByNameMap: byName };
  }, [characters]);

  // Character gender & avatar initials helpers for balanced visual identity
  const getCharacterGender = (
    speakerName?: string | null,
  ): "female" | "male" | "neutral" => {
    if (!speakerName) return "neutral";
    const lower = speakerName.toLowerCase();
    const char = characterByNameMap.get(lower);
    if (char && char.gender) {
      const g = char.gender.toLowerCase();
      if (g === "female") return "female";
      if (g === "male") return "male";
    }
    if (lower.includes("female")) return "female";
    if (lower.includes("male")) return "male";
    return "neutral";
  };

  const getInitials = (name: string): string => {
    const parts = name.trim().split(/\s+/);
    if (parts.length >= 2) {
      return `${parts[0][0]}${parts[parts.length - 1][0]}`.toUpperCase();
    }
    return (name.slice(0, 2) || "CH").toUpperCase();
  };

  // Fetch active pronunciation rules for canvas visual indicators and popover sync
  const { data: pronunciationRules = [], mutate: mutatePronunciationRules } = useSWR(
    projectId ? `/projects/${projectId}/pronunciation` : null,
    () => listPronunciationRules(projectId),
  );

  // Sync local segments from chapter prop
  useEffect(() => {
    if (chapter?.segments) {
      setLocalSegments(chapter.segments);
    } else {
      setLocalSegments([]);
    }
  }, [chapter?.segments]);

  // Merge audio_url from chapterAudio.alignments into localSegments in O(N) via Maps
  useEffect(() => {
    if (!chapterAudio.alignments || chapterAudio.alignments.length === 0) return;
    const alignMap = new Map(chapterAudio.alignments.map((a) => [a.segment_id, a]));
    const chapterSegMap = new Map((chapter?.segments || []).map((s) => [s.id, s]));
    setLocalSegments((prev) => {
      let changed = false;
      const updated = prev.map((seg) => {
        const align = alignMap.get(seg.id);
        const chapterSeg = chapterSegMap.get(seg.id);
        const actualTakeUrl = align?.audio_url || chapterSeg?.audio_url || null;

        if (actualTakeUrl && seg.audio_url !== actualTakeUrl) {
          changed = true;
          return {
            ...seg,
            audio_url: actualTakeUrl,
            duration_ms: align?.duration_ms || seg.duration_ms,
            audio_status: "complete",
          };
        } else if (!actualTakeUrl && seg.audio_url) {
          changed = true;
          return {
            ...seg,
            audio_url: null,
            audio_status: chapterSeg?.audio_status || "pending",
          };
        }
        return seg;
      });
      return changed ? updated : prev;
    });
  }, [chapterAudio.alignments, chapter?.segments]);

  // Focus textarea when editing starts
  useEffect(() => {
    if (editingSegmentId && textareaRef.current) {
      textareaRef.current.focus();
      textareaRef.current.select();
    }
  }, [editingSegmentId]);

  const showNotification = (msg: string) => {
    setActionNotice(msg);
    setTimeout(() => {
      setActionNotice(null);
    }, 2500);
  };

  const handleCopyChapterScript = () => {
    if (!localSegments || localSegments.length === 0) return;
    const text = localSegments.map((s) => s.text).join("\n\n");
    navigator.clipboard.writeText(text);
    showNotification("Chapter script copied to clipboard");
    setOptionsMenuOpen(false);
  };

  const increaseFontSize = () => {
    setFontScale((prev) => Math.min(2, prev + 1));
  };

  const decreaseFontSize = () => {
    setFontScale((prev) => Math.max(-1, prev - 1));
  };

  const getFontSizeClass = () => {
    switch (fontScale) {
      case -1:
        return "text-[15px] leading-[1.7]";
      case 1:
        return "text-[18px] leading-[1.85]";
      case 2:
        return "text-[20px] leading-[1.9]";
      default:
        return "text-[16.5px] leading-[1.8]";
    }
  };

  // Segment Mutation Handlers
  const handleUpdateSegment = async (
    segmentId: string,
    payload: ScriptSegmentUpdateDto,
  ) => {
    // Optimistic local update
    setLocalSegments((prev) =>
      prev.map((seg) => {
        if (seg.id !== segmentId) return seg;
        return {
          ...seg,
          ...(payload.text !== undefined ? { text: payload.text || "" } : {}),
          ...(payload.speaker !== undefined ? { speaker: payload.speaker } : {}),
          ...(payload.speaker_gender !== undefined
            ? { speaker_gender: payload.speaker_gender }
            : {}),
          ...(payload.delivery_type !== undefined
            ? { delivery_type: payload.delivery_type || undefined }
            : {}),
          ...(payload.emotion !== undefined ? { emotion: payload.emotion } : {}),
          ...(payload.emotion_profile !== undefined
            ? { emotion_profile: payload.emotion_profile }
            : {}),
          ...(payload.character_id !== undefined
            ? { character_id: payload.character_id }
            : {}),
          ...(payload.is_dialogue !== undefined
            ? { is_dialogue: Boolean(payload.is_dialogue) }
            : {}),
          ...(payload.is_internal_thought !== undefined
            ? { is_internal_thought: Boolean(payload.is_internal_thought) }
            : {}),
          ...(payload.voice_filter_id !== undefined
            ? { voice_filter_id: payload.voice_filter_id }
            : {}),
        };
      }),
    );

    try {
      await updateSegment(projectId, segmentId, payload);
      showNotification("Segment updated");
      onChapterMutate?.();
    } catch (err: unknown) {
      showNotification(err instanceof Error ? err.message : "Failed to update segment");
      onChapterMutate?.();
    }
  };

  const startInlineEdit = (segment: ScriptSegment) => {
    setSelectionState(null);
    setEditingSegmentId(segment.id);
    setEditingText(segment.text);
  };

  const saveInlineEdit = async () => {
    if (!editingSegmentId) return;
    const trimmed = editingText.trim();
    const current = localSegments.find((s) => s.id === editingSegmentId);
    if (!trimmed || trimmed === current?.text) {
      setEditingSegmentId(null);
      return;
    }
    const targetId = editingSegmentId;
    setEditingSegmentId(null);
    await handleUpdateSegment(targetId, { text: trimmed });
  };

  const cancelInlineEdit = () => {
    setEditingSegmentId(null);
  };

  const openSplitDialog = (segment: ScriptSegment) => {
    setSplitTargetSegment(segment);
    setSplitDialogOpen(true);
  };

  const handleConfirmSplit = async (segmentId: string, splitIndex: number) => {
    try {
      await splitSegment(projectId, segmentId, splitIndex);
      showNotification("Segment split successfully");
      onChapterMutate?.();
    } catch (err: unknown) {
      showNotification(err instanceof Error ? err.message : "Failed to split segment");
    }
  };

  const handleMergeSegment = async (
    segmentId: string,
    direction: "next" | "previous",
  ) => {
    try {
      await mergeSegment(projectId, segmentId, direction);
      showNotification(`Merged with ${direction} segment`);
      onChapterMutate?.();
    } catch (err: unknown) {
      showNotification(err instanceof Error ? err.message : "Failed to merge segment");
    }
  };

  const [regeneratingSegmentId, setRegeneratingSegmentId] = useState<string | null>(null);

  const handleRegenerateSegmentAudio = async (segmentId: string) => {
    if (!projectId || !chapter || regeneratingSegmentId) return;
    setRegeneratingSegmentId(segmentId);
    try {
      const res = await regenerateSegmentAudio(projectId, segmentId, {});
      showNotification("Surgical take synthesized for line!");
      setLocalSegments((prev) =>
        prev.map((seg) => {
          if (seg.id !== segmentId) return seg;
          return {
            ...seg,
            audio_url: res.audio_url,
            duration_ms: res.duration_ms,
            audio_status: "complete",
          };
        }),
      );
      await chapterAudio.mutateAudioStream();
      onChapterMutate?.();
      chapterAudio.auditionTake(segmentId, res.audio_url);
    } catch (err: unknown) {
      showNotification(
        err instanceof Error ? err.message : "Failed to synthesize line take",
      );
    } finally {
      setRegeneratingSegmentId(null);
    }
  };

  // Text selection handler for Canvas Pronunciation Quick-Action
  const handleMouseUp = () => {
    if (editingSegmentId || activeTab === "book_content") return;

    setTimeout(() => {
      const selection = window.getSelection();
      if (!selection || selection.isCollapsed) {
        setSelectionState(null);
        return;
      }

      const text = selection.toString().trim();
      // Strip leading and trailing quotes or punctuation from selection
      const cleaned = text.replace(/^[“”"’'(\s]+|[“”"’'),\.?!;:—\s]+$/g, "");
      if (cleaned.length < 2 || cleaned.length > 80) {
        setSelectionState(null);
        return;
      }

      const anchorNode = selection.anchorNode;
      if (!scrollContainerRef.current || !anchorNode) {
        setSelectionState(null);
        return;
      }

      if (!scrollContainerRef.current.contains(anchorNode)) {
        setSelectionState(null);
        return;
      }

      try {
        const range = selection.getRangeAt(0);
        const rect = range.getBoundingClientRect();
        if (rect.width > 0 && rect.height > 0) {
          // Detect containing segment ID
          let segmentId: string | null = null;
          let currNode: Node | null = anchorNode;
          while (currNode && currNode !== scrollContainerRef.current) {
            if (currNode instanceof HTMLElement && currNode.dataset.segmentId) {
              segmentId = currNode.dataset.segmentId;
              break;
            }
            currNode = currNode.parentNode;
          }

          setSelectionState({
            phrase: cleaned,
            rect: {
              top: rect.top,
              left: rect.left,
              width: rect.width,
              height: rect.height,
            },
            segmentId,
          });
        }
      } catch {
        setSelectionState(null);
      }
    }, 15);
  };

  const handleScroll = () => {
    if (selectionState && !quickPopoverOpen && !foleyPopoverOpen) {
      setSelectionState(null);
    }
  };

  const handleOpenPopoverForExistingRule = (
    rule: PronunciationRule,
    rect: DOMRect,
  ) => {
    setQuickPopoverPhrase(rule.phrase);
    setQuickPopoverPosition({
      top: rect.top,
      left: rect.left + rect.width / 2,
    });
    setQuickPopoverOpen(true);
    setSelectionState(null);
  };

  // Memoized search regex & pronunciation matcher (avoids recompiling RegExp 500+ times per render)
  const searchSplitRegex = useMemo(() => {
    const q = searchQuery.trim();
    if (!q) return null;
    try {
      return new RegExp(`(${escapeRegExp(q)})`, "gi");
    } catch {
      return null;
    }
  }, [searchQuery]);

  const { pronPattern, pronRuleByPhrase } = useMemo(() => {
    const activeRules = (pronunciationRules || []).filter(
      (r) => r.is_active !== false && r.phrase.trim().length > 0,
    );
    if (activeRules.length === 0) {
      return { pronPattern: null as RegExp | null, pronRuleByPhrase: new Map<string, PronunciationRule>() };
    }
    const sortedRules = [...activeRules].sort(
      (a, b) => b.phrase.length - a.phrase.length,
    );
    const ruleMap = new Map<string, PronunciationRule>();
    for (const r of sortedRules) {
      const key = r.phrase.toLowerCase();
      if (!ruleMap.has(key)) ruleMap.set(key, r);
    }
    try {
      const pattern = new RegExp(
        `(${sortedRules.map((r) => `\\b${escapeRegExp(r.phrase)}\\b`).join("|")})`,
        "gi",
      );
      return { pronPattern: pattern, pronRuleByPhrase: ruleMap };
    } catch {
      return { pronPattern: null as RegExp | null, pronRuleByPhrase: ruleMap };
    }
  }, [pronunciationRules]);

  // Highlight search query occurrences (uses odd capture-group indices instead of stateful /g regex.test)
  const highlightSearch = (text: string) => {
    if (!searchSplitRegex) return text;
    const subparts = text.split(searchSplitRegex);
    if (subparts.length <= 1) return text;
    return subparts.map((sp, i) =>
      i % 2 === 1 ? (
        <mark
          key={i}
          className="bg-amber-300/50 dark:bg-amber-400/35 text-neutral-900 dark:text-neutral-100 rounded-xs px-0.5 font-medium"
        >
          {sp}
        </mark>
      ) : (
        sp
      ),
    );
  };

  // Highlighting matching active pronunciation overrides in segment paragraphs
  const renderSegmentText = (segText: string) => {
    if (!pronPattern) {
      return highlightSearch(segText);
    }

    const parts = segText.split(pronPattern);
    if (parts.length <= 1) return highlightSearch(segText);

    return parts.map((part, index) => {
      const matched = index % 2 === 1 ? pronRuleByPhrase.get(part.toLowerCase()) : undefined;

      if (matched) {
        return (
          <span
            key={index}
            onClick={(e) => {
              e.stopPropagation();
              handleOpenPopoverForExistingRule(
                matched,
                e.currentTarget.getBoundingClientRect(),
              );
            }}
            className="cursor-pointer border-b-2 border-dotted border-primary/80 hover:border-primary text-neutral-900 dark:text-neutral-100 hover:text-primary transition-colors bg-primary/10 hover:bg-primary/20 rounded-xs px-0.5 inline-flex items-center gap-0.5 group/pron"
            title={`Phonetic rule: "${matched.phrase}" → "${matched.replacement}" (Click to edit)`}
          >
            <span>{part}</span>
            <span className="text-[10px] text-primary/80 group-hover/pron:text-primary font-mono select-none">
              🗣️
            </span>
          </span>
        );
      }
      return highlightSearch(part);
    });
  };

  // Clean up inline SFX preview audio on unmount or chapter change
  useEffect(() => {
    return () => {
      if (activeInlineAudio) {
        activeInlineAudio.audio.pause();
      }
    };
  }, [activeInlineAudio]);

  // Audio preview playback for inline Foley cues and Atmosphere
  const playInlineSFXPreview = (key: string, audioUrl: string, volume: number = 1.0) => {
    if (activeInlineAudio?.key === key) {
      activeInlineAudio.audio.pause();
      setActiveInlineAudio(null);
      return;
    }
    if (activeInlineAudio) {
      activeInlineAudio.audio.pause();
    }
    const audio = new Audio(audioUrl);
    audio.volume = Math.max(0, Math.min(1, volume));
    audio.onended = () => setActiveInlineAudio(null);
    audio.onerror = () => setActiveInlineAudio(null);
    audio.play().catch(() => setActiveInlineAudio(null));
    setActiveInlineAudio({ key, audio });
  };

  const handleAttachFoleyCue = async (cue: FoleyCue) => {
    if (!foleyTargetSegmentId) return;
    const seg = localSegments.find((s) => s.id === foleyTargetSegmentId);
    if (!seg) return;

    const existingCues = Array.isArray(seg.sfx_cues) ? [...seg.sfx_cues] : [];
    const cueIndex = existingCues.findIndex((c) => c.id === cue.id);
    let updatedCues: FoleyCue[];
    if (cueIndex >= 0) {
      updatedCues = existingCues.map((c, i) => (i === cueIndex ? cue : c));
    } else {
      updatedCues = [...existingCues, cue];
    }

    setLocalSegments((prev) =>
      prev.map((s) => (s.id === foleyTargetSegmentId ? { ...s, sfx_cues: updatedCues } : s)),
    );

    try {
      await updateSegment(projectId, foleyTargetSegmentId, { sfx_cues: updatedCues });
      showNotification(`Attached Foley SFX "${cue.sfx_name}" to "${cue.target_text}"`);
      onChapterMutate?.();
    } catch {
      showNotification("Failed to save Foley sound cue");
    }
  };

  const handleRemoveFoleyCue = async (segmentId: string, cueId: string) => {
    const seg = localSegments.find((s) => s.id === segmentId);
    if (!seg) return;
    const existingCues = Array.isArray(seg.sfx_cues) ? [...seg.sfx_cues] : [];
    const updatedCues = existingCues.filter((c) => c.id !== cueId);

    setLocalSegments((prev) =>
      prev.map((s) => (s.id === segmentId ? { ...s, sfx_cues: updatedCues } : s)),
    );

    try {
      await updateSegment(projectId, segmentId, { sfx_cues: updatedCues });
      showNotification("Foley SFX cue removed");
      onChapterMutate?.();
    } catch {
      showNotification("Failed to remove Foley sound cue");
    }
  };

  // Rendering segment text with both phonetic pronunciation overrides and inline Foley cues
  const renderSegmentTextWithCues = (seg: ScriptSegment) => {
    const cues = (seg.sfx_cues || []).filter((c) => c && c.target_text && c.target_text.trim());
    if (cues.length === 0) {
      return renderSegmentText(seg.text);
    }

    const sortedCues = [...cues].sort((a, b) => b.target_text.length - a.target_text.length);

    try {
      const pattern = new RegExp(
        `(${sortedCues.map((c) => escapeRegExp(c.target_text)).join("|")})`,
        "gi",
      );
      const parts = seg.text.split(pattern);

      return parts.map((part, index) => {
        const matchedCue = sortedCues.find(
          (c) => c.target_text.toLowerCase() === part.toLowerCase(),
        );

        if (matchedCue) {
          const isCuePlaying = activeInlineAudio?.key === matchedCue.id;
          if (matchedCue.action === "replace") {
            return (
              <span
                key={`cue-${matchedCue.id}-${index}`}
                className="inline-flex items-center gap-1 mx-1 px-1.5 py-0.5 rounded-md text-[11px] font-semibold bg-amber-500/15 dark:bg-amber-500/25 text-amber-950 dark:text-amber-200 border border-amber-500/30 select-none align-baseline group/cue shadow-2xs"
                title={`Foley SFX: ${matchedCue.sfx_name} (${Math.round((matchedCue.volume ?? 1) * 100)}% vol) - Click to edit`}
              >
                <span
                  onClick={(e) => {
                    e.stopPropagation();
                    setFoleyTargetPhrase(matchedCue.target_text);
                    setFoleyTargetSegmentId(seg.id);
                    setFoleyEditingCue(matchedCue);
                    const rect = e.currentTarget.getBoundingClientRect();
                    setFoleyPopoverPosition({
                      top: rect.top,
                      left: rect.left + rect.width / 2,
                    });
                    setFoleyPopoverOpen(true);
                  }}
                  className="cursor-pointer hover:underline flex items-center gap-1"
                >
                  <RiVolumeUpLine className="w-3 h-3 inline-block shrink-0" />
                  <span className="font-mono text-amber-800 dark:text-amber-300">"{part}"</span>
                  <span className="text-[10px] text-amber-700/80 dark:text-amber-400/80 font-normal">
                    → {matchedCue.sfx_name}
                  </span>
                </span>

                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    playInlineSFXPreview(matchedCue.id, matchedCue.audio_url, matchedCue.volume ?? 1.0);
                  }}
                  className="w-4 h-4 rounded-full bg-amber-500 text-white flex items-center justify-center hover:scale-110 active:scale-95 transition-transform cursor-pointer ml-0.5 shrink-0"
                  title={isCuePlaying ? "Stop audition" : "Audition Foley SFX"}
                >
                  {isCuePlaying ? (
                    <RiPauseFill className="w-2.5 h-2.5 fill-current" />
                  ) : (
                    <RiPlayFill className="w-2.5 h-2.5 fill-current ml-0.5" />
                  )}
                </button>

                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    handleRemoveFoleyCue(seg.id, matchedCue.id);
                  }}
                  className="text-amber-700/60 dark:text-amber-400/60 hover:text-rose-600 dark:hover:text-rose-400 p-0.5 transition-colors cursor-pointer"
                  title="Remove cue"
                >
                  <RiCloseLine className="w-3 h-3" />
                </button>
              </span>
            );
          } else {
            return (
              <span key={`after-wrap-${matchedCue.id}-${index}`}>
                {renderSegmentText(part)}
                <span
                  className="inline-flex items-center gap-1 mx-1 px-1.5 py-0.5 rounded-md text-[10px] font-semibold bg-amber-500/10 dark:bg-amber-500/20 text-amber-900 dark:text-amber-200 border border-amber-500/25 select-none align-baseline group/cue"
                  title={`Plays Foley SFX: ${matchedCue.sfx_name} immediately after "${part}"`}
                >
                  <span
                    onClick={(e) => {
                      e.stopPropagation();
                      setFoleyTargetPhrase(matchedCue.target_text);
                      setFoleyTargetSegmentId(seg.id);
                      setFoleyEditingCue(matchedCue);
                      const rect = e.currentTarget.getBoundingClientRect();
                      setFoleyPopoverPosition({
                        top: rect.top,
                        left: rect.left + rect.width / 2,
                      });
                      setFoleyPopoverOpen(true);
                    }}
                    className="cursor-pointer hover:underline flex items-center gap-1"
                  >
                    <RiVolumeUpLine className="w-3 h-3 inline-block shrink-0" />
                    <span className="text-[10px] font-medium text-amber-800 dark:text-amber-300">
                      [{matchedCue.sfx_name}]
                    </span>
                  </span>

                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      playInlineSFXPreview(matchedCue.id, matchedCue.audio_url, matchedCue.volume ?? 1.0);
                    }}
                    className="w-3.5 h-3.5 rounded-full bg-amber-500 text-white flex items-center justify-center hover:scale-110 active:scale-95 transition-transform cursor-pointer ml-0.5 shrink-0"
                    title={isCuePlaying ? "Stop audition" : "Audition Foley SFX"}
                  >
                    {isCuePlaying ? (
                      <RiPauseFill className="w-2 h-2 fill-current" />
                    ) : (
                      <RiPlayFill className="w-2 h-2 fill-current ml-0.5" />
                    )}
                  </button>

                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      handleRemoveFoleyCue(seg.id, matchedCue.id);
                    }}
                    className="text-amber-700/60 dark:text-amber-400/60 hover:text-rose-600 dark:hover:text-rose-400 transition-colors cursor-pointer"
                    title="Remove cue"
                  >
                    <RiCloseLine className="w-3 h-3" />
                  </button>
                </span>
              </span>
            );
          }
        }

        return <span key={index}>{renderSegmentText(part)}</span>;
      });
    } catch {
      return renderSegmentText(seg.text);
    }
  };

  if (isLoading) {
    return (
      <div className="w-full h-full flex-1 min-h-0 flex flex-col items-center justify-center p-12 bg-white dark:bg-[#0c0d10]">
        <RiLoader4Line className="h-6 w-6 animate-spin text-neutral-400 dark:text-neutral-500 mb-2" />
        <span className="shimmer-text text-xs text-neutral-400 dark:text-neutral-500 font-medium">
          Loading chapter content...
        </span>
      </div>
    );
  }

  if (!chapter) {
    return (
      <div className="w-full h-full flex-1 min-h-0 flex flex-col items-center justify-center p-12 bg-white dark:bg-[#0c0d10] text-center">
        <p className="text-sm text-neutral-400 dark:text-neutral-500">
          Select a chapter from the top navigation
        </p>
      </div>
    );
  }

  return (
    <div className="w-full h-full flex-1 min-h-0 flex flex-col bg-white dark:bg-[#0c0d10] overflow-hidden relative">
      {/* Toast Notification Banner */}
      {actionNotice && (
        <div className="absolute top-14 left-1/2 -translate-x-1/2 z-50 bg-neutral-900 dark:bg-neutral-100 text-white dark:text-neutral-900 px-3.5 py-1.5 rounded-full text-xs font-semibold shadow-lg flex items-center gap-1.5 animate-in fade-in zoom-in-95">
          <RiCheckLine className="h-3.5 w-3.5" />
          <span>{actionNotice}</span>
        </div>
      )}

      {/* Top Tabs Header: Book content vs Parsed chapters */}
      <div className="px-4 sm:px-6 border-b border-border/70 flex items-center justify-between select-none bg-white dark:bg-[#0c0a09]">
        <div className="flex items-center gap-6">
          <button
            type="button"
            onClick={() => setActiveTab("book_content")}
            className={`py-3 text-xs font-medium tracking-tight transition-colors duration-150 border-b-2 -mb-[1px] cursor-pointer ${
              activeTab === "book_content"
                ? "border-neutral-950 dark:border-white text-neutral-950 dark:text-white font-semibold"
                : "border-transparent text-muted-foreground hover:text-foreground"
            }`}
          >
            Book content
          </button>

          <button
            type="button"
            onClick={() => setActiveTab("parsed_chapters")}
            className={`py-3 text-xs font-medium tracking-tight transition-colors duration-150 border-b-2 -mb-[1px] cursor-pointer ${
              activeTab === "parsed_chapters"
                ? "border-neutral-950 dark:border-white text-neutral-950 dark:text-white font-semibold"
                : "border-transparent text-muted-foreground hover:text-foreground"
            }`}
          >
            Parsed chapters
          </button>
        </div>
      </div>

      {/* Subheader Action Strip (ElevenLabs Audiobooks clean single-row strip) */}
      <div className="px-4 sm:px-6 py-2 border-b border-border/60 flex items-center justify-between gap-2 min-w-0 bg-white dark:bg-[#0c0a09] select-none">
        <div className="flex items-center gap-2.5 min-w-0 flex-1">
          <span
            className="text-xs font-semibold text-neutral-800 dark:text-neutral-200 truncate"
            title={chapter.title}
          >
            {chapter.title}
          </span>

          {/* Unified Chapter Production Status Pill (ElevenLabs + Linear pattern) */}
          {chapter.production_status && (
            <ChapterProductionStatusPopover
              projectId={projectId}
              chapterId={chapter.id}
              chapterNumber={chapter.chapter_number}
              status={chapter.production_status}
              onOpenGenerateMissingAndStale={() => {
                setGenerateSegmentScope("missing_and_stale");
                setGenerateModalOpen(true);
              }}
              onOpenGenerateAll={() => {
                setGenerateSegmentScope("all");
                setGenerateModalOpen(true);
              }}
              onVerified={() => {
                onChapterMutate?.();
              }}
            />
          )}

          {/* 1-Click Open in Dedicated Audio Studio */}
          <a
            href={`/studio/${projectId}/${chapter.id}`}
            className="inline-flex items-center gap-1 h-6 px-2 rounded-full border border-border/80 bg-background hover:bg-muted text-[11px] font-medium text-foreground/85 hover:text-foreground transition-colors shrink-0 whitespace-nowrap"
            title="Open this chapter in the full-screen Audio Studio"
          >
            <RiVolumeUpLine className="h-3 w-3 text-emerald-600 dark:text-emerald-400" />
            <span>Studio</span>
          </a>

          {/* Chapter Metadata & Attribution Progress Badge (never wraps to multiple lines) */}
          <div
            className="hidden xl:flex items-center gap-2 text-[11px] font-mono text-neutral-400 whitespace-nowrap shrink-0"
            title={`${chapter.word_count.toLocaleString()} words · ${taggedDialogueCount}/${totalDialogueCount} dialogue tagged`}
          >
            <span className="hidden 2xl:inline">
              {chapter.word_count.toLocaleString()} words
            </span>
            <span className="hidden 2xl:inline">·</span>
            <span
              className={`inline-flex items-center gap-1 ${
                isChapterAlreadyTagged && taggedDialogueCount === totalDialogueCount
                  ? "text-emerald-600 dark:text-emerald-400 font-semibold"
                  : "text-neutral-500 dark:text-neutral-400"
              }`}
            >
              {taggedDialogueCount}/{totalDialogueCount}
              <span className="hidden 2xl:inline"> dialogue tagged</span>
            </span>
          </div>
        </div>

        <div className="flex items-center gap-1.5 sm:gap-2 shrink-0">
          {/* Previous / Next Chapter Controls */}
          {chapters && chapters.length > 1 && (
            <div className="flex items-center rounded-lg border border-neutral-200/80 dark:border-neutral-700/80 bg-white dark:bg-neutral-900 divide-x divide-neutral-100 dark:divide-neutral-800 shadow-2xs">
              <button
                type="button"
                onClick={() => prevChapter && onSelectChapter?.(prevChapter.id)}
                disabled={!prevChapter}
                className="p-1 text-neutral-600 dark:text-neutral-400 hover:text-neutral-900 dark:hover:text-neutral-100 hover:bg-neutral-50 dark:hover:bg-neutral-800 disabled:opacity-25 disabled:pointer-events-none transition-colors cursor-pointer rounded-l-lg"
                title={prevChapter ? `Previous chapter: ${prevChapter.title}` : "At first chapter"}
                aria-label={prevChapter ? `Previous chapter: ${prevChapter.title}` : "At first chapter"}
              >
                <RiArrowLeftSLine className="h-4 w-4" />
              </button>
              <button
                type="button"
                onClick={() => nextChapter && onSelectChapter?.(nextChapter.id)}
                disabled={!nextChapter}
                className="p-1 text-neutral-600 dark:text-neutral-400 hover:text-neutral-900 dark:hover:text-neutral-100 hover:bg-neutral-50 dark:hover:bg-neutral-800 disabled:opacity-25 disabled:pointer-events-none transition-colors cursor-pointer rounded-r-lg"
                title={nextChapter ? `Next chapter: ${nextChapter.title}` : "At last chapter"}
                aria-label={nextChapter ? `Next chapter: ${nextChapter.title}` : "At last chapter"}
              >
                <RiArrowRightSLine className="h-4 w-4" />
              </button>
            </div>
          )}

          {/* Typography Zoom Pill */}
          <div className="flex items-center rounded-lg border border-neutral-200/80 dark:border-neutral-700/80 bg-white dark:bg-neutral-900 px-2 py-0.5 shadow-2xs">
            <button
              type="button"
              onClick={decreaseFontSize}
              disabled={fontScale <= -1}
              className="text-xs text-neutral-500 dark:text-neutral-400 hover:text-neutral-900 dark:hover:text-neutral-100 px-1 disabled:opacity-30 cursor-pointer"
              title="Decrease text size"
            >
              −
            </button>
            <span className="text-[11px] font-semibold text-neutral-700 dark:text-neutral-200 px-1.5 border-x border-neutral-100 dark:border-neutral-800">
              Aa
            </span>
            <button
              type="button"
              onClick={increaseFontSize}
              disabled={fontScale >= 2}
              className="text-xs text-neutral-500 dark:text-neutral-400 hover:text-neutral-900 dark:hover:text-neutral-100 px-1 disabled:opacity-30 cursor-pointer"
              title="Increase text size"
            >
              +
            </button>
          </div>

          {/* ElevenLabs-Style Audio Generation Action */}
          {activeTab === "parsed_chapters" && localSegments.length > 0 && (
            chapterAudio.isGenerating ? (
              <div className="flex items-center gap-1.5">
                <div
                  className="inline-flex items-center gap-1.5 px-3 py-1 rounded-lg bg-neutral-100 dark:bg-neutral-800 text-neutral-700 dark:text-neutral-300 text-xs font-medium cursor-wait select-none"
                  title="Synthesizing chapter on Kaggle GPU..."
                >
                  <RiLoader4Line className="h-3.5 w-3.5 animate-spin" />
                  <span className="hidden sm:inline">Generating...</span>
                </div>
                <button
                  type="button"
                  onClick={() => chapterAudio.resetAudio()}
                  className="px-2 py-1 rounded-lg text-neutral-500 hover:text-neutral-900 dark:hover:text-neutral-100 hover:bg-neutral-100 dark:hover:bg-neutral-800 text-xs font-medium transition-colors cursor-pointer"
                  title="Cancel and reset synthesis"
                >
                  Cancel
                </button>
              </div>
            ) : chapterAudio.isGenerated ? (
              <button
                type="button"
                onClick={() => setGenerateModalOpen(true)}
                className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg border border-neutral-200/80 dark:border-neutral-700/80 hover:bg-neutral-100 dark:hover:bg-neutral-800 text-xs font-medium text-neutral-700 dark:text-neutral-200 transition-colors cursor-pointer"
                title="Re-synthesize chapter audio"
              >
                <RiSparklingLine className="h-3.5 w-3.5 text-amber-500" />
                <span className="hidden sm:inline">Audio Ready</span>
              </button>
            ) : (
              <button
                type="button"
                onClick={() => setGenerateModalOpen(true)}
                className="inline-flex items-center gap-1.5 px-2.5 sm:px-3 py-1 rounded-lg bg-neutral-900 text-white dark:bg-neutral-100 dark:text-neutral-900 hover:opacity-90 active:scale-95 text-xs font-semibold whitespace-nowrap shadow-2xs transition-[opacity,transform] duration-150 cursor-pointer"
                title="Synthesize chapter audio on Kaggle GPU"
              >
                <RiSparklingLine className="h-3.5 w-3.5 shrink-0" />
                <span>Generate</span>
              </button>
            )
          )}

          {/* Search & Filter Toggle Button */}
          <button
            type="button"
            onClick={() => {
              setSearchBarOpen((prev) => {
                const next = !prev;
                if (next) {
                  setTimeout(() => searchInputRef.current?.focus(), 50);
                }
                return next;
              });
            }}
            className={`p-1.5 rounded-lg transition-colors cursor-pointer flex items-center gap-1.5 ${
              searchBarOpen || isFilterActive
                ? "bg-neutral-900 text-white dark:bg-neutral-100 dark:text-neutral-900 shadow-2xs"
                : "text-neutral-400 dark:text-neutral-500 hover:text-neutral-700 dark:hover:text-neutral-200 hover:bg-neutral-100 dark:hover:bg-neutral-800"
            }`}
            title="Search and filter chapter (Cmd+F)"
          >
            <RiSearchLine className="h-4 w-4" />
            {isFilterActive && (
              <span className="w-1.5 h-1.5 rounded-full bg-primary" />
            )}
          </button>

          <button
            type="button"
            onClick={toggleBookmark}
            className={`p-1.5 rounded-lg transition-colors cursor-pointer ${
              isBookmarked
                ? "text-primary bg-primary/10 hover:text-primary/80"
                : "text-neutral-400 dark:text-neutral-500 hover:text-neutral-700 dark:hover:text-neutral-200 hover:bg-neutral-100 dark:hover:bg-neutral-800"
            }`}
            title={isBookmarked ? "Remove bookmark" : "Bookmark chapter"}
          >
            {isBookmarked ? (
              <RiBookmarkFill className="h-4 w-4" />
            ) : (
              <RiBookmarkLine className="h-4 w-4" />
            )}
          </button>

          <Popover open={optionsMenuOpen} onOpenChange={setOptionsMenuOpen}>
            <PopoverTrigger asChild>
              <button
                type="button"
                className={`p-1 rounded-lg transition-colors cursor-pointer ${
                  optionsMenuOpen
                    ? "text-neutral-900 dark:text-neutral-100 bg-neutral-100 dark:bg-neutral-800"
                    : "hover:text-neutral-700 dark:hover:text-neutral-200 hover:bg-neutral-100 dark:hover:bg-neutral-800"
                }`}
                title="Chapter options"
              >
                <RiMoreFill className="h-4 w-4" />
              </button>
            </PopoverTrigger>
            <PopoverContent
              align="end"
              side="bottom"
              sideOffset={8}
              className="w-72 p-1.5 rounded-2xl border border-neutral-200 dark:border-neutral-800 bg-white dark:bg-neutral-950 shadow-xl"
            >
              {/* Chapter Metadata Summary Header */}
              <div className="px-3 py-2 border-b border-neutral-100 dark:border-neutral-800/80 mb-1">
                <div className="text-[10px] font-bold uppercase tracking-wider text-neutral-400 dark:text-neutral-500">
                  Chapter {chapter.chapter_number}
                </div>
                <div className="text-xs font-semibold text-neutral-900 dark:text-neutral-100 truncate">
                  {chapter.title}
                </div>
                <div className="text-[10px] text-neutral-500 dark:text-neutral-400 mt-0.5 flex items-center gap-1.5">
                  <span>{chapter.word_count} words</span>
                  <span>•</span>
                  <span>{localSegments.length} segments</span>
                  <span>•</span>
                  <span>{localSegments.filter((s) => s.is_dialogue).length} dialogues</span>
                </div>
              </div>

              {/* Group: Dialogue Attribution */}
              <div className="py-1">
                <div className="px-2.5 py-1 text-[10px] font-bold uppercase tracking-wider text-neutral-400 dark:text-neutral-500">
                  Dialogue Attribution
                </div>

                {onTagChapter && (
                  <button
                    type="button"
                    onClick={() => {
                      setOptionsMenuOpen(false);
                      setTagConfirmDialogOpen(true);
                    }}
                    className="w-full flex items-center gap-2.5 px-2.5 py-1.5 rounded-lg text-xs font-medium text-neutral-800 dark:text-neutral-200 hover:bg-neutral-100 dark:hover:bg-neutral-900 transition-colors cursor-pointer text-left"
                  >
                    <RiSparklingLine className="h-4 w-4 text-primary shrink-0" />
                    <div className="flex-1 min-w-0">
                      <div className="font-semibold text-neutral-900 dark:text-neutral-100">
                        {isChapterAlreadyTagged ? "Re-tag chapter dialogue" : "Tag chapter dialogue"}
                      </div>
                      <div className="text-[10px] text-neutral-400 truncate">
                        {isChapterAlreadyTagged
                          ? `${taggedDialogueCount} tagged · Overwrite or resume`
                          : "Attribute speakers & emotions"}
                      </div>
                    </div>
                  </button>
                )}

                {onOpenTaggingHistory && (
                  <button
                    type="button"
                    onClick={() => {
                      setOptionsMenuOpen(false);
                      onOpenTaggingHistory();
                    }}
                    className="w-full flex items-center gap-2.5 px-2.5 py-1.5 rounded-lg text-xs font-medium text-neutral-800 dark:text-neutral-200 hover:bg-neutral-100 dark:hover:bg-neutral-900 transition-colors cursor-pointer text-left"
                  >
                    <RiHistoryLine className="h-4 w-4 text-neutral-500 shrink-0" />
                    <div className="flex-1 min-w-0">
                      <div className="font-semibold text-neutral-900 dark:text-neutral-100">
                        Tagging runs & metrics
                      </div>
                      <div className="text-[10px] text-neutral-400 truncate">
                        Full history of all tagging runs
                      </div>
                    </div>
                  </button>
                )}
              </div>

              <div className="border-t border-neutral-100 dark:border-neutral-800/80 my-1" />

              {/* Group: Script Text & Formatting */}
              <div className="py-1">
                <div className="px-2.5 py-1 text-[10px] font-bold uppercase tracking-wider text-neutral-400 dark:text-neutral-500">
                  Script Formatting & Copy
                </div>

                {onFormatChapter && (
                  <button
                    type="button"
                    onClick={() => {
                      setOptionsMenuOpen(false);
                      onFormatChapter(chapter.id);
                    }}
                    className="w-full flex items-center gap-2.5 px-2.5 py-1.5 rounded-lg text-xs font-medium text-neutral-800 dark:text-neutral-200 hover:bg-neutral-100 dark:hover:bg-neutral-900 transition-colors cursor-pointer text-left"
                  >
                    <RiFileTextLine className="h-4 w-4 text-neutral-500 shrink-0" />
                    <div className="flex-1 min-w-0">
                      <div>Format chapter script</div>
                      <div className="text-[10px] text-neutral-400">Spoken numbers & punctuation fixes</div>
                    </div>
                  </button>
                )}

                <button
                  type="button"
                  onClick={handleCopyChapterScript}
                  className="w-full flex items-center gap-2.5 px-2.5 py-1.5 rounded-lg text-xs font-medium text-neutral-800 dark:text-neutral-200 hover:bg-neutral-100 dark:hover:bg-neutral-900 transition-colors cursor-pointer text-left"
                >
                  <RiFileCopyLine className="h-4 w-4 text-neutral-500 shrink-0" />
                  <div className="flex-1 min-w-0">
                    <div>Copy chapter script</div>
                    <div className="text-[10px] text-neutral-400">Full chapter text to clipboard</div>
                  </div>
                </button>

                <button
                  type="button"
                  onClick={() => {
                    setOptionsMenuOpen(false);
                    setDialoguePreviewOpen(true);
                  }}
                  className="w-full flex items-center gap-2.5 px-2.5 py-1.5 rounded-lg text-xs font-medium text-neutral-800 dark:text-neutral-200 hover:bg-neutral-100 dark:hover:bg-neutral-900 transition-colors cursor-pointer text-left"
                >
                  <RiChat1Line className="h-4 w-4 text-neutral-500 shrink-0" />
                  <div className="flex-1 min-w-0">
                    <div>Copy dialogue only</div>
                    <div className="text-[10px] text-neutral-400">Preview & format spoken lines</div>
                  </div>
                </button>

                <button
                  type="button"
                  onClick={() => {
                    setOptionsMenuOpen(false);
                    setDraftText(localSegments.map((s) => s.text).join("\n\n"));
                    setIsDraftMode(true);
                  }}
                  className="w-full flex items-center gap-2.5 px-2.5 py-1.5 rounded-lg text-xs font-medium text-neutral-800 dark:text-neutral-200 hover:bg-neutral-100 dark:hover:bg-neutral-900 transition-colors cursor-pointer text-left"
                >
                  <RiEditLine className="h-4 w-4 text-neutral-500 shrink-0" />
                  <div className="flex-1 min-w-0">
                    <div>Edit raw chapter text</div>
                    <div className="text-[10px] text-neutral-400">Open full text draft editor</div>
                  </div>
                </button>
              </div>
            </PopoverContent>
          </Popover>
        </div>
      </div>

      {/* Search & Filter Drawer Strip */}
      {searchBarOpen && (
        <div className="px-6 py-2.5 border-b border-neutral-100 dark:border-white/[0.06] bg-neutral-50/70 dark:bg-[#111216]/90 backdrop-blur-md flex flex-wrap items-center justify-between gap-3 animate-in slide-in-from-top-2 duration-150 select-none">
          <div className="flex items-center gap-2 flex-1 min-w-[280px] flex-wrap sm:flex-nowrap">
            {/* Search Input Box */}
            <div className="relative flex-1 min-w-[160px] max-w-sm">
              <RiSearchLine className="absolute left-2.5 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-neutral-400 pointer-events-none" />
              <input
                ref={searchInputRef}
                type="text"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Search chapter text..."
                className="w-full pl-8 pr-7 py-1 text-xs rounded-lg border border-neutral-200 dark:border-white/[0.08] bg-white dark:bg-[#18191e] text-neutral-900 dark:text-neutral-100 placeholder:text-neutral-400 focus:outline-none focus:ring-1 focus:ring-primary/60 transition-all shadow-2xs"
              />
              {searchQuery && (
                <button
                  type="button"
                  onClick={() => setSearchQuery("")}
                  className="absolute right-2 top-1/2 -translate-y-1/2 text-neutral-400 hover:text-neutral-600 dark:hover:text-neutral-200 cursor-pointer"
                >
                  <RiCloseLine className="h-3.5 w-3.5" />
                </button>
              )}
            </div>

            {/* Segment Type Filter Pills */}
            <div className="flex items-center gap-0.5 bg-neutral-200/50 dark:bg-neutral-800/50 p-0.5 rounded-lg text-[11px] font-medium shrink-0">
              <button
                type="button"
                onClick={() => setSelectedDelivery("all")}
                className={`px-2 py-0.5 rounded-md transition-colors cursor-pointer ${
                  selectedDelivery === "all"
                    ? "bg-white dark:bg-neutral-900 text-neutral-900 dark:text-neutral-100 shadow-2xs font-semibold"
                    : "text-neutral-500 hover:text-neutral-800 dark:hover:text-neutral-200"
                }`}
              >
                All ({deliveryCounts.all})
              </button>
              <button
                type="button"
                onClick={() => setSelectedDelivery("dialogue")}
                className={`px-2 py-0.5 rounded-md transition-colors cursor-pointer ${
                  selectedDelivery === "dialogue"
                    ? "bg-white dark:bg-neutral-900 text-neutral-900 dark:text-neutral-100 shadow-2xs font-semibold"
                    : "text-neutral-500 hover:text-neutral-800 dark:hover:text-neutral-200"
                }`}
              >
                Dialogue ({deliveryCounts.dialogue})
              </button>
              <button
                type="button"
                onClick={() => setSelectedDelivery("narration")}
                className={`px-2 py-0.5 rounded-md transition-colors cursor-pointer ${
                  selectedDelivery === "narration"
                    ? "bg-white dark:bg-neutral-900 text-neutral-900 dark:text-neutral-100 shadow-2xs font-semibold"
                    : "text-neutral-500 hover:text-neutral-800 dark:hover:text-neutral-200"
                }`}
              >
                Narration ({deliveryCounts.narration})
              </button>
              {deliveryCounts.thought > 0 && (
                <button
                  type="button"
                  onClick={() => setSelectedDelivery("thought")}
                  className={`px-2 py-0.5 rounded-md transition-colors cursor-pointer ${
                    selectedDelivery === "thought"
                      ? "bg-white dark:bg-neutral-900 text-neutral-900 dark:text-neutral-100 shadow-2xs font-semibold"
                      : "text-neutral-500 hover:text-neutral-800 dark:hover:text-neutral-200"
                  }`}
                >
                  Thoughts ({deliveryCounts.thought})
                </button>
              )}
              {deliveryCounts.unassigned > 0 && (
                <button
                  type="button"
                  onClick={() => setSelectedDelivery("unassigned")}
                  className={`px-2 py-0.5 rounded-md transition-colors cursor-pointer ${
                    selectedDelivery === "unassigned"
                      ? "bg-amber-500/20 text-amber-800 dark:text-amber-300 shadow-2xs font-semibold"
                      : "text-amber-700/80 dark:text-amber-400/80 hover:text-amber-800"
                  }`}
                >
                  Untagged ({deliveryCounts.unassigned})
                </button>
              )}
            </div>

            {/* Character Selector Popover */}
            <Popover>
              <PopoverTrigger asChild>
                <button
                  type="button"
                  className={`px-2 py-1 text-xs rounded-lg border flex items-center gap-1.5 transition-colors cursor-pointer shrink-0 ${
                    selectedSpeaker
                      ? "border-primary/50 bg-primary/10 text-primary font-semibold"
                      : "border-neutral-200 dark:border-white/[0.08] bg-white dark:bg-[#18191e] text-neutral-600 dark:text-neutral-300 hover:text-neutral-900 dark:hover:text-neutral-100"
                  }`}
                >
                  <RiUser3Line className="h-3.5 w-3.5 text-neutral-400" />
                  <span className="max-w-[100px] truncate">
                    {selectedSpeaker || "Character"}
                  </span>
                  <RiArrowDownSLine className="h-3 w-3 opacity-60" />
                </button>
              </PopoverTrigger>
              <PopoverContent
                align="start"
                className="w-56 p-1.5 rounded-xl border border-neutral-200 dark:border-white/[0.08] bg-white dark:bg-[#18191e] shadow-xl"
              >
                <div className="px-2 py-1 text-[10px] font-bold uppercase tracking-wider text-neutral-400">
                  Filter by Character
                </div>
                <button
                  type="button"
                  onClick={() => setSelectedSpeaker(null)}
                  className={`w-full flex items-center justify-between px-2 py-1.5 rounded-md text-xs cursor-pointer ${
                    selectedSpeaker === null
                      ? "bg-neutral-100 dark:bg-neutral-800 font-semibold text-neutral-900 dark:text-neutral-100"
                      : "hover:bg-neutral-50 dark:hover:bg-neutral-800/60 text-neutral-700 dark:text-neutral-300"
                  }`}
                >
                  <span>All Characters</span>
                  <span className="text-[10px] text-neutral-400 font-mono">
                    {localSegments.length}
                  </span>
                </button>
                <div className="border-t border-neutral-100 dark:border-white/[0.06] my-1" />
                <div className="max-h-52 overflow-y-auto space-y-0.5">
                  {Object.entries(chapterSpeakers).map(([spk, count]) => (
                    <button
                      key={spk}
                      type="button"
                      onClick={() =>
                        setSelectedSpeaker(spk === selectedSpeaker ? null : spk)
                      }
                      className={`w-full flex items-center justify-between px-2 py-1.5 rounded-md text-xs cursor-pointer ${
                        selectedSpeaker === spk
                          ? "bg-primary/10 text-primary font-semibold"
                          : "hover:bg-neutral-50 dark:hover:bg-neutral-800/60 text-neutral-700 dark:text-neutral-300"
                      }`}
                    >
                      <span className="truncate pr-2">{spk}</span>
                      <span className="text-[10px] font-mono text-neutral-400 shrink-0">
                        {count}
                      </span>
                    </button>
                  ))}
                </div>
              </PopoverContent>
            </Popover>
          </div>

          {/* Right Status & Clear Reset */}
          <div className="flex items-center gap-2 text-xs shrink-0">
            {isFilterActive && (
              <>
                <span className="text-[11px] text-neutral-400 font-mono">
                  {filteredSegments.length} of {localSegments.length}
                </span>
                <button
                  type="button"
                  onClick={clearAllFilters}
                  className="text-[11px] font-medium text-neutral-500 hover:text-neutral-900 dark:hover:text-neutral-100 underline decoration-dotted cursor-pointer"
                >
                  Reset
                </button>
              </>
            )}

            <button
              type="button"
              onClick={() => {
                clearAllFilters();
                setSearchBarOpen(false);
              }}
              className="p-1 rounded-md text-neutral-400 hover:text-neutral-700 dark:hover:text-neutral-200 hover:bg-neutral-100 dark:hover:bg-neutral-800 cursor-pointer"
              title="Close search & filter (Esc)"
            >
              <RiCloseLine className="h-4 w-4" />
            </button>
          </div>
        </div>
      )}

      {/* Tab 1: Book content (Chunked Infinite-Scroll Manuscript Stream) */}
      {activeTab === "book_content" ? (
        <BookContentReader
          projectId={projectId}
          fontScaleClass={getFontSizeClass()}
        />
      ) : localSegments.length === 0 || isDraftMode ? (
        /* Empty Draft / Typing Canvas */
        <div className="flex-1 min-h-0 flex flex-col relative px-6 sm:px-12 py-10 overflow-hidden">
          <div className="max-w-[700px] w-full mx-auto flex-1 min-h-0 flex flex-col relative">
            {/* Chapter Metadata Heading */}
            <div className="mb-6 select-none space-y-1.5 pt-2 shrink-0">
              <p className="text-[11px] font-sans font-bold tracking-widest text-neutral-400 dark:text-neutral-500 uppercase">
                CHAPTER {chapter.chapter_number > 0 ? chapter.chapter_number : "PRELUDE"}
              </p>
              <h2 className="text-3xl sm:text-4xl font-serif font-bold text-neutral-900 dark:text-neutral-50 tracking-tight leading-tight">
                {chapter.title.replace(/^[0-9]+\.\s*/, "")}
              </h2>
              <div className="w-12 h-0.5 bg-neutral-200 dark:bg-neutral-800 rounded-full mt-4 mb-2" />
            </div>

            {/* Draft Typing Textarea Container */}
            <div className="flex-1 min-h-0 flex flex-col relative w-full">
              <textarea
                value={draftText}
                onChange={(e) => setDraftText(e.target.value)}
                onKeyDown={(e) => {
                  if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
                    e.preventDefault();
                    handleSaveDraft();
                  }
                }}
                placeholder="Start typing here or paste any text you want to turn info lifelike speech..."
                className={`w-full flex-1 bg-transparent border-none outline-none resize-none font-serif text-neutral-900 dark:text-neutral-100 placeholder:text-neutral-400 dark:placeholder:text-neutral-600 focus:outline-none focus:ring-0 ${getFontSizeClass()}`}
                autoFocus
              />

              {/* Bottom Center: Get started with (when empty) */}
              {!draftText.trim() && (
                <div className="absolute bottom-8 left-1/2 -translate-x-1/2 flex flex-col items-center gap-3 select-none pointer-events-auto">
                  <span className="text-xs sm:text-sm text-neutral-400 dark:text-neutral-500 font-normal">
                    Get started with
                  </span>
                  <div className="flex items-center gap-3">
                    <button
                      type="button"
                      onClick={() => fileInputRef.current?.click()}
                      className="flex items-center gap-2 px-4 py-2 rounded-xl border border-neutral-300 dark:border-neutral-800 bg-white dark:bg-[#121316] hover:bg-neutral-100 dark:hover:bg-neutral-800 text-neutral-800 dark:text-neutral-200 text-xs sm:text-sm font-medium transition-all shadow-xs cursor-pointer hover:scale-102 active:scale-98"
                    >
                      <RiUploadLine className="h-4 w-4 text-neutral-500 dark:text-neutral-400" />
                      <span>Document</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => setUrlImportOpen(true)}
                      className="flex items-center gap-2 px-4 py-2 rounded-xl border border-neutral-300 dark:border-neutral-800 bg-white dark:bg-[#121316] hover:bg-neutral-100 dark:hover:bg-neutral-800 text-neutral-800 dark:text-neutral-200 text-xs sm:text-sm font-medium transition-all shadow-xs cursor-pointer hover:scale-102 active:scale-98"
                    >
                      <RiLink className="h-4 w-4 text-neutral-500 dark:text-neutral-400" />
                      <span>URL</span>
                    </button>
                  </div>
                </div>
              )}

              {/* Bottom Bar: Word Counter & Save Action (when text entered) */}
              {draftText.trim() && (
                <div className="shrink-0 pt-4 pb-2 flex items-center justify-between border-t border-neutral-200/60 dark:border-white/[0.06]">
                  <span className="text-xs text-neutral-400 dark:text-neutral-500">
                    {draftWords} words · {draftText.length} characters
                  </span>
                  <div className="flex items-center gap-2">
                    {localSegments.length > 0 && (
                      <button
                        type="button"
                        onClick={() => {
                          setIsDraftMode(false);
                          setDraftText("");
                        }}
                        className="px-3 py-1.5 rounded-xl text-xs font-medium text-neutral-500 hover:text-neutral-900 dark:text-neutral-400 dark:hover:text-neutral-100 hover:bg-neutral-100 dark:hover:bg-neutral-800 transition-colors cursor-pointer"
                      >
                        Cancel
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={handleSaveDraft}
                      disabled={isSavingDraft}
                      className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-neutral-900 hover:bg-neutral-800 dark:bg-neutral-100 dark:hover:bg-neutral-200 text-white dark:text-neutral-900 text-xs font-semibold shadow-2xs transition-colors cursor-pointer disabled:opacity-50"
                    >
                      {isSavingDraft ? (
                        <>
                          <RiLoader4Line className="h-3.5 w-3.5 animate-spin" />
                          <span>Converting...</span>
                        </>
                      ) : (
                        <>
                          <RiCheckLine className="h-3.5 w-3.5" />
                          <span>Save & Convert (⌘+Enter)</span>
                        </>
                      )}
                    </button>
                  </div>
                </div>
              )}
            </div>
          </div>
        </div>
      ) : (
        /* Tab 2: Parsed chapters (Segment by Segment Script Canvas) */
        <ScrollFade
          ref={scrollContainerRef}
          onMouseUp={handleMouseUp}
          onScroll={handleScroll}
          className="flex-1 min-h-0 overflow-y-auto px-6 sm:px-12 py-10 pb-32 sm:pb-36"
        >
          <div className="max-w-[700px] mx-auto space-y-2">
            {/* Chapter Metadata Heading */}
            <div className="mb-8 select-none space-y-1.5 pt-2">
              <p className="text-[11px] font-sans font-bold tracking-widest text-neutral-400 dark:text-neutral-500 uppercase">
                CHAPTER {chapter.chapter_number > 0 ? chapter.chapter_number : "PRELUDE"}
              </p>
              <h2 className="text-3xl sm:text-4xl font-serif font-bold text-neutral-900 dark:text-neutral-50 tracking-tight leading-tight">
                {chapter.title.replace(/^[0-9]+\.\s*/, "")}
              </h2>
              <div className="w-12 h-0.5 bg-neutral-200 dark:bg-neutral-800 rounded-full mt-4 mb-2" />
            </div>

            {/* Render Segments */}
            {filteredSegments.length > 0 ? (
              filteredSegments.map((seg, idx) => {
                const isSystem =
                  seg.delivery_type === "system_prompt" ||
                  seg.speaker === "System / Interface";

                const isThought =
                  seg.delivery_type === "internal_thought" ||
                  Boolean(seg.is_internal_thought);

                const isDialogue =
                  !isSystem &&
                  !isThought &&
                  (seg.delivery_type === "dialogue" || Boolean(seg.is_dialogue)) &&
                  seg.speaker?.toLowerCase() !== "narrator";

                const isEditing = editingSegmentId === seg.id;
                const gender = getCharacterGender(seg.speaker);
                const isActiveSegment = chapterAudio.activeSegmentId === seg.id;
                const isAuditioning = chapterAudio.auditioningSegmentId === seg.id;
                const isRegeneratingThis = regeneratingSegmentId === seg.id;

                const hasAtmosphere = Boolean(seg.atmosphere_id);
                const isAtmosphereBlockStart =
                  hasAtmosphere &&
                  (idx === 0 || filteredSegments[idx - 1]?.atmosphere_id !== seg.atmosphere_id);
                const isAtmosphereAuditioning = activeInlineAudio?.key === `atmo-${seg.id}`;

                // Character or line-level Voice Filter (O(1) Map lookup)
                const assignedChar =
                  (seg.character_id ? characterByIdMap.get(seg.character_id) : undefined) ||
                  (seg.speaker ? characterByNameMap.get(seg.speaker.toLowerCase()) : undefined);
                const activeFilterId = seg.voice_filter_id || assignedChar?.voice_filter_id;
                const activeFilterPreset = findVoiceFilterById(activeFilterId);

                return (
                  <div
                    key={seg.id}
                    data-segment-id={seg.id}
                    onClick={() => {
                      if (!isEditing && chapterAudio.isGenerated) {
                        userScrollingRef.current = false;
                        setIsAutoScrollSuspended(false);
                        chapterAudio.seekToSegment(seg.id);
                        scrollToSegmentElement(seg.id, true);
                      }
                    }}
                    className={`group relative rounded-r-lg transition-[background-color,border-color] duration-150 pl-4 pr-3 py-2 my-1.5 [content-visibility:auto] [contain-intrinsic-size:auto_88px] ${
                      (isActiveSegment && chapterAudio.isGenerated) || isAuditioning
                        ? "border-l-2 border-l-neutral-950 dark:border-l-white bg-neutral-100/80 dark:bg-white/[0.05]"
                        : hasAtmosphere
                          ? "border-l-2 border-l-cyan-500/80 dark:border-l-cyan-400/80 hover:bg-neutral-50/70 dark:hover:bg-white/[0.025]"
                          : isSystem
                            ? "border-l-2 border-l-cyan-500/60 bg-cyan-50/25 dark:bg-cyan-950/20 font-mono"
                            : isDialogue
                              ? "border-l-2 border-l-neutral-300 dark:border-l-neutral-700 hover:border-l-neutral-500 dark:hover:border-l-neutral-400 hover:bg-neutral-50/80 dark:hover:bg-white/[0.025]"
                              : isThought
                                ? "border-l-2 border-l-amber-400/75 dark:border-l-amber-500/50 hover:bg-amber-500/[0.03]"
                                : "border-l-2 border-l-neutral-200/80 dark:border-l-neutral-800 hover:border-l-neutral-400 dark:hover:border-l-neutral-600 hover:bg-neutral-50/60 dark:hover:bg-white/[0.02]"
                    }`}
                  >
                    {/* Scene Atmosphere Ambient Header Banner */}
                    {isAtmosphereBlockStart && (
                      <div className="flex items-center justify-between mb-2.5 px-3 py-1.5 rounded-lg bg-cyan-50/80 dark:bg-cyan-950/30 border border-cyan-500/25 text-cyan-950 dark:text-cyan-200 text-xs shadow-2xs">
                        <div className="flex items-center gap-2 min-w-0">
                          <RiEqualizerLine className="w-3.5 h-3.5 inline-block shrink-0" />
                          <div className="flex items-center gap-1.5 truncate">
                            <span className="font-bold text-[11px] truncate">
                              {seg.atmosphere_name || "Scene Atmosphere"}
                            </span>
                            <span className="text-[10px] text-cyan-700/80 dark:text-cyan-400/80 font-mono shrink-0">
                              · {Math.round((seg.atmosphere_volume ?? 0.15) * 100)}% vol
                            </span>
                          </div>
                        </div>

                        <div className="flex items-center gap-1.5 shrink-0">
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              playInlineSFXPreview(
                                `atmo-${seg.id}`,
                                `${API_BASE_URL}/sfx/storage/${seg.atmosphere_id}`,
                                seg.atmosphere_volume ?? 0.15,
                              );
                            }}
                            className={`px-2 py-0.5 rounded text-[10px] font-semibold flex items-center gap-1 transition-all cursor-pointer ${
                              isAtmosphereAuditioning
                                ? "bg-cyan-600 text-white animate-pulse"
                                : "bg-white/90 dark:bg-neutral-800 text-cyan-800 dark:text-cyan-200 hover:bg-cyan-100 dark:hover:bg-cyan-900/40 shadow-2xs"
                            }`}
                            title={isAtmosphereAuditioning ? "Stop ambience preview" : "Audition ambience loop"}
                          >
                            {isAtmosphereAuditioning ? (
                              <RiPauseFill className="w-2.5 h-2.5 fill-current" />
                            ) : (
                              <RiPlayFill className="w-2.5 h-2.5 fill-current ml-0.2" />
                            )}
                            <span>{isAtmosphereAuditioning ? "Playing" : "Preview"}</span>
                          </button>

                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              setAtmosphereTargetSegment(seg);
                              setAtmospherePopoverOpen(true);
                            }}
                            className="p-1 rounded text-cyan-700 dark:text-cyan-300 hover:bg-cyan-100/60 dark:hover:bg-cyan-900/40 transition-colors cursor-pointer"
                            title="Configure scene ambience"
                          >
                            <RiEqualizerLine className="w-3.5 h-3.5" />
                          </button>
                        </div>
                      </div>
                    )}
                    {/* Vertically-Inset Left Accent Rail (Reduced height: starts at top-2.5, ends at bottom-2.5, never curves into radius) */}
                    {isAuditioning ? (
                      <span className="absolute left-1.5 top-2.5 bottom-2.5 w-[2.5px] rounded-full bg-amber-500 pointer-events-none animate-pulse" />
                    ) : (
                      <>
                        {isThought && (
                          <span className="absolute left-1.5 top-2.5 bottom-2.5 w-[2.5px] rounded-full bg-amber-400 dark:bg-amber-500 pointer-events-none" />
                        )}
                        {isDialogue && (
                          <span
                            className={`absolute left-1.5 top-2.5 bottom-2.5 w-[2.5px] rounded-full pointer-events-none transition-colors ${
                              gender === "female"
                                ? "bg-rose-400/85 dark:bg-rose-500/75"
                                : gender === "male"
                                  ? "bg-sky-400/85 dark:bg-sky-500/75"
                                  : "bg-neutral-300 dark:bg-neutral-700"
                            }`}
                          />
                        )}
                        {isSystem && (
                          <span className="absolute left-1.5 top-2.5 bottom-2.5 w-[2.5px] rounded-full bg-cyan-400 dark:bg-cyan-500 pointer-events-none" />
                        )}
                        {!isThought && !isDialogue && !isSystem && seg.audio_url && (
                          <span className="absolute left-1.5 top-2.5 bottom-2.5 w-[2.5px] rounded-full bg-emerald-500/80 pointer-events-none" />
                        )}
                      </>
                    )}

                    {/* Quiet Floating Action Dock (anchored above top edge so it never covers prose text) */}
                    <div
                      className={`absolute right-2 -top-3.5 ${
                        isAuditioning
                          ? "opacity-100 pointer-events-auto"
                          : "opacity-0 pointer-events-none group-hover:opacity-100 group-hover:pointer-events-auto group-focus-within:opacity-100 group-focus-within:pointer-events-auto"
                      } transition-opacity duration-150 flex items-center gap-0.5 bg-white/95 dark:bg-[#18191e]/95 backdrop-blur-md border border-neutral-200/90 dark:border-white/[0.1] shadow-sm rounded-lg p-0.5 z-20 select-none`}
                    >
                      {/* Audition / Play Take Button */}
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          if (isAuditioning) {
                            chapterAudio.stopAudition();
                          } else if (seg.audio_url || chapterAudio.isGenerated) {
                            chapterAudio.auditionTake(seg.id, seg.audio_url);
                          } else {
                            showNotification("Audio not synthesized yet. Retake this line or generate chapter audio below.");
                          }
                        }}
                        className={`p-1 rounded transition-colors cursor-pointer ${
                          isAuditioning
                            ? "text-amber-600 bg-amber-100 dark:bg-amber-900/50 font-semibold"
                            : seg.audio_url
                              ? "text-emerald-600 hover:text-emerald-700 hover:bg-emerald-50 dark:hover:bg-emerald-950/30"
                              : "text-neutral-500 hover:text-neutral-900 dark:hover:text-neutral-100 hover:bg-neutral-100 dark:hover:bg-neutral-800"
                        }`}
                        title={
                          isAuditioning
                            ? "Stop audition"
                            : seg.audio_url
                              ? "Audition surgical take"
                              : chapterAudio.isGenerated
                                ? "Audition line"
                                : "Audio not synthesized yet (Retake line or generate chapter audio)"
                        }
                      >
                        {isAuditioning ? (
                          <RiPauseFill className="h-3.5 w-3.5 fill-current animate-pulse" />
                        ) : (
                          <RiPlayFill className="h-3.5 w-3.5 fill-current" />
                        )}
                      </button>

                      {/* Single-Line Surgical Retake Button */}
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          handleRegenerateSegmentAudio(seg.id);
                        }}
                        disabled={isRegeneratingThis}
                        className={`p-1 rounded transition-colors cursor-pointer ${
                          isRegeneratingThis
                            ? "text-amber-500 bg-amber-50 dark:bg-amber-950/30"
                            : seg.audio_url
                              ? "text-emerald-600 hover:text-emerald-700 hover:bg-emerald-50 dark:hover:bg-emerald-950/30"
                              : "text-neutral-500 hover:text-neutral-900 dark:hover:text-neutral-100 hover:bg-neutral-100 dark:hover:bg-neutral-800"
                        }`}
                        title={
                          isRegeneratingThis
                            ? "Synthesizing surgical take..."
                            : seg.audio_url
                              ? "Re-synthesize line take"
                              : "Synthesize line take (Surgical TTS)"
                        }
                      >
                        {isRegeneratingThis ? (
                          <RiLoader4Line className="h-3.5 w-3.5 animate-spin" />
                        ) : (
                          <RiSparklingLine className="h-3.5 w-3.5" />
                        )}
                      </button>
                      <div className="w-[1px] h-3 bg-neutral-200 dark:bg-neutral-700 my-auto" />

                      {/* Delivery & Speaker Quick Action Trigger (for non-dialogue segments) */}
                      {!isDialogue && (
                        <>
                          <SegmentSpeakerPopover
                            segment={seg}
                            characters={characters}
                            onUpdate={(payload) => handleUpdateSegment(seg.id, payload)}
                          >
                            <button
                              type="button"
                              className="px-1.5 py-1 rounded text-[11px] font-semibold text-neutral-700 dark:text-neutral-200 hover:bg-neutral-100 dark:hover:bg-neutral-800 transition-colors flex items-center gap-1 cursor-pointer"
                              title="Set speaker or delivery mode"
                            >
                              {isSystem ? (
                                <RiTerminalBoxLine className="h-3.5 w-3.5 text-cyan-600" />
                              ) : isThought ? (
                                <RiLightbulbLine className="h-3.5 w-3.5 text-amber-600" />
                              ) : (
                                <RiBookOpenLine className="h-3.5 w-3.5 text-neutral-500" />
                              )}
                              <span className="max-w-[70px] truncate text-[11px]">
                                {seg.speaker || (isThought ? "Thought" : "Narrator")}
                              </span>
                            </button>
                          </SegmentSpeakerPopover>
                          <div className="w-[1px] h-3 bg-neutral-200 dark:bg-neutral-700 my-auto" />
                        </>
                      )}

                      {/* Inline Edit Button */}
                      <button
                        type="button"
                        onClick={() => startInlineEdit(seg)}
                        className="p-1 rounded text-neutral-500 hover:text-neutral-900 dark:hover:text-neutral-100 hover:bg-neutral-100 dark:hover:bg-neutral-800 transition-colors cursor-pointer"
                        title="Edit text inline (or double-click text)"
                      >
                        <RiEditLine className="h-3.5 w-3.5" />
                      </button>

                      {/* Split Button */}
                      <button
                        type="button"
                        onClick={() => openSplitDialog(seg)}
                        className="p-1 rounded text-neutral-500 hover:text-neutral-900 dark:hover:text-neutral-100 hover:bg-neutral-100 dark:hover:bg-neutral-800 transition-colors cursor-pointer"
                        title="Split segment"
                      >
                        <RiScissorsCutLine className="h-3.5 w-3.5" />
                      </button>

                      {/* Merge Up Button */}
                      <button
                        type="button"
                        onClick={() => handleMergeSegment(seg.id, "previous")}
                        disabled={idx === 0}
                        className="p-1 rounded text-neutral-500 hover:text-neutral-900 dark:hover:text-neutral-100 hover:bg-neutral-100 dark:hover:bg-neutral-800 transition-colors disabled:opacity-20 cursor-pointer"
                        title="Merge with previous segment"
                      >
                        <RiArrowUpLine className="h-3.5 w-3.5" />
                      </button>

                      {/* Merge Down Button */}
                      <button
                        type="button"
                        onClick={() => handleMergeSegment(seg.id, "next")}
                        disabled={idx === localSegments.length - 1}
                        className="p-1 rounded text-neutral-500 hover:text-neutral-900 dark:hover:text-neutral-100 hover:bg-neutral-100 dark:hover:bg-neutral-800 transition-colors disabled:opacity-20 cursor-pointer"
                        title="Merge with next segment"
                      >
                        <RiArrowDownLine className="h-3.5 w-3.5" />
                      </button>

                      <div className="w-[1px] h-3 bg-neutral-200 dark:bg-neutral-700 my-auto" />

                      {/* Set Atmosphere Ambience Button */}
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          setAtmosphereTargetSegment(seg);
                          setAtmospherePopoverOpen(true);
                        }}
                        className={`p-1 rounded transition-colors cursor-pointer ${
                          seg.atmosphere_id
                            ? "text-cyan-600 bg-cyan-50 dark:bg-cyan-950/40 font-semibold"
                            : "text-neutral-500 hover:text-neutral-900 dark:hover:text-neutral-100 hover:bg-neutral-100 dark:hover:bg-neutral-800"
                        }`}
                        title={seg.atmosphere_id ? `Atmosphere: ${seg.atmosphere_name}` : "Set Atmosphere / Ambience"}
                      >
                        <RiEqualizerLine className="w-3.5 h-3.5" />
                      </button>

                      {/* Set Voice Filter DSP Button */}
                      <SegmentSpeakerPopover
                        segment={seg}
                        characters={characters}
                        initialTab="filter"
                        onUpdate={(payload) => handleUpdateSegment(seg.id, payload)}
                      >
                        <button
                          type="button"
                          className={`p-1 rounded transition-colors cursor-pointer ${
                            seg.voice_filter_id
                              ? "text-purple-600 bg-purple-50 dark:bg-purple-950/40 font-semibold"
                              : "text-neutral-500 hover:text-neutral-900 dark:hover:text-neutral-100 hover:bg-neutral-100 dark:hover:bg-neutral-800"
                          }`}
                          title={
                            seg.voice_filter_id
                              ? `Voice Filter: ${findVoiceFilterById(seg.voice_filter_id)?.name || seg.voice_filter_id}`
                              : "Apply Voice Filter DSP"
                          }
                        >
                          <span className="text-xs">🎛️</span>
                        </button>
                      </SegmentSpeakerPopover>
                    </div>

                    {/* Dialogue Cue Header with Refined Theatrical Direction */}
                    {isDialogue && (
                      <div className="flex items-center gap-2 text-xs mb-1.5 flex-wrap">
                        <SegmentSpeakerPopover
                          segment={seg}
                          characters={characters}
                          onUpdate={(payload) => handleUpdateSegment(seg.id, payload)}
                        >
                          <button
                            type="button"
                            className="inline-flex items-center gap-1.5 py-0.5 rounded-md hover:bg-neutral-200/50 dark:hover:bg-white/[0.06] transition-colors cursor-pointer group/spk"
                          >
                            {seg.speaker && seg.speaker !== "Unassigned" ? (
                              <CharacterAvatar
                                name={seg.speaker}
                                gender={gender}
                                className="w-4 h-4 rounded-full shrink-0 shadow-2xs"
                              />
                            ) : (
                              <span
                                className={`w-4 h-4 rounded-full flex items-center justify-center text-[9px] font-mono font-bold shrink-0 ${
                                  gender === "female"
                                    ? "bg-rose-500/15 text-rose-600 dark:text-rose-400 ring-1 ring-rose-500/25"
                                    : gender === "male"
                                      ? "bg-sky-500/15 text-sky-600 dark:text-sky-400 ring-1 ring-sky-500/25"
                                      : "bg-neutral-500/15 text-neutral-600 dark:text-neutral-400 ring-1 ring-neutral-500/25"
                                }`}
                              >
                                {getInitials(seg.speaker || "CH")}
                              </span>
                            )}

                            <span
                              className={`font-semibold text-[12px] tracking-tight ${
                                !seg.speaker || seg.speaker === "Unassigned"
                                  ? "text-amber-700 dark:text-amber-400 italic font-medium"
                                  : "text-neutral-800 dark:text-neutral-200 group-hover/spk:text-primary"
                              }`}
                            >
                              {seg.speaker || "Unassigned"}
                            </span>
                          </button>
                        </SegmentSpeakerPopover>

                        {/* Emotion Script Cue (Parenthetical stage direction style) */}
                        {seg.emotion && (
                          <span className="text-[11.5px] font-serif italic text-neutral-400 dark:text-neutral-500 select-none">
                            ({seg.emotion.replace(/^\[|\]$/g, "")})
                          </span>
                        )}

                        {/* IndexTTS 2.5 8-Vector Emotion Profile Inspector & Editor */}
                        <EmotionProfilePopover
                          profile={seg.emotion_profile}
                          isNarration={
                            !seg.is_dialogue ||
                            seg.delivery_type === "narration" ||
                            seg.delivery_type === "internal_thought"
                          }
                          onSave={(nextProfile) =>
                            handleUpdateSegment(seg.id, {
                              emotion_profile: nextProfile,
                            })
                          }
                        />

                        {/* Continuation Tags */}
                        {seg.continuation_type === "starts_phrase" && (
                          <span className="text-[10px] font-mono text-neutral-400 dark:text-neutral-500 tracking-tight">
                            ↳ split
                          </span>
                        )}
                        {seg.continuation_type === "completes_phrase" && (
                          <span className="text-[10px] font-mono text-neutral-400 dark:text-neutral-500 tracking-tight">
                            ↳ resolves
                          </span>
                        )}
                        {/* Voice Filter Badge */}
                        {activeFilterPreset && (
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              playAuditionVoiceFilter(activeFilterPreset.id, seg.text.slice(0, 80));
                            }}
                            className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] font-mono font-medium bg-purple-50 text-purple-700 dark:bg-purple-950/40 dark:text-purple-300 border border-purple-200/60 dark:border-purple-800/60 hover:bg-purple-100 dark:hover:bg-purple-900/40 cursor-pointer transition-colors shadow-2xs select-none"
                            title={`Voice Filter: ${activeFilterPreset.name} (Click to audition Web Audio DSP)`}
                          >
                            <span>🎛️</span>
                            <span>{activeFilterPreset.name.split("/")[0].trim()}</span>
                          </button>
                        )}
                        {seg.audio_url && (
                          <>
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                chapterAudio.auditionTake(seg.id, seg.audio_url);
                              }}
                              className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] font-mono font-medium bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-400 border border-emerald-200/60 dark:border-emerald-800/60 cursor-pointer hover:bg-emerald-100 dark:hover:bg-emerald-900/40 transition-colors select-none"
                              title="Audition isolated line take"
                            >
                              <RiVolumeUpLine className="w-2.5 h-2.5" />
                              <span>Take</span>
                              {seg.duration_ms ? (
                                <span className="opacity-70">({(seg.duration_ms / 1000).toFixed(1)}s)</span>
                              ) : null}
                            </button>
                            <TakeFreshnessPill
                              freshness={seg.take_freshness}
                              reasons={seg.stale_reasons}
                            />
                          </>
                        )}
                      </div>
                    )}

                    {/* Internal Thought Cue Header */}
                    {isThought && (
                      <div className="flex items-center gap-1.5 text-[11px] font-sans text-amber-600 dark:text-amber-400/90 font-medium mb-1 select-none flex-wrap">
                        <span className="w-1.5 h-1.5 rounded-full bg-amber-400 dark:bg-amber-500" />
                        <span className="uppercase tracking-wider text-[10px] font-semibold">Thought</span>
                        <span className="text-neutral-300 dark:text-neutral-700">·</span>
                        <span className="text-neutral-600 dark:text-neutral-300 font-normal">{seg.speaker || "Narrator"}</span>
                        {activeFilterPreset && (
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              playAuditionVoiceFilter(activeFilterPreset.id, seg.text.slice(0, 80));
                            }}
                            className="inline-flex items-center gap-1 px-1.5 py-0.2 rounded text-[9px] font-mono font-medium bg-purple-50 text-purple-700 dark:bg-purple-950/40 dark:text-purple-300 border border-purple-200/60 dark:border-purple-800/60 hover:bg-purple-100 dark:hover:bg-purple-900/40 cursor-pointer transition-colors shadow-2xs select-none"
                            title={`Voice Filter: ${activeFilterPreset.name} (Click to audition)`}
                          >
                            <span>🎛️</span>
                            <span>{activeFilterPreset.name.split("/")[0].trim()}</span>
                          </button>
                        )}
                        {seg.audio_url && (
                          <div className="inline-flex items-center gap-1.5 ml-auto">
                            <TakeFreshnessPill
                              freshness={seg.take_freshness}
                              reasons={seg.stale_reasons}
                            />
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                chapterAudio.auditionTake(seg.id, seg.audio_url);
                              }}
                              className="inline-flex items-center gap-1 px-1.5 py-0.2 rounded text-[10px] font-mono font-medium bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-400 border border-emerald-200/60 dark:border-emerald-800/60 cursor-pointer hover:bg-emerald-100 dark:hover:bg-emerald-900/40 transition-colors select-none"
                              title="Audition isolated line take"
                            >
                              <RiVolumeUpLine className="w-2.5 h-2.5" />
                              <span>Take</span>
                            </button>
                          </div>
                        )}
                      </div>
                    )}

                    {/* System Interface Cue Header */}
                    {isSystem && (
                      <div className="flex items-center gap-1.5 text-[10px] font-mono font-semibold tracking-widest uppercase text-cyan-600 dark:text-cyan-400 mb-1 select-none flex-wrap">
                        <span className="w-1.5 h-1.5 rounded-full bg-cyan-400 dark:bg-cyan-500 animate-pulse" />
                        <span>System / Interface</span>
                        {activeFilterPreset && (
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              playAuditionVoiceFilter(activeFilterPreset.id, seg.text.slice(0, 80));
                            }}
                            className="inline-flex items-center gap-1 px-1.5 py-0.2 rounded text-[9px] font-mono font-medium bg-purple-50 text-purple-700 dark:bg-purple-950/40 dark:text-purple-300 border border-purple-200/60 dark:border-purple-800/60 hover:bg-purple-100 dark:hover:bg-purple-900/40 cursor-pointer transition-colors shadow-2xs select-none ml-1"
                            title={`Voice Filter: ${activeFilterPreset.name} (Click to audition)`}
                          >
                            <span>🎛️</span>
                            <span>{activeFilterPreset.name.split("/")[0].trim()}</span>
                          </button>
                        )}
                        {seg.audio_url && (
                          <div className="inline-flex items-center gap-1.5 ml-auto">
                            <TakeFreshnessPill
                              freshness={seg.take_freshness}
                              reasons={seg.stale_reasons}
                            />
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                chapterAudio.auditionTake(seg.id, seg.audio_url);
                              }}
                              className="inline-flex items-center gap-1 px-1.5 py-0.2 rounded text-[10px] font-mono font-medium bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-400 border border-emerald-200/60 dark:border-emerald-800/60 cursor-pointer hover:bg-emerald-100 dark:hover:bg-emerald-900/40 transition-colors select-none"
                              title="Audition isolated line take"
                            >
                              <RiVolumeUpLine className="w-2.5 h-2.5" />
                              <span>Take</span>
                            </button>
                          </div>
                        )}
                      </div>
                    )}

                    {/* Narration Take Cue Header */}
                    {!isDialogue && !isThought && !isSystem && (seg.audio_url || activeFilterPreset) && (
                      <div className="flex items-center gap-1.5 text-[11px] font-sans text-neutral-500 mb-1 select-none flex-wrap">
                        {activeFilterPreset && (
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              playAuditionVoiceFilter(activeFilterPreset.id, seg.text.slice(0, 80));
                            }}
                            className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] font-mono font-medium bg-purple-50 text-purple-700 dark:bg-purple-950/40 dark:text-purple-300 border border-purple-200/60 dark:border-purple-800/60 hover:bg-purple-100 dark:hover:bg-purple-900/40 cursor-pointer transition-colors shadow-2xs select-none"
                            title={`Voice Filter: ${activeFilterPreset.name} (Click to audition)`}
                          >
                            <span>🎛️</span>
                            <span>{activeFilterPreset.name.split("/")[0].trim()}</span>
                          </button>
                        )}
                        {seg.audio_url && (
                          <>
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                chapterAudio.auditionTake(seg.id, seg.audio_url);
                              }}
                              className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] font-mono font-medium bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-400 border border-emerald-200/60 dark:border-emerald-800/60 cursor-pointer hover:bg-emerald-100 dark:hover:bg-emerald-900/40 transition-colors"
                              title="Audition isolated line take"
                            >
                              <RiVolumeUpLine className="w-2.5 h-2.5" />
                              <span>Take</span>
                              {seg.duration_ms ? (
                                <span className="opacity-70">({(seg.duration_ms / 1000).toFixed(1)}s)</span>
                              ) : null}
                            </button>
                            <TakeFreshnessPill
                              freshness={seg.take_freshness}
                              reasons={seg.stale_reasons}
                            />
                          </>
                        )}
                      </div>
                    )}

                    {/* Segment Text or Inline Editor */}
                    {isEditing ? (
                      <div className="space-y-2 mt-1">
                        <textarea
                          ref={textareaRef}
                          value={editingText}
                          onChange={(e) => setEditingText(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key === "Enter" && !e.shiftKey) {
                              e.preventDefault();
                              saveInlineEdit();
                            } else if (e.key === "Escape") {
                              cancelInlineEdit();
                            }
                          }}
                          className={`w-full p-3 rounded-xl border border-neutral-900 dark:border-neutral-100 bg-white dark:bg-neutral-900 font-serif text-neutral-900 dark:text-neutral-100 focus:outline-none shadow-xs resize-y ${getFontSizeClass()}`}
                          rows={Math.max(2, Math.ceil(editingText.length / 60))}
                        />
                        <div className="flex items-center justify-between text-[11px] text-neutral-400">
                          <span>Enter to save · Shift+Enter for newline · Esc to cancel</span>
                          <div className="flex items-center gap-2">
                            <button
                              type="button"
                              onClick={cancelInlineEdit}
                              className="px-2.5 py-1 rounded-lg hover:bg-neutral-200 dark:hover:bg-neutral-700 cursor-pointer text-neutral-600 dark:text-neutral-300 font-medium"
                            >
                              Cancel
                            </button>
                            <button
                              type="button"
                              onClick={saveInlineEdit}
                              className="px-3 py-1 rounded-lg bg-neutral-900 hover:bg-neutral-800 dark:bg-neutral-100 dark:hover:bg-neutral-200 text-white dark:text-neutral-900 font-semibold cursor-pointer shadow-2xs"
                            >
                              Save
                            </button>
                          </div>
                        </div>
                      </div>
                    ) : (
                      <p
                        onDoubleClick={() => startInlineEdit(seg)}
                        title="Double-click to edit text"
                        className={`cursor-text select-text pr-12 sm:pr-14 transition-colors ${getFontSizeClass()} ${
                          isSystem
                            ? "font-mono text-cyan-950 dark:text-cyan-100"
                            : isDialogue
                              ? "font-serif text-neutral-900 dark:text-neutral-100 font-normal"
                              : isThought
                                ? "font-serif italic text-neutral-800 dark:text-neutral-200"
                                : "font-serif text-neutral-800 dark:text-neutral-200"
                        }`}
                      >
                        {(isActiveSegment && chapterAudio.isGenerated) || isAuditioning ? (
                          <span className="bg-amber-200/60 dark:bg-amber-400/25 text-neutral-900 dark:text-neutral-100 rounded px-1 py-0.5 box-decoration-clone">
                            {renderSegmentTextWithCues(seg)}
                          </span>
                        ) : (
                          renderSegmentTextWithCues(seg)
                        )}
                      </p>
                    )}
                  </div>
                );
              })
            ) : isFilterActive ? (
              <div className="py-16 text-center space-y-3 select-none">
                <div className="w-10 h-10 rounded-full bg-neutral-100 dark:bg-[#18191e] border border-neutral-200/60 dark:border-white/[0.06] text-neutral-400 flex items-center justify-center mx-auto">
                  <RiSearchLine className="h-4 w-4" />
                </div>
                <div className="space-y-1">
                  <p className="text-xs font-semibold text-neutral-800 dark:text-neutral-200">
                    No segments match your filters
                  </p>
                  <p className="text-[11px] text-neutral-400 dark:text-neutral-500 max-w-xs mx-auto">
                    {searchQuery
                      ? `No results found for "${searchQuery}" in this chapter.`
                      : "No segments match the selected delivery or character filters."}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={clearAllFilters}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-neutral-900 dark:bg-neutral-100 text-white dark:text-neutral-900 text-xs font-semibold hover:bg-neutral-800 dark:hover:bg-neutral-200 transition-colors cursor-pointer shadow-2xs"
                >
                  <RiCloseLine className="h-3.5 w-3.5" />
                  <span>Reset filters</span>
                </button>
              </div>
            ) : (
              <p className="text-sm font-serif text-neutral-500 dark:text-neutral-400 italic">
                No content parsed for this chapter yet.
              </p>
            )}

            {/* Chapter End Asterism Footnote */}
            {filteredSegments.length > 0 && !isFilterActive && (
              <div className="pt-12 pb-6 text-center select-none">
                <div className="inline-flex items-center gap-2 text-neutral-300 dark:text-neutral-700 text-xs">
                  <span>✦</span>
                  <span>✦</span>
                  <span>✦</span>
                </div>
                <p className="text-[11px] font-sans font-medium text-neutral-400 dark:text-neutral-500 uppercase tracking-widest mt-2">
                  End of Chapter {chapter.chapter_number > 0 ? chapter.chapter_number : "Prelude"}
                </p>
              </div>
            )}
          </div>
        </ScrollFade>
      )}

      {/* Discreet Floating Resume Auto-Scroll Pill */}
      {activeTab === "parsed_chapters" &&
        isAutoScrollSuspended &&
        chapterAudio.isPlaying &&
        chapterAudio.autoScroll && (
          <div className="fixed bottom-18 right-8 z-40 animate-in fade-in slide-in-from-bottom-2 duration-150 pointer-events-auto">
            <button
              type="button"
              onClick={() => {
                userScrollingRef.current = false;
                setIsAutoScrollSuspended(false);
                if (chapterAudio.activeSegmentId) {
                  scrollToSegmentElement(chapterAudio.activeSegmentId, true);
                }
              }}
              className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-full bg-neutral-900/90 text-white dark:bg-neutral-100/90 dark:text-neutral-900 text-xs font-semibold shadow-lg hover:scale-105 active:scale-95 transition-all cursor-pointer backdrop-blur-md border border-white/10 dark:border-black/10"
              title="Click to resume following the playing line"
            >
              <RiFocus3Line className="w-3.5 h-3.5" />
              <span>Resume Follow</span>
            </button>
          </div>
        )}

      {/* ElevenLabs-Style Studio Bottom Audio Player */}
      {activeTab === "parsed_chapters" && localSegments.length > 0 && (
        <ChapterAudioPlayer
          audio={chapterAudio}
          projectId={projectId}
          chapterId={chapter.id}
          chapterTitle={chapter.title}
          chapterNumber={chapter.chapter_number}
          segments={localSegments}
          onOpenGenerateModal={() => {
            setGenerateSegmentScope("all");
            setGenerateModalOpen(true);
          }}
          onResumeRemaining={() => {
            setGenerateSegmentScope("missing_and_stale");
            setGenerateModalOpen(true);
          }}
        />
      )}

      {/* Floating Canvas Quick-Action Pill (Pronunciation & Foley SFX) */}
      {activeTab === "parsed_chapters" && selectionState && !quickPopoverOpen && !foleyPopoverOpen && (
        <div
          style={{
            position: "fixed",
            top: `${Math.max(12, selectionState.rect.top - 36)}px`,
            left: `${selectionState.rect.left + selectionState.rect.width / 2}px`,
            transform: "translateX(-50%)",
            zIndex: 55,
          }}
          className="animate-in fade-in zoom-in-95 pointer-events-auto select-none flex items-center gap-1 bg-neutral-900 dark:bg-neutral-100 text-white dark:text-neutral-900 rounded-full p-1 shadow-xl border border-neutral-700/50 dark:border-neutral-300/50"
        >
          <button
            type="button"
            onMouseDown={(e) => {
              // Prevent browser from clearing selection before click completes
              e.preventDefault();
            }}
            onClick={(e) => {
              e.preventDefault();
              e.stopPropagation();
              setQuickPopoverPhrase(selectionState.phrase);
              setQuickPopoverPosition({
                top: selectionState.rect.top,
                left: selectionState.rect.left + selectionState.rect.width / 2,
              });
              setQuickPopoverOpen(true);
              setSelectionState(null);
            }}
            className="px-2.5 py-1 rounded-full text-xs font-semibold flex items-center gap-1.5 hover:bg-white/10 dark:hover:bg-black/10 active:scale-95 transition-all cursor-pointer"
          >
            <RiVolumeUpLine className="w-3.5 h-3.5 text-primary" />
            <span>Pronounce</span>
          </button>

          <div className="w-[1px] h-3 bg-neutral-700 dark:bg-neutral-300 my-auto" />

          <button
            type="button"
            onMouseDown={(e) => {
              e.preventDefault();
            }}
            onClick={(e) => {
              e.preventDefault();
              e.stopPropagation();
              setFoleyTargetPhrase(selectionState.phrase);
              setFoleyTargetSegmentId(selectionState.segmentId || null);
              setFoleyEditingCue(null);
              setFoleyPopoverPosition({
                top: selectionState.rect.top,
                left: selectionState.rect.left + selectionState.rect.width / 2,
              });
              setFoleyPopoverOpen(true);
              setSelectionState(null);
            }}
            className="px-2.5 py-1 rounded-full text-xs font-semibold flex items-center gap-1.5 hover:bg-white/10 dark:hover:bg-black/10 active:scale-95 transition-all cursor-pointer"
          >
            <RiVolumeUpLine className="w-3.5 h-3.5" />
            <span>Foley SFX</span>
          </button>
        </div>
      )}

      {/* Canvas Pronunciation Quick-Action Popover */}
      <PronunciationQuickPopover
        projectId={projectId}
        chapterId={chapter?.id}
        chapterTitle={chapter?.title}
        initialPhrase={quickPopoverPhrase}
        position={quickPopoverPosition}
        isOpen={quickPopoverOpen}
        existingRules={pronunciationRules}
        onClose={() => {
          setQuickPopoverOpen(false);
          setQuickPopoverPhrase("");
          setQuickPopoverPosition(null);
        }}
        onSaved={(phrase, replacement) => {
          mutatePronunciationRules();
          showNotification(`Pronunciation rule saved: "${phrase}" → "${replacement}"`);
          onChapterMutate?.();
        }}
        onDeleted={(phrase) => {
          mutatePronunciationRules();
          showNotification(`Pronunciation rule removed for "${phrase}"`);
          onChapterMutate?.();
        }}
      />

      {/* Canvas Foley SFX Quick-Action Popover */}
      <AttachFoleyPopover
        projectId={projectId}
        targetPhrase={foleyTargetPhrase}
        initialCue={foleyEditingCue}
        position={foleyPopoverPosition}
        isOpen={foleyPopoverOpen}
        onClose={() => {
          setFoleyPopoverOpen(false);
          setFoleyTargetPhrase("");
          setFoleyTargetSegmentId(null);
          setFoleyEditingCue(null);
          setFoleyPopoverPosition(null);
        }}
        onAttach={handleAttachFoleyCue}
        onRemove={() => {
          if (foleyTargetSegmentId && foleyEditingCue) {
            handleRemoveFoleyCue(foleyTargetSegmentId, foleyEditingCue.id);
          }
        }}
        onCreateNewSFX={() => {
          setCreateSFXCategory("foley");
          setCreateSFXOpen(true);
        }}
      />

      {/* Segment Atmosphere Popover */}
      {atmosphereTargetSegment && (
        <SegmentAtmospherePopover
          projectId={projectId}
          currentSegment={atmosphereTargetSegment}
          allSegments={localSegments}
          isOpen={atmospherePopoverOpen}
          onClose={() => {
            setAtmospherePopoverOpen(false);
            setAtmosphereTargetSegment(null);
          }}
          onApplied={() => {
            onChapterMutate?.();
            showNotification("Atmosphere ambience updated");
          }}
          onCreateNewSFX={() => {
            setCreateSFXCategory("atmosphere");
            setCreateSFXOpen(true);
          }}
        />
      )}

      {/* Quick SFX Upload Dialog */}
      <CreateSFXDialog
        open={createSFXOpen}
        onOpenChange={setCreateSFXOpen}
        projectId={projectId}
        defaultCategory={createSFXCategory}
        onSFXCreated={() => {
          showNotification("Sound effect uploaded successfully");
        }}
      />

      {/* Split Segment Dialog */}
      <SegmentSplitDialog
        segment={splitTargetSegment}
        open={splitDialogOpen}
        onOpenChange={setSplitDialogOpen}
        onConfirmSplit={handleConfirmSplit}
      />

      {/* Chapter Tag Confirmation Modal */}
      <ChapterTagConfirmDialog
        open={tagConfirmDialogOpen}
        onOpenChange={setTagConfirmDialogOpen}
        chapterNumber={chapter.chapter_number}
        chapterTitle={chapter.title}
        totalDialogueCount={totalDialogueCount}
        taggedDialogueCount={taggedDialogueCount}
        onConfirm={async ({ force, allowOfflineHeuristic }) => {
          if (onTagChapter) {
            await onTagChapter(chapter.id, {
              force,
              allow_offline_heuristic: allowOfflineHeuristic,
              resume: !force,
            });
          }
        }}
      />

      {/* Chapter Dialogue Preview Modal */}
      <ChapterDialoguePreviewDialog
        open={dialoguePreviewOpen}
        onOpenChange={setDialoguePreviewOpen}
        chapterNumber={chapter.chapter_number}
        chapterTitle={chapter.title}
        segments={localSegments}
        onCopied={() => showNotification("Dialogue lines copied to clipboard")}
      />

      {/* Hidden File Input for Document Import */}
      <input
        ref={fileInputRef}
        type="file"
        accept=".txt,.md,.text"
        className="hidden"
        onChange={handleFileSelect}
      />

      {/* Unified Audio Synthesis & TTS Model Casting Dialog */}
      <GenerateAudioDialog
        open={generateModalOpen}
        onOpenChange={setGenerateModalOpen}
        projectId={projectId}
        chapters={[chapter]}
        activeChapterId={chapter.id}
        initialScope="active"
        initialSegmentScope={generateSegmentScope}
        onSingleChapterGenerate={async (options) => {
          await chapterAudio.startGeneration(options);
          onChapterMutate?.();
        }}
        onCharactersMutate={() => mutateCharacters?.()}
      />

      {/* URL Import Modal */}
      <UrlImportDialog
        open={urlImportOpen}
        onOpenChange={setUrlImportOpen}
        projectId={projectId}
        onImport={(text) => {
          setDraftText(text);
          showNotification("Content imported from URL into chapter draft");
        }}
      />
    </div>
  );
}
