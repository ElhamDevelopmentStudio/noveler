import { useEffect, useMemo, useRef, useState } from "react";
import useSWR from "swr";
import {
  RiCheckLine,
  RiFlaskLine,
  RiLoader4Line,
  RiMagicLine,
  RiPauseFill,
  RiPlayFill,
  RiSettings3Line,
  RiSparklingLine,
} from "@remixicon/react";
import { toast } from "sonner";
import type { Voice } from "@novelova/shared-types";
import { Button } from "@/components/ui/button";
import { getColabAccounts } from "@/services/colab";
import {
  fetchStandaloneVariationArrayBuffer,
  generateVoiceDesignPreviewText,
  getStandaloneVoiceDesignJob,
  listVoiceDesignModels,
  saveStandaloneVoiceDesignVariations,
  startStandaloneVoiceDesign,
  type StandaloneVoiceDesignJob,
  type VoiceDesignModelOption,
} from "@/services/voice-creation";
import { cn } from "@/lib/utils";

interface VoiceDesignPanelProps {
  initialDraft?: Voice | null;
  onVoicesSaved: (voices: Voice[], destination: "bank" | "draft") => void;
}

const PROMPT_PRESETS = [
  {
    label: "Warm Narrator",
    prompt: "A warm, resonant adult male narrator with a calm pace, velvety low register, and gentle storytelling cadence.",
  },
  {
    label: "Crisp Commander",
    prompt: "A sharp, authoritative female commander in her late 30s with crisp diction, steady composure, and quiet intensity.",
  },
  {
    label: "Sarcastic Southern",
    prompt: "An older woman with a warm Southern accent, playful cadence, subtle rasp, and dry sarcastic wit.",
  },
];

const FALLBACK_MODELS: VoiceDesignModelOption[] = [
  {
    id: "qwen3-voicedesign",
    name: "Qwen3-TTS VoiceDesign",
    hf_repo: "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign",
    tagline: "Balanced multilingual prompt adherence",
    sample_rate: 24000,
    vram_gb: "~6 GB",
    languages: "10 languages",
    license: "Apache 2.0",
    guidance_kind: "sampling",
    guidance_label: "Sampling Focus",
    inline_tags: [],
    is_default: true,
  },
  {
    id: "voxcpm2",
    name: "VoxCPM2",
    hf_repo: "openbmb/VoxCPM2",
    tagline: "48 kHz studio · True CFG",
    sample_rate: 48000,
    vram_gb: "~8 GB",
    languages: "30 languages",
    license: "Apache 2.0",
    guidance_kind: "cfg",
    guidance_label: "Classifier-Free Guidance",
    inline_tags: [],
    is_default: false,
  },
  {
    id: "omnivoice",
    name: "OmniVoice",
    hf_repo: "k2-fsa/OmniVoice",
    tagline: "600+ langs · Ultra-fast ~2 GB",
    sample_rate: 24000,
    vram_gb: "~2 GB",
    languages: "600+ languages",
    license: "Apache 2.0",
    guidance_kind: "diffusion_cfg",
    guidance_label: "Diffusion CFG",
    inline_tags: ["[laughter]", "[sigh]", "[chuckle]", "[cough]"],
    is_default: false,
  },
];

