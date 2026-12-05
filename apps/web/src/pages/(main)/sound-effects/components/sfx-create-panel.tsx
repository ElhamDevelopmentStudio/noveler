import { useEffect, useMemo, useRef, useState } from "react";
import useSWR from "swr";
import {
  RiArrowDownSLine,
  RiArrowGoBackLine,
  RiCheckLine,
  RiCloseLine,
  RiEqualizerLine,
  RiFlaskLine,
  RiHistoryLine,
  RiInfinityLine,
  RiLoader4Line,
  RiMagicLine,
  RiSparklingLine,
  RiStarFill,
  RiStarLine,
} from "@remixicon/react";
import { toast } from "sonner";
import type { SFXItem } from "@novelova/shared-types";
import { Button } from "@/components/ui/button";
import { getColabAccounts } from "@/services/colab";
import { toggleSFXFavorite } from "@/services/sfx";
import {
  cancelStandaloneSfxJob,
  fetchStandaloneSfxVariationArrayBuffer,
  getStandaloneSfxJob,
  listSfxCreationModels,
  listStandaloneSfxJobs,
  saveStandaloneSfxVariations,
  sharpenSfxPrompt,
  startStandaloneSfxCreation,
  type SfxModelOption,
  type StandaloneSfxJob,
} from "@/services/sfx-creation";
import { SfxWaveform } from "./sfx-waveform";
import { cn } from "@/lib/utils";

interface SfxCreatePanelProps {
  initialItem?: SFXItem | null;
  inspectorOpen: boolean;
  onToggleInspector: () => void;
  onLibraryChanged: () => void;
}

const ACTIVE_SFX_JOB_KEY = "novelova:sfx-creation:active-job-id";
const SFX_FORM_CACHE_KEY = "novelova:sfx-creation:form-cache";

interface CachedSfxForm {
  modelId?: string;
  prompt?: string;
  durationAuto?: boolean;
  durationSeconds?: number;
  looping?: boolean;
  promptInfluence?: number;
  category?: "foley" | "atmosphere";
}

function readCachedSfxForm(): CachedSfxForm {
  try {
    const raw = window.localStorage.getItem(SFX_FORM_CACHE_KEY);
    if (raw) return JSON.parse(raw) as CachedSfxForm;
  } catch {
    // ignore
  }
  return {};
}

const SFX_PRESETS = [
  {
    label: "Rain on Tin Roof",
    prompt: "Steady night rain drumming on a corrugated tin roof with soft distant thunder",
    looping: true,
    category: "atmosphere" as const,
  },
  {
    label: "Sword Clash",
    prompt: "Sharp steel broadswords clashing violently with a bright metallic ring",
    looping: false,
    category: "foley" as const,
  },
  {
    label: "Medieval Tavern",
    prompt: "Warm crackling hearth fire, muffled wooden mugs clinking, quiet medieval tavern ambience",
    looping: true,
    category: "atmosphere" as const,
  },
  {
    label: "Heavy Oak Door",
    prompt: "Old heavy oak door creaking slowly open then latching shut in a stone hallway",
    looping: false,
    category: "foley" as const,
  },
];

const FALLBACK_SFX_MODELS: SfxModelOption[] = [
  {
    id: "tangoflux",
    name: "TangoFlux",
    hf_repo: "declare-lab/TangoFlux",
    tagline: "44.1 kHz · Fast flow-matching Foley",
    sample_rate: 44100,
    max_duration_seconds: 30,
    vram_gb: "~8 GB",
    channels: 2,
    license: "Apache 2.0",
    guidance_label: "Flow CFG Scale",
    requires_hf_token: false,
    is_default: true,
  },
  {
    id: "audioldm2",
    name: "AudioLDM 2",
    hf_repo: "cvssp/audioldm2",
    tagline: "Lightweight ~6 GB · Punchy impacts",
    sample_rate: 16000,
    max_duration_seconds: 15,
    vram_gb: "~6 GB",
    channels: 1,
    license: "CC-BY-NC-SA 4.0",
    guidance_label: "Diffusion CFG",
    requires_hf_token: false,
    is_default: false,
  },
  {
    id: "stable-audio-open",
    name: "Stable Audio Open 1.0",
    hf_repo: "stabilityai/stable-audio-open-1.0",
    tagline: "44.1 kHz stereo · Up to 47s soundscapes",
    sample_rate: 44100,
    max_duration_seconds: 47,
    vram_gb: "~10 GB",
    channels: 2,
    license: "Stability Community",
    guidance_label: "DiT CFG Scale",
    requires_hf_token: true,
    is_default: false,
  },
  {
    id: "moss-soundeffect",
    name: "MOSS-SoundEffect",
    hf_repo: "OpenMOSS-Team/MOSS-SoundEffect",
    tagline: "24 kHz · Film & game Foley (T4 offload)",
    sample_rate: 24000,
    max_duration_seconds: 20,
    vram_gb: "~8 GB (offload)",
    channels: 1,
    license: "Apache 2.0",
    guidance_label: "Audio Token Focus",
    requires_hf_token: false,
    is_default: false,
  },
];

