import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import useSWR from "swr";
import { RiArrowLeftLine, RiEqualizerLine, RiFolderOpenLine } from "@remixicon/react";
import type { Chapter, Project, SegmentAlignment } from "@novelova/shared-types";
import {
  ResizableHandle,
  ResizablePanel,
  ResizablePanelGroup,
} from "@/components/ui/resizable";
import { GlobalLoading } from "@/components/ui/global-loading";
import { getProject, getProjects } from "@/services/projects";
import { getChapterDetail, getChapters } from "@/services/chapters";
import { GenerateAudioDialog } from "../project-workspace/components/generate-audio-dialog";
import { generateChapterAudio } from "@/services/chapters";
import { StudioAudioCache, type AudioPacingDefaults } from "./components/studio-audio-cache";
import { StudioTopBar } from "./components/studio-top-bar";
import { StudioScriptPane } from "./components/studio-script-pane";
import { StudioClipInspector } from "./components/studio-clip-inspector";
import { StudioJoinInspector } from "./components/studio-join-inspector";
import { StudioQualityReport } from "./components/studio-quality-report";
import { StudioTimeline } from "./components/studio-timeline";
import { cn } from "@/lib/utils";

type InspectorTab = "clip" | "join" | "quality";

export function StudioPage() {
  const { projectId, chapterId } = useParams<{
    projectId?: string;
    chapterId?: string;
  }>();
  const navigate = useNavigate();

  // Standalone /studio landing picker when no projectId/chapterId is in URL
  const { data: projectsPage, isLoading: loadingProjects } = useSWR(
    !projectId ? "studio-projects-picker" : null,
    () => getProjects(),
  );
  const projectsList = projectsPage?.items || [];

  const { data: project } = useSWR<Project>(
    projectId ? `studio-project-${projectId}` : null,
    () => getProject(projectId!),
  );

  const { data: chapters = [] } = useSWR<Chapter[]>(
    projectId ? `studio-chapters-${projectId}` : null,
    () => getChapters(projectId!),
  );

  const resolvedChapterId = chapterId || chapters[0]?.id;

  const {
    data: chapter,
    isLoading: loadingChapter,
    mutate: mutateChapter,
  } = useSWR<Chapter>(
    projectId && resolvedChapterId ? `studio-chapter-${projectId}-${resolvedChapterId}` : null,
    () => getChapterDetail(projectId!, resolvedChapterId!),
  );

  // Redirect /studio/:projectId -> /studio/:projectId/:firstChapterId
  useEffect(() => {
    if (projectId && !chapterId && chapters.length > 0) {
      navigate(`/studio/${projectId}/${chapters[0].id}`, { replace: true });
    }
  }, [projectId, chapterId, chapters, navigate]);

  const audioCacheRef = useRef<StudioAudioCache | null>(null);
  if (!audioCacheRef.current) {
    audioCacheRef.current = new StudioAudioCache();
  }
  useEffect(() => {
    return () => {
      audioCacheRef.current?.dispose();
    };
  }, []);

  const segments = useMemo(() => chapter?.segments || [], [chapter?.segments]);

  const [selectedSegmentId, setSelectedSegmentId] = useState<string | null>(null);
  const [selectedJoinLeftId, setSelectedJoinLeftId] = useState<string | null>(null);
  const [inspectorTab, setInspectorTab] = useState<InspectorTab>("clip");
  const [activePlaybackSegmentId, setActivePlaybackSegmentId] = useState<string | null>(null);
  const [generateOpen, setGenerateOpen] = useState(false);
  const [generateSegmentScope, setGenerateSegmentScope] = useState<"all" | "missing_and_stale">(
    "missing_and_stale",
  );

  // Default selection to first segment when chapter loads
  useEffect(() => {
    if (segments.length > 0 && !segments.some((s) => s.id === selectedSegmentId)) {
      setSelectedSegmentId(segments[0].id);
      setSelectedJoinLeftId(null);
      setInspectorTab("clip");
    }
  }, [segments, selectedSegmentId]);

  const parsedAlignments: SegmentAlignment[] = useMemo(() => {
    if (!chapter?.alignment_json) return [];
    try {
      const arr = JSON.parse(chapter.alignment_json);
      return Array.isArray(arr) ? arr : [];
    } catch {
      return [];
    }
  }, [chapter?.alignment_json]);

  const pacingConfig = useMemo<Partial<AudioPacingDefaults> | null>(() => {
    const raw = (project as Project & { settings?: { audio_pacing?: Partial<AudioPacingDefaults> } })
      ?.settings?.audio_pacing;
    return raw ?? null;
  }, [project]);

  const selectedSegmentIndex = useMemo(
    () => segments.findIndex((s) => s.id === selectedSegmentId),
    [segments, selectedSegmentId],
  );
  const selectedSegment =
    selectedSegmentIndex >= 0 ? segments[selectedSegmentIndex] : segments[0];

  const joinLeftIndex = useMemo(() => {
    const targetId = selectedJoinLeftId || selectedSegment?.id;
    return segments.findIndex((s) => s.id === targetId);
  }, [segments, selectedJoinLeftId, selectedSegment?.id]);
  const joinLeftSegment = joinLeftIndex >= 0 ? segments[joinLeftIndex] : segments[0];
  const joinRightSegment =
    joinLeftIndex >= 0 && joinLeftIndex + 1 < segments.length
      ? segments[joinLeftIndex + 1]
      : undefined;

  // Standalone /studio picker view
  if (!projectId) {
    if (loadingProjects) return <GlobalLoading text="Loading Studio...." />;
    return (
      <div className="min-h-screen bg-background text-foreground flex flex-col">
        <header className="h-13 border-b border-border/80 px-4 sm:px-6 flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <Link
              to="/projects"
              className="inline-flex items-center gap-1.5 text-xs font-medium text-muted-foreground hover:text-foreground"
            >
              <RiArrowLeftLine className="h-4 w-4" />
              <span>Projects</span>
            </Link>
            <span className="text-border">/</span>
            <span className="text-sm font-semibold flex items-center gap-1.5">
              <RiEqualizerLine className="h-4 w-4 text-emerald-600 dark:text-emerald-400" />
              Audio Studio
            </span>
          </div>
        </header>

        <main className="max-w-3xl w-full mx-auto px-6 py-10 space-y-6">
          <div>
            <h1 className="text-xl font-semibold tracking-tight">Open a project in Audio Studio</h1>
            <p className="text-sm text-muted-foreground mt-1">
              Inspect audio joins, audition waveforms, manage takes, and rebuild chapter masters.
            </p>
          </div>

          <div className="grid gap-3">
            {projectsList.map((p) => (
              <Link
                key={p.id}
                to={`/studio/${p.id}`}
                className="rounded-xl border border-border/80 bg-card px-4 py-3.5 hover:border-foreground/30 transition-colors flex items-center justify-between gap-3"
              >
                <div className="min-w-0">
                  <div className="text-sm font-semibold text-foreground truncate">{p.title}</div>
                  <div className="text-xs text-muted-foreground mt-0.5">
                    {p.status_label || p.status}
                  </div>
                </div>
                <RiFolderOpenLine className="h-4 w-4 text-muted-foreground shrink-0" />
              </Link>
            ))}
          </div>
        </main>
      </div>
    );
  }

  if (loadingChapter || !chapter || !project) {
    return <GlobalLoading text="Loading Audio Studio...." />;
  }

  return (
    <div className="h-screen w-screen overflow-hidden flex flex-col bg-background text-foreground">
      <StudioTopBar
        project={project}
        chapters={chapters}
        chapter={chapter}
        onSelectChapter={(nextId) => navigate(`/studio/${project.id}/${nextId}`)}
        onChapterMutate={() => void mutateChapter()}
        onOpenGenerate={(segScope) => {
          setGenerateSegmentScope(segScope);
          setGenerateOpen(true);
        }}
      />

      <div className="flex-1 min-h-0">
        <ResizablePanelGroup direction="vertical">
          {/* Top Half: Synced Script + Right Contextual Inspector */}
          <ResizablePanel defaultSize={62} minSize={35}>
            <ResizablePanelGroup direction="horizontal">
              <ResizablePanel defaultSize={68} minSize={40}>
                <StudioScriptPane
                  segments={segments}
                  selectedSegmentId={selectedSegment?.id ?? null}
                  selectedJoinLeftId={inspectorTab === "join" ? (joinLeftSegment?.id ?? null) : null}
                  activePlaybackSegmentId={activePlaybackSegmentId}
                  pacingConfig={pacingConfig}
                  onSelectSegment={(id) => {
                    setSelectedSegmentId(id);
                    setInspectorTab("clip");
                  }}
                  onSelectJoin={(leftId) => {
                    setSelectedSegmentId(leftId);
                    setSelectedJoinLeftId(leftId);
                    setInspectorTab("join");
                  }}
                />
              </ResizablePanel>

              <ResizableHandle withHandle />

              <ResizablePanel defaultSize={32} minSize={24} maxSize={48}>
                <div className="h-full flex flex-col border-l border-border/60 bg-card/40">
                  {/* Inspector Mode Tabs (Clip vs Join vs Quality) */}
                  <div className="h-10 px-3 border-b border-border/70 flex items-center gap-1 shrink-0">
                    {(
                      [
                        { id: "clip", label: "Clip & Takes" },
                        { id: "join", label: "Inspect Join" },
                        { id: "quality", label: "Quality" },
                      ] as const
                    ).map((t) => (
                      <button
                        key={t.id}
                        type="button"
                        onClick={() => setInspectorTab(t.id)}
                        className={cn(
                          "px-2.5 py-1 rounded-md text-xs font-medium transition-colors cursor-pointer",
                          inspectorTab === t.id
                            ? "bg-foreground text-background"
                            : "text-muted-foreground hover:text-foreground hover:bg-muted",
                        )}
                      >
                        {t.label}
                      </button>
                    ))}
                  </div>

                  <div className="flex-1 overflow-y-auto">
                    {inspectorTab === "quality" ? (
                      <StudioQualityReport
                        projectId={project.id}
                        chapterId={chapter.id}
                        onJumpToSegment={(segId) => {
                          setSelectedSegmentId(segId);
                          setInspectorTab("clip");
                        }}
                      />
                    ) : inspectorTab === "join" && joinLeftSegment ? (
                      <StudioJoinInspector
                        projectId={project.id}
                        leftSegment={joinLeftSegment}
                        rightSegment={joinRightSegment}
                        leftIndex={Math.max(0, joinLeftIndex)}
                        pacingConfig={pacingConfig}
                        audioCache={audioCacheRef.current}
                        onPauseSaved={() => {
                          void mutateChapter();
                        }}
                      />
                    ) : selectedSegment ? (
                      <StudioClipInspector
                        projectId={project.id}
                        segment={selectedSegment}
                        segmentIndex={Math.max(0, selectedSegmentIndex)}
                        audioCache={audioCacheRef.current}
                        onTakeActivated={() => {
                          void mutateChapter();
                        }}
                      />
                    ) : (
                      <div className="p-6 text-xs text-muted-foreground">
                        Select a line or join to inspect its audio.
                      </div>
                    )}
                  </div>
                </div>
              </ResizablePanel>
            </ResizablePanelGroup>
          </ResizablePanel>

          <ResizableHandle withHandle />

          {/* Bottom Half: Multi-Track Chapter Timeline */}
          <ResizablePanel defaultSize={38} minSize={22} maxSize={60}>
            <StudioTimeline
              projectId={project.id}
              audioCache={audioCacheRef.current}
              segments={segments}
              alignments={parsedAlignments}
              masterAudioUrl={chapter.audio_url}
              pacingConfig={pacingConfig}
              selectedSegmentId={selectedSegment?.id ?? null}
              selectedJoinLeftId={inspectorTab === "join" ? (joinLeftSegment?.id ?? null) : null}
              onSelectSegment={(id) => {
                setSelectedSegmentId(id);
                setInspectorTab("clip");
              }}
              onSelectJoin={(leftId) => {
                setSelectedSegmentId(leftId);
                setSelectedJoinLeftId(leftId);
                setInspectorTab("join");
              }}
              onActivePlaybackSegmentChange={setActivePlaybackSegmentId}
            />
          </ResizablePanel>
        </ResizablePanelGroup>
      </div>

      <GenerateAudioDialog
        open={generateOpen}
        onOpenChange={setGenerateOpen}
        projectId={project.id}
        chapters={[chapter]}
        activeChapterId={chapter.id}
        initialScope="active"
        initialSegmentScope={generateSegmentScope}
        onSingleChapterGenerate={async (options) => {
          await generateChapterAudio(project.id, chapter.id, {
            preferred_tts_model: options.ttsModel,
            cache_to_dataset: options.cacheToDataset,
            allow_dev_offline: options.allowDevOffline,
            kaggle_account_id: options.kaggleAccountId,
            colab_account_id: options.colabAccountId,
            scope: options.scope ?? "missing_and_stale",
            include_unverified: options.includeUnverified ?? false,
          });
          void mutateChapter();
        }}
      />
    </div>
  );
}