function computeLiveGuidanceReadout(modelId: string, guidance: number): string[] {
  const g = Math.max(0, Math.min(1, guidance));
  if (modelId === "voxcpm2") {
    const cfg = g <= 0.5 ? 1.2 + (2.0 - 1.2) * (g / 0.5) : 2.0 + (3.0 - 2.0) * ((g - 0.5) / 0.5);
    const steps =
      g <= 0.5 ? Math.round(10 + 2 * (g / 0.5)) : Math.round(12 + 3 * ((g - 0.5) / 0.5));
    return [`cfg ${cfg.toFixed(2)}`, `${steps} steps`, "48 kHz"];
  }
  if (modelId === "omnivoice") {
    const cfg = g <= 0.5 ? 1.5 + (2.5 - 1.5) * (g / 0.5) : 2.5 + (4.0 - 2.5) * ((g - 0.5) / 0.5);
    const steps =
      g <= 0.5 ? Math.round(24 + 8 * (g / 0.5)) : Math.round(32 + 8 * ((g - 0.5) / 0.5));
    return [`cfg ${cfg.toFixed(2)}`, `${steps} steps`, "24 kHz"];
  }
  if (g <= 0.5) {
    const t = g / 0.5;
    return [
      `temp ${(1.0 + (0.8 - 1.0) * t).toFixed(2)}`,
      `top_p ${(0.95 + (0.9 - 0.95) * t).toFixed(2)}`,
      `top_k ${Math.round(50 + (40 - 50) * t)}`,
    ];
  }
  const t = (g - 0.5) / 0.5;
  return [
    `temp ${(0.8 + (0.55 - 0.8) * t).toFixed(2)}`,
    `top_p ${(0.9 + (0.8 - 0.9) * t).toFixed(2)}`,
    `top_k ${Math.round(40 + (25 - 40) * t)}`,
  ];
}