function computeLiveSfxGuidanceReadout(modelId: string, influence: number): string[] {
  const p = Math.max(0, Math.min(1, influence));
  if (modelId === "audioldm2") {
    const cfg = p <= 0.5 ? 2.0 + 1.5 * (p / 0.5) : 3.5 + 2.5 * ((p - 0.5) / 0.5);
    const steps = p <= 0.5 ? Math.round(40 + 20 * (p / 0.5)) : Math.round(60 + 20 * ((p - 0.5) / 0.5));
    return [`cfg ${cfg.toFixed(1)}`, `${steps} steps`, "16 kHz"];
  }
  if (modelId === "stable-audio-open") {
    const cfg = p <= 0.5 ? 2.0 + 3.5 * (p / 0.5) : 5.5 + 3.5 * ((p - 0.5) / 0.5);
    const steps = p <= 0.5 ? Math.round(50 + 25 * (p / 0.5)) : Math.round(75 + 25 * ((p - 0.5) / 0.5));
    return [`cfg ${cfg.toFixed(1)}`, `${steps} steps`, "44.1 kHz"];
  }
  if (modelId === "moss-soundeffect") {
    const temp = p <= 0.5 ? 1.5 - 0.4 * (p / 0.5) : 1.1 - 0.4 * ((p - 0.5) / 0.5);
    const topP = p <= 0.5 ? 0.88 - 0.13 * (p / 0.5) : 0.75 - 0.2 * ((p - 0.5) / 0.5);
    return [`temp ${temp.toFixed(2)}`, `top_p ${topP.toFixed(2)}`, "24 kHz"];
  }
  const cfg = p <= 0.5 ? 1.5 + 2.0 * (p / 0.5) : 3.5 + 2.5 * ((p - 0.5) / 0.5);
  const steps = p <= 0.5 ? Math.round(25 + 10 * (p / 0.5)) : Math.round(35 + 15 * ((p - 0.5) / 0.5));
  return [`cfg ${cfg.toFixed(1)}`, `${steps} steps`, "44.1 kHz"];
}

function suggestSfxName(prompt: string): string {
  const stop = new Set(["a", "an", "the", "of", "in", "on", "with", "and", "or", "no"]);
  const words = prompt
    .replace(/[^a-zA-Z0-9\s-]/g, " ")
    .split(/\s+/)
    .filter((w) => w.length > 1 && !stop.has(w.toLowerCase()));
  if (words.length === 0) return "Sound Effect";
  return words
    .slice(0, 3)
    .map((w) => w.charAt(0).toUpperCase() + w.slice(1).toLowerCase())
    .join(" ");
}

function formatRelativeTime(iso?: string | null): string {
  if (!iso) return "";
  const diffSec = Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 1000));
  if (diffSec < 60) return "just now";
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)}m ago`;
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)}h ago`;
  return `${Math.floor(diffSec / 86400)}d ago`;
}

export function SfxCreatePanel({
  initialItem,
  inspectorOpen,
  onToggleInspector,
  onLibraryChanged,
}: SfxCreatePanelProps) {
  const cached = useMemo(() => readCachedSfxForm(), []);
  const { data: colabAccounts = [] } = useSWR("sfx-creation-colab-accounts", getColabAccounts);
  const { data: fetchedModels } = useSWR("sfx-creation-models", listSfxCreationModels);
  const { data: recentJobs = [], mutate: mutateRecentJobs } = useSWR(
    "sfx-creation-standalone-jobs",
    () => listStandaloneSfxJobs(12),
  );
  const models = fetchedModels && fetchedModels.length > 0 ? fetchedModels : FALLBACK_SFX_MODELS;

  const [inspectorTab, setInspectorTab] = useState<"settings" | "history">("settings");
  const [modelPickerOpen, setModelPickerOpen] = useState(false);

  const [modelId, setModelId] = useState(cached.modelId || "tangoflux");
  const [prompt, setPrompt] = useState(cached.prompt || "");
  const [unsharpenedPrompt, setUnsharpenedPrompt] = useState<string | null>(null);
  const [sharpening, setSharpening] = useState(false);

  // Settings
  const [looping, setLooping] = useState(cached.looping ?? false);
  const [durationAuto, setDurationAuto] = useState(cached.durationAuto ?? true);
  const [durationSeconds, setDurationSeconds] = useState(cached.durationSeconds ?? 5.0);
  const [promptInfluence, setPromptInfluence] = useState(cached.promptInfluence ?? 0.5);
  const [category, setCategory] = useState<"foley" | "atmosphere">(cached.category || "foley");
  const [colabAccountId, setColabAccountId] = useState("");
  const [allowDevOffline, setAllowDevOffline] = useState(false);

  // Active job & selection
  const [generating, setGenerating] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [job, setJob] = useState<StandaloneSfxJob | null>(null);
  const [selectedIndices, setSelectedIndices] = useState<number[]>([0]);
  const [activePlayIdx, setActivePlayIdx] = useState<number | null>(null);
  const [favoritedIds, setFavoritedIds] = useState<Record<string, boolean>>({});
  const hydratedRef = useRef(false);

  // Save state
  const [soundName, setSoundName] = useState("");
  const [destination, setDestination] = useState<"bank" | "draft">("bank");
  const [saving, setSaving] = useState(false);

  // Load settings when user clicks "Use Prompt" from Bank/Favorites/Drafts
  useEffect(() => {
    if (!initialItem) return;
    const cfg = (initialItem.design_settings_json || {}) as Record<string, unknown>;
    if (initialItem.prompt) setPrompt(initialItem.prompt);
    setLooping(Boolean(initialItem.is_looping));
    setCategory(initialItem.category === "atmosphere" ? "atmosphere" : "foley");
    if (typeof cfg.duration_auto === "boolean") setDurationAuto(cfg.duration_auto);
    if (typeof cfg.duration_seconds === "number") setDurationSeconds(cfg.duration_seconds);
    if (typeof cfg.prompt_influence === "number") setPromptInfluence(cfg.prompt_influence);
    if (typeof cfg.model_id === "string" && models.some((m) => m.id === cfg.model_id)) {
      setModelId(cfg.model_id);
    }
    setSoundName(initialItem.name);
  }, [initialItem, models]);

  // Cache form inputs
  useEffect(() => {
    try {
      window.localStorage.setItem(
        SFX_FORM_CACHE_KEY,
        JSON.stringify({
          modelId,
          prompt,
          durationAuto,
          durationSeconds,
          looping,
          promptInfluence,
          category,
        }),
      );
    } catch {
      // ignore
    }
  }, [modelId, prompt, durationAuto, durationSeconds, looping, promptInfluence, category]);

  // Hydrate running/recent job on reload
  useEffect(() => {
    if (hydratedRef.current || recentJobs.length === 0) return;
    hydratedRef.current = true;
    let savedId: string | null = null;
    try {
      savedId = window.localStorage.getItem(ACTIVE_SFX_JOB_KEY);
    } catch {
      // ignore
    }
    const target =
      recentJobs.find((j) => j.status === "running" || j.status === "queued") ||
      (savedId ? recentJobs.find((j) => j.job_id === savedId) : null) ||
      recentJobs[0];
    if (target) {
      setJob(target);
      if (!soundName && target.prompt) {
        setSoundName(suggestSfxName(target.original_prompt || target.prompt));
      }
      if (target.auto_drafted) onLibraryChanged();
    }
  }, [recentJobs, soundName, onLibraryChanged]);

  // Poll running Colab job every 4s
  useEffect(() => {
    if (!job || (job.status !== "running" && job.status !== "queued")) return;
    const timer = window.setInterval(async () => {
      try {
        const fresh = await getStandaloneSfxJob(job.job_id);
        setJob(fresh);
        if (fresh.status === "complete") {
          setSelectedIndices([0]);
          void mutateRecentJobs();
          onLibraryChanged();
          toast.success("3 sound takes ready & auto-saved to Drafts!");
        } else if (fresh.status === "failed") {
          void mutateRecentJobs();
          toast.error(fresh.error || "Sound effect generation failed on Colab.");
        }
      } catch (err: unknown) {
        const status = (err as { response?: { status?: number } })?.response?.status;
        if (status === 404) setJob(null);
      }
    }, 4000);
    return () => window.clearInterval(timer);
  }, [job, mutateRecentJobs, onLibraryChanged]);

  const activeModel = useMemo(
    () => models.find((m) => m.id === modelId) || models[0],
    [models, modelId],
  );
  const liveGuidanceChips = useMemo(
    () => computeLiveSfxGuidanceReadout(activeModel.id, promptInfluence),
    [activeModel.id, promptInfluence],
  );

  const handleSharpenPrompt = async () => {
    if (!prompt.trim() || sharpening) return;
    setSharpening(true);
    const original = prompt.trim();
    try {
      const res = await sharpenSfxPrompt(original, looping);
      setUnsharpenedPrompt(original);
      setPrompt(res.sharpened_prompt);
      setCategory(res.suggested_category);
      if (durationAuto) {
        setDurationSeconds(Math.min(activeModel.max_duration_seconds, res.suggested_duration));
      }
      toast.success("Prompt sharpened for sound design!");
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to sharpen prompt.");
    } finally {
      setSharpening(false);
    }
  };

  const handleGenerate = async () => {
    if (prompt.trim().length < 3) {
      toast.error("Describe the sound effect you want to create.");
      return;
    }
    setActivePlayIdx(null);
    setGenerating(true);
    try {
      const started = await startStandaloneSfxCreation({
        prompt: prompt.trim(),
        original_prompt: unsharpenedPrompt,
        model_id: activeModel.id,
        duration_seconds: durationAuto ? null : durationSeconds,
        duration_auto: durationAuto,
        looping,
        prompt_influence: promptInfluence,
        category,
        colab_account_id: colabAccountId || null,
        allow_dev_offline: allowDevOffline,
      });
      setJob(started);
      try {
        window.localStorage.setItem(ACTIVE_SFX_JOB_KEY, started.job_id);
      } catch {
        // ignore
      }
      void mutateRecentJobs();
      if (started.auto_drafted) onLibraryChanged();
      setSelectedIndices([0]);
      setSoundName(suggestSfxName(unsharpenedPrompt || prompt.trim()));
      toast.success(
        started.status === "complete"
          ? "3 sound takes ready & auto-saved to Drafts!"
          : `${activeModel.name} dispatched to Colab (auto-saves to Drafts when done).`,
      );
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to start sound generation.");
    } finally {
      setGenerating(false);
    }
  };

  const handleCancelJob = async () => {
    if (!job || cancelling) return;
    setCancelling(true);
    try {
      const updated = await cancelStandaloneSfxJob(job.job_id);
      setJob(updated);
      void mutateRecentJobs();
      if (updated.auto_drafted) onLibraryChanged();
      toast.info("Generation cancelled and Colab GPU released.");
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to cancel job.");
    } finally {
      setCancelling(false);
    }
  };

  const handleToggleTakeFavorite = async (draftSfxId?: string | null) => {
    if (!draftSfxId) return;
    try {
      const updated = await toggleSFXFavorite(draftSfxId);
      setFavoritedIds((prev) => ({ ...prev, [draftSfxId]: Boolean(updated.is_favorite) }));
      onLibraryChanged();
      toast.success(updated.is_favorite ? "Added to Favorites" : "Removed from Favorites");
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to toggle favorite.");
    }
  };

  const toggleSelected = (idx: number) => {
    setSelectedIndices((prev) =>
      prev.includes(idx) ? prev.filter((x) => x !== idx) : [...prev, idx].sort((a, b) => a - b),
    );
  };

  const handleSaveSelected = async () => {
    if (!job || selectedIndices.length === 0) {
      toast.error("Select at least one take to save.");
      return;
    }
    const cleanName = soundName.trim() || suggestSfxName(job.original_prompt || job.prompt);
    setSaving(true);
    try {
      const res = await saveStandaloneSfxVariations(job.job_id, {
        variation_indices: selectedIndices,
        name: cleanName,
        category,
        destination,
        is_global: true,
      });
      toast.success(
        `Saved ${res.count} sound${res.count > 1 ? "s" : ""} to ${
          destination === "bank" ? "Sound Bank" : "Drafts"
        }`,
      );
      onLibraryChanged();
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to save sound effects.");
    } finally {
      setSaving(false);
    }
  };

  const isRunning = job?.status === "running" || job?.status === "queued";

  return (
    <div className="flex-1 flex min-h-[calc(100vh-7.5rem)] relative">
      <div
        aria-hidden="true"
        className="pointer-events-none fixed inset-x-0 top-24 h-72 bg-[radial-gradient(ellipse_60%_50%_at_50%_0%,rgba(255,255,255,0.035),transparent_70%)]"
      />

      {/* CENTER EDITORIAL CANVAS */}
      <div className="flex-1 min-w-0 flex flex-col justify-between">
        <div className="w-full max-w-3xl mx-auto px-6 sm:px-10 py-8 sm:py-10 space-y-8 flex-1">
          {/* 1. Sound Description + LLM Sharpen Prompt */}
          <section className="space-y-3">
            <div className="flex items-center justify-between gap-2 flex-wrap">
              <label
                htmlFor="sfx-prompt"
                className="text-[11px] font-medium uppercase tracking-[0.12em] text-muted-foreground"
              >
                Sound Description
              </label>

              <div className="flex items-center gap-3">
                {unsharpenedPrompt && (
                  <button
                    type="button"
                    onClick={() => {
                      setPrompt(unsharpenedPrompt);
                      setUnsharpenedPrompt(null);
                    }}
                    className="inline-flex items-center gap-1 text-[11px] text-muted-foreground hover:text-foreground transition-colors cursor-pointer"
                  >
                    <RiArrowGoBackLine className="h-3 w-3" />
                    <span>Revert</span>
                  </button>
                )}

                <button
                  type="button"
                  disabled={!prompt.trim() || sharpening}
                  onClick={() => void handleSharpenPrompt()}
                  className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md border border-border/60 bg-muted/40 hover:bg-muted text-[11px] font-medium text-foreground/90 disabled:opacity-40 transition-colors cursor-pointer"
                  title="Use your configured LLM to sharpen this idea into a detailed Foley prompt"
                >
                  {sharpening ? (
                    <RiLoader4Line className="h-3 w-3 animate-spin" />
                  ) : (
                    <RiMagicLine className="h-3 w-3" />
                  )}
                  <span>{sharpening ? "Sharpening..." : "Sharpen Prompt"}</span>
                </button>
              </div>
            </div>

            <textarea
              id="sfx-prompt"
              rows={3}
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              onKeyDown={(e) => {
                if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
                  e.preventDefault();
                  void handleGenerate();
                }
              }}
              placeholder="Describe the sound effect — e.g. 'heavy rain drumming on a tin roof at night' or 'two steel swords clashing in a stone hall'..."
              className="w-full resize-none rounded-xl border border-border/50 bg-muted/[0.22] hover:border-border/80 focus:border-foreground/30 focus:bg-muted/[0.3] px-4 py-3.5 text-[15px] leading-relaxed text-foreground placeholder:text-muted-foreground/60 focus:outline-none transition-colors"
            />

            {/* Quick Presets + Inline Control Summary Pills */}
            <div className="flex items-center justify-between gap-2 flex-wrap">
              <div className="flex items-center gap-1.5 flex-wrap">
                {SFX_PRESETS.map((p) => (
                  <button
                    key={p.label}
                    type="button"
                    onClick={() => {
                      setPrompt(p.prompt);
                      setUnsharpenedPrompt(null);
                      setLooping(p.looping);
                      setCategory(p.category);
                    }}
                    className="px-2.5 py-1 rounded-md border border-border/45 bg-transparent hover:bg-muted/50 text-[11px] text-muted-foreground hover:text-foreground transition-colors cursor-pointer"
                  >
                    {p.label}
                  </button>
                ))}
              </div>

              <button
                type="button"
                onClick={() => {
                  if (!inspectorOpen) onToggleInspector();
                  setInspectorTab("settings");
                }}
                className="inline-flex items-center gap-2 text-[11px] text-muted-foreground hover:text-foreground transition-colors cursor-pointer font-mono"
              >
                <span className={cn(looping && "text-foreground")}>
                  ∞ {looping ? "On" : "Off"}
                </span>
                <span>·</span>
                <span>{durationAuto ? "Auto" : `${durationSeconds}s`}</span>
                <span>·</span>
                <span>{Math.round(promptInfluence * 100)}%</span>
              </button>
            </div>
          </section>

          {/* 2. Audition Takes (Real WaveSurfer.js Thin-Bar Tracks) */}
          {job && (
            <section className="space-y-4 pt-4 border-t border-border/40">
              <div className="flex items-center justify-between gap-3">
                <div className="space-y-0.5">
                  <div className="flex items-center gap-2 flex-wrap">
                    <h2 className="text-xs font-medium uppercase tracking-[0.12em] text-foreground/90">
                      Audition Takes
                    </h2>
                    {job.looping && (
                      <span className="inline-flex items-center gap-1 text-[10px] text-muted-foreground font-mono">
                        <RiInfinityLine className="h-3 w-3" />
                        Seamless Loop
                      </span>
                    )}
                    {job.auto_drafted && (
                      <span className="text-[10px] text-emerald-400/90 font-medium">
                        · Saved in Drafts
                      </span>
                    )}
                  </div>
                  <p className="text-xs text-muted-foreground">
                    {job.status === "complete"
                      ? "Audition each take, star your favorites, and promote 1–3 to your Sound Bank."
                      : job.status === "failed"
                        ? job.error || "Generation failed."
                        : job.stage ||
                          "Synthesizing 3 sound takes on Google Colab — safe to refresh."}
                  </p>
                </div>

                {isRunning && (
                  <div className="flex items-center gap-2 shrink-0">
                    <RiLoader4Line className="h-4 w-4 animate-spin text-muted-foreground" />
                    <button
                      type="button"
                      disabled={cancelling}
                      onClick={() => void handleCancelJob()}
                      className="h-7 px-2.5 rounded-md border border-border/70 text-[11px] text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors cursor-pointer"
                    >
                      {cancelling ? "Cancelling..." : "Cancel"}
                    </button>
                  </div>
                )}
              </div>

              {job.variations.length > 0 && (
                <div className="divide-y divide-border/40 rounded-xl border border-border/50 bg-muted/[0.14] overflow-hidden">
                  {job.variations.map((v) => {
                    const isSelected = selectedIndices.includes(v.index);
                    const isFav = v.draft_sfx_id
                      ? (favoritedIds[v.draft_sfx_id] ?? Boolean(v.is_favorite))
                      : false;

                    return (
                      <div
                        key={`${job.job_id}-${v.index}`}
                        onClick={() => toggleSelected(v.index)}
                        className={cn(
                          "group flex items-center gap-3 px-4 py-3 cursor-pointer transition-colors",
                          isSelected ? "bg-muted/[0.42]" : "hover:bg-muted/[0.22]",
                        )}
                      >
                        <SfxWaveform
                          cacheKey={`sfx-job:${job.job_id}:${v.index}`}
                          fetchAudio={() =>
                            fetchStandaloneSfxVariationArrayBuffer(job.job_id, v.index)
                          }
                          label={v.label}
                          subtitle={job.model_name || job.model_id}
                          durationSeconds={v.duration_seconds}
                          isLooping={Boolean(v.is_looping ?? job.looping)}
                          isActive={activePlayIdx === v.index}
                          onActivate={() => setActivePlayIdx(v.index)}
                          downloadFilename={`${soundName || "sfx"}_take_${v.index + 1}`}
                        />

                        {/* 1-Click Favorite Star */}
                        {v.draft_sfx_id && (
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              void handleToggleTakeFavorite(v.draft_sfx_id);
                            }}
                            title={isFav ? "Remove from Favorites" : "Add to Favorites"}
                            className={cn(
                              "h-7 w-7 rounded-md flex items-center justify-center transition-colors cursor-pointer shrink-0",
                              isFav
                                ? "text-amber-400 hover:bg-muted/60"
                                : "text-muted-foreground/50 hover:text-amber-400 hover:bg-muted/60",
                            )}
                          >
                            {isFav ? (
                              <RiStarFill className="h-3.5 w-3.5" />
                            ) : (
                              <RiStarLine className="h-3.5 w-3.5" />
                            )}
                          </button>
                        )}

                        {/* Selection Check */}
                        <span
                          className={cn(
                            "h-5 w-5 rounded-full border shrink-0 flex items-center justify-center transition-colors",
                            isSelected
                              ? "bg-foreground text-background border-foreground"
                              : "border-border/80 bg-transparent group-hover:border-foreground/40",
                          )}
                        >
                          {isSelected && <RiCheckLine className="h-3 w-3" />}
                        </span>
                      </div>
                    );
                  })}
                </div>
              )}

              {/* Inline Promote / Save Bar */}
              {job.variations.length > 0 && (
                <div className="flex flex-col sm:flex-row sm:items-center gap-3 pt-1">
                  <input
                    type="text"
                    value={soundName}
                    onChange={(e) => setSoundName(e.target.value)}
                    placeholder="Name your sound..."
                    className="flex-1 h-9 rounded-lg border border-border/60 bg-muted/[0.2] px-3 text-xs text-foreground placeholder:text-muted-foreground/60 focus:outline-none focus:border-foreground/35"
                  />

                  <div className="inline-flex h-9 rounded-lg border border-border/60 bg-muted/[0.2] p-0.5 text-[11px] shrink-0">
                    {(["foley", "atmosphere"] as const).map((cat) => (
                      <button
                        key={cat}
                        type="button"
                        onClick={() => setCategory(cat)}
                        className={cn(
                          "px-2.5 rounded-md capitalize transition-colors cursor-pointer",
                          category === cat
                            ? "bg-muted text-foreground font-medium"
                            : "text-muted-foreground hover:text-foreground",
                        )}
                      >
                        {cat}
                      </button>
                    ))}
                  </div>

                  <div className="inline-flex h-9 rounded-lg border border-border/60 bg-muted/[0.2] p-0.5 text-[11px] shrink-0">
                    <button
                      type="button"
                      onClick={() => setDestination("bank")}
                      className={cn(
                        "px-2.5 rounded-md transition-colors cursor-pointer",
                        destination === "bank"
                          ? "bg-muted text-foreground font-medium"
                          : "text-muted-foreground hover:text-foreground",
                      )}
                    >
                      Sound Bank
                    </button>
                    <button
                      type="button"
                      onClick={() => setDestination("draft")}
                      className={cn(
                        "px-2.5 rounded-md transition-colors cursor-pointer",
                        destination === "draft"
                          ? "bg-muted text-foreground font-medium"
                          : "text-muted-foreground hover:text-foreground",
                      )}
                    >
                      Draft
                    </button>
                  </div>

                  <Button
                    type="button"
                    variant="secondary"
                    disabled={saving || selectedIndices.length === 0}
                    onClick={() => void handleSaveSelected()}
                    className="h-9 px-4 text-xs font-medium gap-1.5 shrink-0"
                  >
                    {saving ? (
                      <RiLoader4Line className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <RiCheckLine className="h-3.5 w-3.5" />
                    )}
                    <span>
                      {destination === "bank" ? "Add to Bank" : "Update Draft"}
                      {selectedIndices.length > 1 ? ` (${selectedIndices.length})` : ""}
                    </span>
                  </Button>
                </div>
              )}
            </section>
          )}
        </div>

        {/* Sticky Bottom Composer Bar */}
        <div className="sticky bottom-0 z-10 border-t border-border/50 bg-background/85 backdrop-blur-md">
          <div className="w-full max-w-3xl mx-auto px-6 sm:px-10 h-16 flex items-center justify-between gap-4">
            <div className="text-[11px] text-muted-foreground hidden sm:flex items-center gap-2">
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-400/80" />
              <span className="text-foreground/80 font-medium">{activeModel.name}</span>
              <span className="text-border">·</span>
              <span>3 takes</span>
              <span className="text-border">·</span>
              <span>Auto-drafts enabled</span>
            </div>

            <div className="flex items-center gap-2 ml-auto">
              <Button
                type="button"
                disabled={generating || !prompt.trim()}
                onClick={() => void handleGenerate()}
                className="h-9 px-5 text-xs font-medium gap-2 rounded-lg"
              >
                {generating ? (
                  <RiLoader4Line className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <RiSparklingLine className="h-3.5 w-3.5" />
                )}
                <span>{generating ? "Dispatching..." : "Generate Sound"}</span>
                {!generating && (
                  <kbd className="hidden sm:inline-block ml-1 text-[10px] opacity-60 font-mono">
                    ⌘↵
                  </kbd>
                )}
              </Button>
            </div>
          </div>
        </div>
      </div>

      {/* DOCKED RIGHT INSPECTOR RAIL — Settings | History */}
      {inspectorOpen && (
        <aside className="w-full lg:w-[340px] shrink-0 border-t lg:border-t-0 lg:border-l border-border/60 bg-muted/[0.08] flex flex-col">
          <div className="h-11 px-4 border-b border-border/50 flex items-center justify-between">
            <div className="flex items-center gap-4 h-full">
              <button
                type="button"
                onClick={() => setInspectorTab("settings")}
                className={cn(
                  "relative h-full inline-flex items-center gap-1.5 text-xs font-medium transition-colors cursor-pointer",
                  inspectorTab === "settings"
                    ? "text-foreground"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                <RiEqualizerLine className="h-3.5 w-3.5" />
                <span>Settings</span>
                {inspectorTab === "settings" && (
                  <span className="absolute inset-x-0 bottom-0 h-[2px] bg-foreground rounded-full" />
                )}
              </button>
              <button
                type="button"
                onClick={() => setInspectorTab("history")}
                className={cn(
                  "relative h-full inline-flex items-center gap-1.5 text-xs font-medium transition-colors cursor-pointer",
                  inspectorTab === "history"
                    ? "text-foreground"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                <RiHistoryLine className="h-3.5 w-3.5" />
                <span>History</span>
                {recentJobs.length > 0 && (
                  <span className="text-[10px] font-mono text-muted-foreground">
                    {recentJobs.length}
                  </span>
                )}
                {inspectorTab === "history" && (
                  <span className="absolute inset-x-0 bottom-0 h-[2px] bg-foreground rounded-full" />
                )}
              </button>
            </div>

            <button
              type="button"
              onClick={onToggleInspector}
              className="p-1 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors cursor-pointer lg:hidden"
              aria-label="Close inspector"
            >
              <RiCloseLine className="h-4 w-4" />
            </button>
          </div>

          {inspectorTab === "settings" ? (
            <div className="p-5 space-y-6 flex-1 overflow-y-auto">
              {/* Model Card Selector */}
              <div className="space-y-2">
                <div className="text-[11px] font-medium text-muted-foreground">Model</div>
                <button
                  type="button"
                  onClick={() => setModelPickerOpen((o) => !o)}
                  className="w-full rounded-xl border border-border/60 bg-background/70 hover:border-border px-3.5 py-2.5 text-left flex items-center justify-between gap-2 transition-colors cursor-pointer"
                >
                  <div className="min-w-0">
                    <div className="text-xs font-medium text-foreground truncate">
                      {activeModel.name}
                    </div>
                    <div className="text-[11px] text-muted-foreground truncate mt-0.5">
                      {activeModel.tagline}
                    </div>
                  </div>
                  <RiArrowDownSLine
                    className={cn(
                      "h-4 w-4 text-muted-foreground shrink-0 transition-transform",
                      modelPickerOpen && "rotate-180",
                    )}
                  />
                </button>

                {modelPickerOpen && (
                  <div className="rounded-xl border border-border bg-card shadow-lg p-1.5 space-y-0.5">
                    {models.map((m) => {
                      const active = m.id === activeModel.id;
                      return (
                        <button
                          key={m.id}
                          type="button"
                          onClick={() => {
                            setModelId(m.id);
                            setModelPickerOpen(false);
                            if (durationSeconds > m.max_duration_seconds) {
                              setDurationSeconds(m.max_duration_seconds);
                            }
                          }}
                          className={cn(
                            "w-full rounded-lg px-2.5 py-2 text-left transition-colors cursor-pointer flex items-start justify-between gap-2",
                            active ? "bg-muted text-foreground" : "hover:bg-muted/50 text-foreground/90",
                          )}
                        >
                          <div className="min-w-0">
                            <div className="text-xs font-medium truncate">{m.name}</div>
                            <div className="text-[10px] text-muted-foreground truncate mt-0.5">
                              {Math.round(m.sample_rate / 1000)} kHz · up to {m.max_duration_seconds}s ·{" "}
                              {m.vram_gb}
                            </div>
                          </div>
                          {active && <RiCheckLine className="h-3.5 w-3.5 mt-0.5 shrink-0" />}
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>

              {/* Looping Switch */}
              <div className="flex items-start justify-between gap-3 pt-5 border-t border-border/45">
                <div className="space-y-0.5">
                  <div className="text-xs font-medium text-foreground flex items-center gap-1.5">
                    <RiInfinityLine className="h-3.5 w-3.5 text-muted-foreground" />
                    <span>Looping</span>
                  </div>
                  <p className="text-[11px] text-muted-foreground leading-relaxed">
                    Blends the ending seamlessly into the beginning for gapless repeat playback.
                  </p>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={looping}
                  onClick={() => setLooping((v) => !v)}
                  className={cn(
                    "relative inline-flex h-5 w-9 shrink-0 rounded-full transition-colors cursor-pointer mt-0.5",
                    looping ? "bg-foreground" : "bg-muted border border-border",
                  )}
                >
                  <span
                    className={cn(
                      "inline-block h-4 w-4 rounded-full bg-background shadow-xs transition-transform mt-0.5",
                      looping ? "translate-x-4" : "translate-x-0.5",
                    )}
                  />
                </button>
              </div>

              {/* Duration (Auto + Slider) */}
              <div className="space-y-3 pt-5 border-t border-border/45">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-medium text-foreground">Duration</span>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => setDurationAuto((v) => !v)}
                      className={cn(
                        "px-2 py-0.5 rounded text-[10px] font-medium border transition-colors cursor-pointer",
                        durationAuto
                          ? "bg-muted text-foreground border-border"
                          : "border-border/50 text-muted-foreground hover:text-foreground",
                      )}
                    >
                      Auto
                    </button>
                    <span className="text-[11px] font-mono text-muted-foreground w-10 text-right">
                      {durationAuto ? "Auto" : `${durationSeconds.toFixed(1)}s`}
                    </span>
                  </div>
                </div>
                <input
                  type="range"
                  min={0.5}
                  max={activeModel.max_duration_seconds}
                  step={0.5}
                  value={durationSeconds}
                  onChange={(e) => {
                    setDurationAuto(false);
                    setDurationSeconds(Number(e.target.value));
                  }}
                  className={cn(
                    "w-full accent-foreground cursor-pointer transition-opacity",
                    durationAuto && "opacity-45",
                  )}
                  aria-label="Duration in seconds"
                />
                <div className="flex items-center justify-between text-[10px] text-muted-foreground">
                  <span>0.5s</span>
                  <span>{activeModel.max_duration_seconds}s</span>
                </div>
              </div>

              {/* Prompt Influence Slider (True CFG) */}
              <div className="space-y-3 pt-5 border-t border-border/45">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-medium text-foreground">Prompt Influence</span>
                  <span className="text-[11px] font-mono text-muted-foreground">
                    {Math.round(promptInfluence * 100)}%
                  </span>
                </div>
                <input
                  type="range"
                  min={0}
                  max={1}
                  step={0.05}
                  value={promptInfluence}
                  onChange={(e) => setPromptInfluence(Number(e.target.value))}
                  className="w-full accent-foreground cursor-pointer"
                  aria-label="Prompt Influence"
                />
                <div className="flex items-center justify-between text-[10px] text-muted-foreground">
                  <span>Creative</span>
                  <span>Strict</span>
                </div>
                <div className="rounded-lg bg-background/60 border border-border/50 px-3 py-1.5 text-[10px] font-mono text-muted-foreground flex items-center justify-between">
                  {liveGuidanceChips.map((chip) => (
                    <span key={chip}>{chip}</span>
                  ))}
                </div>
              </div>

              {/* Colab Account + Offline Preview */}
              <div className="space-y-3 pt-5 border-t border-border/45">
                <div className="space-y-1.5">
                  <label className="text-[11px] font-medium text-muted-foreground">
                    Google Colab GPU
                  </label>
                  <select
                    value={colabAccountId}
                    disabled={allowDevOffline}
                    onChange={(e) => setColabAccountId(e.target.value)}
                    className="w-full h-8 rounded-lg border border-border/60 bg-background/70 px-2.5 text-xs text-foreground disabled:opacity-40 focus:outline-none"
                  >
                    <option value="">Auto ({colabAccounts.length} active)</option>
                    {colabAccounts.map((a) => (
                      <option key={a.id} value={a.id}>
                        {a.label} ({a.default_gpu})
                      </option>
                    ))}
                  </select>
                </div>

                <label className="inline-flex items-center gap-1.5 text-[11px] text-muted-foreground hover:text-foreground cursor-pointer select-none">
                  <input
                    type="checkbox"
                    checked={allowDevOffline}
                    onChange={(e) => setAllowDevOffline(e.target.checked)}
                    className="accent-foreground"
                  />
                  <RiFlaskLine className="h-3.5 w-3.5" />
                  <span>Offline Preview (instant test audio)</span>
                </label>
              </div>
            </div>
          ) : (
            <div className="p-3 space-y-1.5 flex-1 overflow-y-auto">
              {recentJobs.length === 0 ? (
                <div className="py-12 text-center text-xs text-muted-foreground">
                  No sound generations yet.
                </div>
              ) : (
                recentJobs.map((item) => {
                  const isCurrent = job?.job_id === item.job_id;
                  return (
                    <button
                      key={item.job_id}
                      type="button"
                      onClick={() => {
                        setActivePlayIdx(null);
                        setJob(item);
                        setSelectedIndices([0]);
                        setSoundName(suggestSfxName(item.original_prompt || item.prompt));
                        try {
                          window.localStorage.setItem(ACTIVE_SFX_JOB_KEY, item.job_id);
                        } catch {
                          // ignore
                        }
                      }}
                      className={cn(
                        "w-full rounded-xl p-3 text-left transition-colors cursor-pointer border",
                        isCurrent
                          ? "bg-muted/60 border-border"
                          : "bg-transparent border-transparent hover:bg-muted/35",
                      )}
                    >
                      <div className="flex items-center justify-between gap-2 text-[10px] text-muted-foreground">
                        <span className="inline-flex items-center gap-1.5 font-medium text-foreground/80 truncate">
                          <span
                            className={cn(
                              "h-1.5 w-1.5 rounded-full shrink-0",
                              item.status === "complete"
                                ? "bg-emerald-400"
                                : item.status === "failed"
                                  ? "bg-rose-400"
                                  : "bg-amber-400 animate-pulse",
                            )}
                          />
                          {item.model_name || item.model_id}
                          {item.looping && <RiInfinityLine className="h-3 w-3 opacity-70" />}
                        </span>
                        <span className="shrink-0 font-mono">
                          {formatRelativeTime(item.created_at)}
                        </span>
                      </div>
                      <p className="text-xs text-foreground/90 line-clamp-2 mt-1 leading-relaxed">
                        {item.original_prompt || item.prompt}
                      </p>
                    </button>
                  );
                })
              )}
            </div>
          )}
        </aside>
      )}
    </div>
  );
}