export function VoiceDesignPanel({ initialDraft, onVoicesSaved }: VoiceDesignPanelProps) {
  const { data: colabAccounts = [] } = useSWR("voice-creation-colab-accounts", getColabAccounts);
  const { data: fetchedModels } = useSWR("voice-design-models", listVoiceDesignModels);
  const models = fetchedModels && fetchedModels.length > 0 ? fetchedModels : FALLBACK_MODELS;

  const [modelId, setModelId] = useState("qwen3-voicedesign");
  const [prompt, setPrompt] = useState("");
  const [previewText, setPreviewText] = useState("");
  const [settingsOpen, setSettingsOpen] = useState(false);

  // Advanced Settings (Right Panel)
  const [generatePreviewText, setGeneratePreviewText] = useState(true);
  const [guidanceScale, setGuidanceScale] = useState(0.5);
  const [colabAccountId, setColabAccountId] = useState("");
  const [allowDevOffline, setAllowDevOffline] = useState(false);

  // Generation & 3-Variation Audition State
  const [writingPreview, setWritingPreview] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [job, setJob] = useState<StandaloneVoiceDesignJob | null>(null);
  const [selectedIndices, setSelectedIndices] = useState<number[]>([0]);

  // Playback refs
  const audioCtxRef = useRef<AudioContext | null>(null);
  const sourceRef = useRef<AudioBufferSourceNode | null>(null);
  const bufferCacheRef = useRef<Map<string, AudioBuffer>>(new Map());
  const [playingIdx, setPlayingIdx] = useState<number | null>(null);
  const [loadingPlayIdx, setLoadingPlayIdx] = useState<number | null>(null);

  // Save state
  const [voiceName, setVoiceName] = useState("");
  const [gender, setGender] = useState<"male" | "female" | "neutral">("neutral");
  const [destination, setDestination] = useState<"bank" | "draft">("bank");
  const [saving, setSaving] = useState(false);

  // Load settings when a Voice Studio Draft is selected
  useEffect(() => {
    if (!initialDraft) return;
    const cfg = (initialDraft.design_settings_json || {}) as Record<string, unknown>;
    if (typeof cfg.prompt === "string") setPrompt(cfg.prompt);
    else if (initialDraft.description) setPrompt(initialDraft.description);
    if (typeof cfg.preview_text === "string") setPreviewText(cfg.preview_text);
    else if (initialDraft.reference_text) setPreviewText(initialDraft.reference_text);
    if (typeof cfg.generate_preview_text === "boolean") {
      setGeneratePreviewText(cfg.generate_preview_text);
    }
    const sp = cfg.sampling_params as Record<string, unknown> | undefined;
    if (sp && typeof sp.guidance_scale === "number") {
      setGuidanceScale(sp.guidance_scale);
    }
    if (typeof cfg.model_id === "string" && models.some((m) => m.id === cfg.model_id)) {
      setModelId(cfg.model_id);
    }
    setVoiceName(initialDraft.name);
    setGender(initialDraft.gender);
  }, [initialDraft, models]);

  const stopAudio = () => {
    if (sourceRef.current) {
      try {
        sourceRef.current.stop();
        sourceRef.current.disconnect();
      } catch {
        // ignore
      }
      sourceRef.current = null;
    }
    setPlayingIdx(null);
  };

  useEffect(() => {
    return () => {
      stopAudio();
      if (audioCtxRef.current && audioCtxRef.current.state !== "closed") {
        void audioCtxRef.current.close();
      }
    };
  }, []);

  // Poll Colab VoiceDesign job every 4s until complete/failed
  useEffect(() => {
    if (!job || (job.status !== "running" && job.status !== "queued")) return;
    const timer = window.setInterval(async () => {
      try {
        const fresh = await getStandaloneVoiceDesignJob(job.job_id);
        setJob(fresh);
        if (fresh.status === "complete") {
          setSelectedIndices([0]);
          toast.success("3 voice variations ready to audition!");
        } else if (fresh.status === "failed") {
          toast.error(fresh.error || "Voice Design job failed on Colab.");
        }
      } catch {
        // ignore transient poll error
      }
    }, 4000);
    return () => window.clearInterval(timer);
  }, [job]);

  const activeModel = useMemo(
    () => models.find((m) => m.id === modelId) || models[0],
    [models, modelId],
  );
  const liveGuidanceChips = useMemo(
    () => computeLiveGuidanceReadout(activeModel.id, guidanceScale),
    [activeModel.id, guidanceScale],
  );

  const handleWritePreviewText = async () => {
    if (!prompt.trim() || writingPreview) return;
    setWritingPreview(true);
    try {
      const text = await generateVoiceDesignPreviewText(prompt.trim());
      setPreviewText(text);
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to generate preview text.");
    } finally {
      setWritingPreview(false);
    }
  };

  const handleGenerate = async () => {
    if (prompt.trim().length < 5) {
      toast.error("Describe the voice you want to design first.");
      return;
    }
    stopAudio();
    bufferCacheRef.current.clear();
    setGenerating(true);
    try {
      const started = await startStandaloneVoiceDesign({
        prompt: prompt.trim(),
        preview_text: previewText.trim() || null,
        generate_preview_text: generatePreviewText,
        guidance_scale: guidanceScale,
        model_id: activeModel.id,
        colab_account_id: colabAccountId || null,
        allow_dev_offline: allowDevOffline,
      });
      setJob(started);
      setPreviewText(started.preview_text);
      setSelectedIndices([0]);
      if (!voiceName) {
        setVoiceName(prompt.trim().split(/[,.]/)[0].slice(0, 40));
      }
      toast.success(
        started.status === "complete"
          ? "3 offline preview variations ready!"
          : `${activeModel.name} dispatched to Colab (generating 3 variations)...`,
      );
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to start Voice Design.");
    } finally {
      setGenerating(false);
    }
  };

  const handlePlayVariation = async (idx: number) => {
    if (!job) return;
    if (playingIdx === idx) {
      stopAudio();
      return;
    }
    stopAudio();
    const cacheKey = `${job.job_id}:${idx}`;
    try {
      if (!audioCtxRef.current || audioCtxRef.current.state === "closed") {
        audioCtxRef.current = new AudioContext();
      }
      const ctx = audioCtxRef.current;
      if (ctx.state === "suspended") await ctx.resume();

      let buf = bufferCacheRef.current.get(cacheKey);
      if (!buf) {
        setLoadingPlayIdx(idx);
        const bytes = await fetchStandaloneVariationArrayBuffer(job.job_id, idx);
        buf = await ctx.decodeAudioData(bytes.slice(0));
        bufferCacheRef.current.set(cacheKey, buf);
        setLoadingPlayIdx(null);
      }

      const src = ctx.createBufferSource();
      src.buffer = buf;
      src.connect(ctx.destination);
      src.onended = () => {
        if (sourceRef.current === src) {
          sourceRef.current = null;
          setPlayingIdx(null);
        }
      };
      sourceRef.current = src;
      setPlayingIdx(idx);
      src.start(0);
    } catch (err: unknown) {
      setLoadingPlayIdx(null);
      toast.error(err instanceof Error ? err.message : "Failed to play variation.");
    }
  };

  const toggleVariationSelected = (idx: number) => {
    setSelectedIndices((prev) =>
      prev.includes(idx) ? prev.filter((x) => x !== idx) : [...prev, idx].sort((a, b) => a - b),
    );
  };

  const handleSaveSelected = async () => {
    if (!job || selectedIndices.length === 0) {
      toast.error("Select at least one variation (1, 2, or all 3) to save.");
      return;
    }
    const cleanName = voiceName.trim() || "Designed Voice";
    setSaving(true);
    try {
      const res = await saveStandaloneVoiceDesignVariations(job.job_id, {
        variation_indices: selectedIndices,
        name: cleanName,
        gender,
        destination,
        is_global: true,
      });
      toast.success(
        `Saved ${res.count} voice${res.count > 1 ? "s" : ""} to ${
          destination === "bank" ? "Voice Bank" : "Voice Studio Drafts"
        }`,
      );
      onVoicesSaved(res.voices, destination);
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to save voices.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      className={cn(
        "mx-auto grid gap-6 transition-all",
        settingsOpen ? "max-w-5xl grid-cols-1 lg:grid-cols-12" : "max-w-3xl grid-cols-1",
      )}
    >
      {/* Main Voice Design Canvas */}
      <div className={cn("space-y-5", settingsOpen ? "lg:col-span-8" : "")}>
        <div className="rounded-2xl border border-border/80 bg-card p-6 space-y-5">
          {/* Prompt + Model Selector */}
          <div className="space-y-2">
            <div className="flex items-center justify-between gap-2 flex-wrap">
              <label className="text-xs font-medium text-foreground">Prompt</label>
              <div className="flex items-center gap-2">
                <select
                  aria-label="Voice Design Model"
                  value={activeModel.id}
                  onChange={(e) => setModelId(e.target.value)}
                  className="h-7 rounded-lg border border-border bg-background px-2 text-[11px] font-medium text-foreground focus:outline-none focus:ring-1 focus:ring-ring cursor-pointer"
                >
                  {models.map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.name} ({Math.round(m.sample_rate / 1000)} kHz · {m.vram_gb})
                    </option>
                  ))}
                </select>
              </div>
            </div>
            <p className="text-[11px] text-muted-foreground">
              {activeModel.tagline} · {activeModel.languages}
            </p>
            <textarea
              rows={3}
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              placeholder="Describe age, gender, accent, pacing, and tone (e.g. 'An older woman with a thick Southern accent, warm and dryly sarcastic')..."
              className="w-full rounded-xl border border-border bg-background px-3.5 py-2.5 text-sm text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-ring"
            />
            <div className="flex items-center gap-1.5 flex-wrap">
              {PROMPT_PRESETS.map((p) => (
                <button
                  key={p.label}
                  type="button"
                  onClick={() => setPrompt(p.prompt)}
                  className="px-2.5 py-1 rounded-full border border-border/70 bg-muted/40 hover:bg-muted text-[11px] text-muted-foreground hover:text-foreground transition-colors cursor-pointer"
                >
                  {p.label}
                </button>
              ))}
            </div>
          </div>

          {/* Preview Text */}
          <div className="space-y-2">
            <div className="flex items-center justify-between gap-2">
              <label className="text-xs font-medium text-foreground">Preview Text</label>
              <button
                type="button"
                disabled={!prompt.trim() || writingPreview}
                onClick={() => void handleWritePreviewText()}
                className="inline-flex items-center gap-1 text-[11px] text-muted-foreground hover:text-foreground disabled:opacity-40 cursor-pointer"
              >
                {writingPreview ? (
                  <RiLoader4Line className="h-3 w-3 animate-spin" />
                ) : (
                  <RiMagicLine className="h-3 w-3" />
                )}
                <span>Auto-write script</span>
              </button>
            </div>
            <textarea
              rows={3}
              value={previewText}
              onChange={(e) => setPreviewText(e.target.value)}
              placeholder={
                generatePreviewText
                  ? "Will be generated automatically alongside your voice (or type your own preview script here)..."
                  : "Enter the exact text you want the designed voice to speak..."
              }
              className="w-full rounded-xl border border-border bg-background px-3.5 py-2.5 text-sm text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-ring"
            />
            {activeModel.inline_tags.length > 0 && (
              <div className="flex items-center gap-1.5 flex-wrap">
                <span className="text-[10px] text-muted-foreground">Inline tags:</span>
                {activeModel.inline_tags.map((tag) => (
                  <button
                    key={tag}
                    type="button"
                    onClick={() =>
                      setPreviewText((prev) => (prev ? `${prev.trimEnd()} ${tag} ` : `${tag} `))
                    }
                    className="px-2 py-0.5 rounded-md border border-border/70 bg-muted/40 hover:bg-muted text-[10px] font-mono text-muted-foreground hover:text-foreground transition-colors cursor-pointer"
                  >
                    {tag}
                  </button>
                ))}
              </div>
            )}
          </div>

          {/* Primary Action Row: Generate Voice + Settings Toggle (ElevenLabs pattern) */}
          <div className="flex items-center gap-2.5 pt-1">
            <Button
              type="button"
              disabled={generating || !prompt.trim()}
              onClick={() => void handleGenerate()}
              className="flex-1 h-10 text-xs font-medium gap-1.5"
            >
              {generating ? (
                <RiLoader4Line className="h-4 w-4 animate-spin" />
              ) : (
                <RiSparklingLine className="h-4 w-4" />
              )}
              <span>{generating ? "Dispatching..." : "Generate Voice (3 Variations)"}</span>
            </Button>

            <Button
              type="button"
              variant={settingsOpen ? "secondary" : "outline"}
              onClick={() => setSettingsOpen((o) => !o)}
              className="h-10 px-3.5 text-xs gap-1.5 shrink-0"
            >
              <RiSettings3Line className="h-4 w-4" />
              <span>Settings</span>
            </Button>
          </div>
        </div>

        {/* 3 Generated Voice Variations (Multi-Select: 1, 2, or all 3) */}
        {job && (
          <div className="rounded-2xl border border-border/80 bg-card p-6 space-y-5">
            <div className="flex items-center justify-between gap-2">
              <div>
                <div className="text-sm font-medium text-foreground">Generated Variations</div>
                <p className="text-xs text-muted-foreground">
                  {job.status === "complete"
                    ? "Audition each take and select 1, 2, or all 3 to save."
                    : job.status === "failed"
                      ? job.error || "Generation failed."
                      : "Synthesizing 3 seed variations on Google Colab (~2 min cold boot)..."}
                </p>
              </div>
              {job.status === "running" && (
                <RiLoader4Line className="h-4 w-4 animate-spin text-muted-foreground" />
              )}
            </div>

            {job.variations.length > 0 && (
              <>
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                  {job.variations.map((v) => {
                    const isSelected = selectedIndices.includes(v.index);
                    const isPlayingThis = playingIdx === v.index;
                    const isLoadingThis = loadingPlayIdx === v.index;

                    return (
                      <div
                        key={v.index}
                        onClick={() => toggleVariationSelected(v.index)}
                        className={cn(
                          "rounded-xl border p-3.5 space-y-3 cursor-pointer transition-all",
                          isSelected
                            ? "border-foreground bg-muted/40"
                            : "border-border/70 bg-background/60 hover:border-border",
                        )}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              void handlePlayVariation(v.index);
                            }}
                            className="inline-flex items-center gap-1.5 text-xs font-medium text-foreground cursor-pointer"
                          >
                            <span className="h-7 w-7 rounded-full bg-foreground text-background flex items-center justify-center">
                              {isLoadingThis ? (
                                <RiLoader4Line className="h-3.5 w-3.5 animate-spin" />
                              ) : isPlayingThis ? (
                                <RiPauseFill className="h-3.5 w-3.5" />
                              ) : (
                                <RiPlayFill className="h-3.5 w-3.5 ml-0.5" />
                              )}
                            </span>
                            <span>{v.label}</span>
                          </button>

                          <span
                            className={cn(
                              "h-5 w-5 rounded-full border flex items-center justify-center transition-colors",
                              isSelected
                                ? "bg-foreground text-background border-foreground"
                                : "border-border bg-background",
                            )}
                          >
                            {isSelected && <RiCheckLine className="h-3 w-3" />}
                          </span>
                        </div>

                        <div className="text-[10px] font-mono text-muted-foreground flex items-center justify-between">
                          <span>{v.duration_seconds ? `${v.duration_seconds}s` : "WAV"}</span>
                          <span>seed {v.seed}</span>
                        </div>
                      </div>
                    );
                  })}
                </div>

                {/* Save Selected Variations Bar */}
                <div className="pt-4 border-t border-border/60 space-y-4">
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <div className="space-y-1">
                      <label className="text-xs font-medium text-foreground">Voice Name</label>
                      <input
                        type="text"
                        value={voiceName}
                        onChange={(e) => setVoiceName(e.target.value)}
                        placeholder="e.g. Southern Narrator"
                        className="w-full h-9 rounded-lg border border-border bg-background px-3 text-xs text-foreground"
                      />
                    </div>
                    <div className="space-y-1">
                      <label className="text-xs font-medium text-foreground">Gender</label>
                      <div className="grid grid-cols-3 gap-1.5">
                        {(["male", "female", "neutral"] as const).map((g) => (
                          <button
                            key={g}
                            type="button"
                            onClick={() => setGender(g)}
                            className={cn(
                              "h-9 rounded-lg border text-xs capitalize cursor-pointer transition-colors",
                              gender === g
                                ? "bg-foreground text-background border-foreground font-medium"
                                : "border-border bg-background text-muted-foreground hover:text-foreground",
                            )}
                          >
                            {g}
                          </button>
                        ))}
                      </div>
                    </div>
                  </div>

                  <div className="flex items-center justify-between gap-3 flex-wrap">
                    <div className="inline-flex rounded-lg border border-border bg-muted/40 p-0.5 text-xs">
                      <button
                        type="button"
                        onClick={() => setDestination("bank")}
                        className={cn(
                          "px-3 py-1 rounded-md transition-colors cursor-pointer",
                          destination === "bank"
                            ? "bg-foreground text-background font-medium"
                            : "text-muted-foreground hover:text-foreground",
                        )}
                      >
                        Upload to Voice Bank
                      </button>
                      <button
                        type="button"
                        onClick={() => setDestination("draft")}
                        className={cn(
                          "px-3 py-1 rounded-md transition-colors cursor-pointer",
                          destination === "draft"
                            ? "bg-foreground text-background font-medium"
                            : "text-muted-foreground hover:text-foreground",
                        )}
                      >
                        Save to Voice Studio
                      </button>
                    </div>

                    <Button
                      type="button"
                      disabled={saving || selectedIndices.length === 0}
                      onClick={() => void handleSaveSelected()}
                      className="h-8 px-4 text-xs gap-1.5"
                    >
                      {saving ? (
                        <RiLoader4Line className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <RiCheckLine className="h-3.5 w-3.5" />
                      )}
                      <span>
                        Save {selectedIndices.length}{" "}
                        {selectedIndices.length === 1 ? "Voice" : "Voices"}
                      </span>
                    </Button>
                  </div>
                </div>
              </>
            )}
          </div>
        )}
      </div>

      {/* Collapsible Right-Hand Advanced Settings Panel */}
      {settingsOpen && (
        <aside className="lg:col-span-4">
          <div className="rounded-2xl border border-border/80 bg-card p-5 space-y-6 sticky top-20">
            <div className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
              Voice Design Settings
            </div>

            {/* 1. Generate Preview Text Switch */}
            <div className="flex items-start justify-between gap-3">
              <div className="space-y-0.5">
                <div className="text-xs font-medium text-foreground">Generate Preview Text</div>
                <p className="text-[11px] text-muted-foreground leading-relaxed">
                  Automatically write an in-character script alongside the voice to preview it.
                </p>
              </div>
              <button
                type="button"
                role="switch"
                aria-checked={generatePreviewText}
                onClick={() => setGeneratePreviewText((v) => !v)}
                className={cn(
                  "relative inline-flex h-5 w-9 shrink-0 rounded-full transition-colors cursor-pointer mt-0.5",
                  generatePreviewText ? "bg-foreground" : "bg-muted border border-border",
                )}
              >
                <span
                  className={cn(
                    "inline-block h-4 w-4 rounded-full bg-background shadow-xs transition-transform mt-0.5",
                    generatePreviewText ? "translate-x-4" : "translate-x-0.5",
                  )}
                />
              </button>
            </div>

            {/* 2. Guidance Scale Slider (Real Qwen3 Sampling Mapping) */}
            <div className="space-y-2.5 pt-4 border-t border-border/60">
              <div className="flex items-center justify-between">
                <span className="text-xs font-medium text-foreground">Guidance Scale</span>
                <span className="text-[11px] font-mono text-muted-foreground">
                  {Math.round(guidanceScale * 100)}%
                </span>
              </div>
              <input
                type="range"
                min={0}
                max={1}
                step={0.05}
                value={guidanceScale}
                onChange={(e) => setGuidanceScale(Number(e.target.value))}
                className="w-full accent-foreground cursor-pointer"
                aria-label="Guidance Scale"
              />
              <div className="flex items-center justify-between text-[10px] text-muted-foreground">
                <span>Low (Creative)</span>
                <span>High (Strict)</span>
              </div>
              <p className="text-[11px] text-muted-foreground leading-relaxed">
                Lower values give {activeModel.name} more creative freedom; higher values tighten
                prompt adherence ({activeModel.guidance_label}).
              </p>
              <div className="rounded-lg bg-muted/40 border border-border/60 px-2.5 py-1.5 text-[10px] font-mono text-muted-foreground flex items-center justify-between">
                {liveGuidanceChips.map((chip) => (
                  <span key={chip}>{chip}</span>
                ))}
              </div>
            </div>

            {/* Colab Account & Offline Dev Preview */}
            <div className="space-y-3 pt-4 border-t border-border/60">
              <div className="space-y-1">
                <label className="text-[11px] font-medium text-muted-foreground">
                  Google Colab Account
                </label>
                <select
                  value={colabAccountId}
                  disabled={allowDevOffline}
                  onChange={(e) => setColabAccountId(e.target.value)}
                  className="w-full h-8 rounded-lg border border-border bg-background px-2 text-xs text-foreground disabled:opacity-45"
                >
                  <option value="">Auto ({colabAccounts.length} active)</option>
                  {colabAccounts.map((a) => (
                    <option key={a.id} value={a.id}>
                      {a.label} ({a.default_gpu})
                    </option>
                  ))}
                </select>
              </div>

              <label className="inline-flex items-center gap-1.5 text-[11px] text-muted-foreground cursor-pointer select-none">
                <input
                  type="checkbox"
                  checked={allowDevOffline}
                  onChange={(e) => setAllowDevOffline(e.target.checked)}
                  className="accent-foreground"
                />
                <RiFlaskLine className="h-3.5 w-3.5" />
                <span>Offline Preview (instant test tones)</span>
              </label>
            </div>
          </div>
        </aside>
      )}
    </div>
  );
}
