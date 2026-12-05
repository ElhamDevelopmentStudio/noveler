import { useEffect, useMemo, useRef, useState } from "react";
import useSWR from "swr";
import {
  RiArrowDownSLine,
  RiCheckLine,
  RiCloseLine,
  RiFlaskLine,
  RiHistoryLine,
  RiLoader4Line,
  RiMagicLine,
  RiPauseFill,
  RiPlayFill,
  RiEqualizerLine,
  RiSparklingLine,
} from "@remixicon/react";
import { toast } from "sonner";
import type { Voice } from "@novelova/shared-types";
import { Button } from "@/components/ui/button";
import { getColabAccounts } from "@/services/colab";
import {
  cancelStandaloneVoiceDesignJob,
  fetchStandaloneVariationArrayBuffer,
  generateVoiceDesignPreviewText,
  getStandaloneVoiceDesignJob,
  listStandaloneVoiceDesignJobs,
  listVoiceDesignModels,
  saveStandaloneVoiceDesignVariations,
  startStandaloneVoiceDesign,
  type StandaloneVoiceDesignJob,
  type VoiceDesignModelOption,
} from "@/services/voice-creation";
import { cn } from "@/lib/utils";

interface VoiceDesignPanelProps {
  initialDraft?: Voice | null;
  inspectorOpen: boolean;
  onToggleInspector: () => void;
  onVoicesSaved: (voices: Voice[], destination: "bank" | "draft") => void;
  onDraftsChanged?: () => void;
}

const ACTIVE_JOB_STORAGE_KEY = "novelova:voice-design:active-job-id";
const FORM_CACHE_STORAGE_KEY = "novelova:voice-design:form-cache";

interface CachedFormState {
  modelId?: string;
  prompt?: string;
  previewText?: string;
  generatePreviewText?: boolean;
  guidanceScale?: number;
}

function readCachedForm(): CachedFormState {
  try {
    const raw = window.localStorage.getItem(FORM_CACHE_STORAGE_KEY);
    if (raw) return JSON.parse(raw) as CachedFormState;
  } catch {
    // ignore
  }
  return {};
}

const PROMPT_PRESETS = [
  {
    label: "Warm Narrator",
    prompt:
      "A warm, resonant adult male narrator with a calm pace, velvety low register, and gentle storytelling cadence.",
  },
  {
    label: "Crisp Commander",
    prompt:
      "A sharp, authoritative female commander in her late 30s with crisp diction, steady composure, and quiet intensity.",
  },
  {
    label: "Sarcastic Southern",
    prompt:
      "An older woman with a warm Southern accent, playful cadence, subtle rasp, and dry sarcastic wit.",
  },
  {
    label: "Midnight Whisper",
    prompt:
      "A hushed, intimate young female voice speaking softly in a close-mic whisper with eerie calm.",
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
  {
    id: "maya1",
    name: "Maya1",
    hf_repo: "maya-research/maya1",
    tagline: "3B character acting · 20+ inline tags",
    sample_rate: 24000,
    vram_gb: "~8 GB",
    languages: "English",
    license: "Apache 2.0",
    guidance_kind: "sampling",
    guidance_label: "Llama Sampling Focus",
    inline_tags: ["<laugh>", "<whisper>", "<sigh>", "<gasp>", "<cry>", "<chuckle>"],
    is_default: false,
  },
  {
    id: "parler-tts-large",
    name: "Parler-TTS Large v1",
    hf_repo: "parler-tts/parler-tts-large-v1",
    tagline: "44.1 kHz · Studio acoustic control",
    sample_rate: 44100,
    vram_gb: "~9 GB",
    languages: "English",
    license: "Apache 2.0",
    guidance_kind: "sampling",
    guidance_label: "Decoder Sampling Focus",
    inline_tags: [],
    is_default: false,
  },
  {
    id: "moss-voicegenerator",
    name: "MOSS-VoiceGenerator",
    hf_repo: "OpenMOSS-Team/MOSS-VoiceGenerator",
    tagline: "Free-form timbre · T4 staged offload",
    sample_rate: 24000,
    vram_gb: "~8 GB (offload)",
    languages: "EN, ZH & multi",
    license: "Apache 2.0",
    guidance_kind: "sampling",
    guidance_label: "Audio Token Focus",
    inline_tags: [],
    is_default: false,
  },
  {
    id: "spark-tts-0.5b",
    name: "Spark-TTS 0.5B",
    hf_repo: "SparkAudio/Spark-TTS-0.5B",
    tagline: "Ultra-fast ~4 GB · CoT attributes",
    sample_rate: 16000,
    vram_gb: "~4 GB",
    languages: "EN & ZH",
    license: "Apache 2.0",
    guidance_kind: "sampling",
    guidance_label: "CoT Sampling Focus",
    inline_tags: [],
    is_default: false,
  },
  {
    id: "voicesculptor-vd",
    name: "VoiceSculptor-VD",
    hf_repo: "ASLP-lab/VoiceSculptor-VD",
    tagline: "3B InstructTTS leader · EN & ZH",
    sample_rate: 16000,
    vram_gb: "~9 GB (offload)",
    languages: "EN & ZH",
    license: "Apache 2.0",
    guidance_kind: "sampling",
    guidance_label: "LLaSA Sampling Focus",
    inline_tags: [],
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
  if (modelId === "maya1") {
    const temp =
      g <= 0.5 ? 0.95 + (0.65 - 0.95) * (g / 0.5) : 0.65 + (0.4 - 0.65) * ((g - 0.5) / 0.5);
    const topP =
      g <= 0.5 ? 0.95 + (0.9 - 0.95) * (g / 0.5) : 0.9 + (0.8 - 0.9) * ((g - 0.5) / 0.5);
    const topK =
      g <= 0.5 ? Math.round(50 - 10 * (g / 0.5)) : Math.round(40 - 15 * ((g - 0.5) / 0.5));
    return [`temp ${temp.toFixed(2)}`, `top_p ${topP.toFixed(2)}`, `top_k ${topK}`];
  }
  if (modelId === "moss-voicegenerator") {
    const temp =
      g <= 0.5 ? 1.6 + (1.2 - 1.6) * (g / 0.5) : 1.2 + (0.8 - 1.2) * ((g - 0.5) / 0.5);
    const topP =
      g <= 0.5 ? 0.85 + (0.7 - 0.85) * (g / 0.5) : 0.7 + (0.55 - 0.7) * ((g - 0.5) / 0.5);
    const topK =
      g <= 0.5 ? Math.round(60 - 10 * (g / 0.5)) : Math.round(50 - 20 * ((g - 0.5) / 0.5));
    return [`temp ${temp.toFixed(2)}`, `top_p ${topP.toFixed(2)}`, `top_k ${topK}`];
  }
  if (modelId === "parler-tts-large") {
    const temp =
      g <= 0.5 ? 1.1 + (0.85 - 1.1) * (g / 0.5) : 0.85 + (0.6 - 0.85) * ((g - 0.5) / 0.5);
    const topP =
      g <= 0.5 ? 0.95 + (0.9 - 0.95) * (g / 0.5) : 0.9 + (0.8 - 0.9) * ((g - 0.5) / 0.5);
    const topK =
      g <= 0.5 ? Math.round(50 - 10 * (g / 0.5)) : Math.round(40 - 15 * ((g - 0.5) / 0.5));
    return [`temp ${temp.toFixed(2)}`, `top_p ${topP.toFixed(2)}`, `top_k ${topK}`];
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

function suggestVoiceNameFromPrompt(prompt: string): string {
  const stopWords = new Set(["a", "an", "the", "with", "in", "of", "and", "or", "her", "his"]);
  const words = prompt
    .replace(/[^a-zA-Z0-9\s-]/g, " ")
    .split(/\s+/)
    .filter((w) => w.length > 1 && !stopWords.has(w.toLowerCase()));
  if (words.length === 0) return "Designed Voice";
  return words
    .slice(0, 3)
    .map((w) => w.charAt(0).toUpperCase() + w.slice(1).toLowerCase())
    .join(" ");
}

function formatDuration(sec?: number | null): string {
  if (!sec || !Number.isFinite(sec)) return "0:00";
  const m = Math.floor(sec / 60);
  const s = Math.round(sec % 60);
  return `${m}:${s.toString().padStart(2, "0")}`;
}

function formatRelativeTime(iso?: string | null): string {
  if (!iso) return "";
  const diffSec = Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 1000));
  if (diffSec < 60) return "just now";
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)}m ago`;
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)}h ago`;
  return `${Math.floor(diffSec / 86400)}d ago`;
}

/** Deterministic tasteful bar heights for a track before its WAV is decoded. */
function buildPlaceholderBars(seed: number, count = 42): number[] {
  const bars: number[] = [];
  let x = (seed || 1337) % 9973;
  for (let i = 0; i < count; i++) {
    x = (x * 16807) % 2147483647;
    const norm = (x % 1000) / 1000;
    const envelope = Math.sin((i / (count - 1)) * Math.PI);
    bars.push(Math.max(0.14, Math.min(1, 0.18 + norm * 0.82 * (0.45 + 0.55 * envelope))));
  }
  return bars;
}

function extractWaveformBars(buf: AudioBuffer, count = 42): number[] {
  const data = buf.getChannelData(0);
  const blockSize = Math.max(1, Math.floor(data.length / count));
  const peaks: number[] = [];
  let maxPeak = 0.001;
  for (let i = 0; i < count; i++) {
    let sum = 0;
    const start = i * blockSize;
    const end = Math.min(data.length, start + blockSize);
    for (let j = start; j < end; j++) {
      const a = Math.abs(data[j]);
      if (a > sum) sum = a;
    }
    peaks.push(sum);
    if (sum > maxPeak) maxPeak = sum;
  }
  return peaks.map((p) => Math.max(0.12, p / maxPeak));
}

export function VoiceDesignPanel({
  initialDraft,
  inspectorOpen,
  onToggleInspector,
  onVoicesSaved,
  onDraftsChanged,
}: VoiceDesignPanelProps) {
  const cachedForm = useMemo(() => readCachedForm(), []);
  const { data: colabAccounts = [] } = useSWR("voice-creation-colab-accounts", getColabAccounts);
  const { data: fetchedModels } = useSWR("voice-design-models", listVoiceDesignModels);
  const { data: recentJobs = [], mutate: mutateRecentJobs } = useSWR(
    "voice-design-standalone-jobs",
    () => listStandaloneVoiceDesignJobs(12),
  );
  const models = fetchedModels && fetchedModels.length > 0 ? fetchedModels : FALLBACK_MODELS;

  const [inspectorTab, setInspectorTab] = useState<"settings" | "history">("settings");
  const [modelPickerOpen, setModelPickerOpen] = useState(false);

  const [modelId, setModelId] = useState(cachedForm.modelId || "qwen3-voicedesign");
  const [prompt, setPrompt] = useState(cachedForm.prompt || "");
  const [previewText, setPreviewText] = useState(cachedForm.previewText || "");

  // Advanced Settings (Right Inspector Rail)
  const [generatePreviewText, setGeneratePreviewText] = useState(
    cachedForm.generatePreviewText ?? true,
  );
  const [guidanceScale, setGuidanceScale] = useState(cachedForm.guidanceScale ?? 0.5);
  const [colabAccountId, setColabAccountId] = useState("");
  const [allowDevOffline, setAllowDevOffline] = useState(false);

  // Generation & 3-Variation Audition State
  const [writingPreview, setWritingPreview] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [job, setJob] = useState<StandaloneVoiceDesignJob | null>(null);
  const [selectedIndices, setSelectedIndices] = useState<number[]>([0]);
  const hydratedJobRef = useRef(false);

  // Playback & live progress sweep
  const audioCtxRef = useRef<AudioContext | null>(null);
  const sourceRef = useRef<AudioBufferSourceNode | null>(null);
  const bufferCacheRef = useRef<Map<string, AudioBuffer>>(new Map());
  const rafRef = useRef<number | null>(null);
  const playStartRef = useRef<{ startedAt: number; duration: number }>({
    startedAt: 0,
    duration: 1,
  });
  const [waveformMap, setWaveformMap] = useState<Record<string, number[]>>({});
  const [playingIdx, setPlayingIdx] = useState<number | null>(null);
  const [playProgress, setPlayProgress] = useState(0);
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
    if (rafRef.current !== null) {
      window.cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
    }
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
    setPlayProgress(0);
  };

  useEffect(() => {
    return () => {
      stopAudio();
      if (audioCtxRef.current && audioCtxRef.current.state !== "closed") {
        void audioCtxRef.current.close();
      }
    };
  }, []);

  // Persist form inputs so accidental refreshes never lose prompt/settings
  useEffect(() => {
    try {
      window.localStorage.setItem(
        FORM_CACHE_STORAGE_KEY,
        JSON.stringify({
          modelId,
          prompt,
          previewText,
          generatePreviewText,
          guidanceScale,
        }),
      );
    } catch {
      // ignore
    }
  }, [modelId, prompt, previewText, generatePreviewText, guidanceScale]);

  // Restore active or running job from DB on page mount/refresh
  useEffect(() => {
    if (hydratedJobRef.current || recentJobs.length === 0) return;
    hydratedJobRef.current = true;
    let savedJobId: string | null = null;
    try {
      savedJobId = window.localStorage.getItem(ACTIVE_JOB_STORAGE_KEY);
    } catch {
      // ignore
    }
    const target =
      recentJobs.find((j) => j.status === "running" || j.status === "queued") ||
      (savedJobId ? recentJobs.find((j) => j.job_id === savedJobId) : null) ||
      recentJobs[0];
    if (target) {
      setJob(target);
      if (!voiceName && target.prompt) {
        setVoiceName(suggestVoiceNameFromPrompt(target.prompt));
      }
      if (target.auto_drafted) {
        onDraftsChanged?.();
      }
    }
  }, [recentJobs, voiceName, onDraftsChanged]);

  // Poll Colab VoiceDesign job every 4s until complete/failed
  useEffect(() => {
    if (!job || (job.status !== "running" && job.status !== "queued")) return;
    const timer = window.setInterval(async () => {
      try {
        const fresh = await getStandaloneVoiceDesignJob(job.job_id);
        setJob(fresh);
        if (fresh.status === "complete") {
          setSelectedIndices([0]);
          void mutateRecentJobs();
          onDraftsChanged?.();
          toast.success("3 voice variations ready & auto-saved to Drafts!");
        } else if (fresh.status === "failed") {
          void mutateRecentJobs();
          toast.error(fresh.error || "Voice Design job failed on Colab.");
        }
      } catch (err: unknown) {
        const status = (err as { response?: { status?: number } })?.response?.status;
        if (status === 404) {
          setJob(null);
        }
      }
    }, 4000);
    return () => window.clearInterval(timer);
  }, [job, mutateRecentJobs, onDraftsChanged]);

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
      try {
        window.localStorage.setItem(ACTIVE_JOB_STORAGE_KEY, started.job_id);
      } catch {
        // ignore
      }
      void mutateRecentJobs();
      if (started.auto_drafted) {
        onDraftsChanged?.();
      }
      setPreviewText(started.preview_text);
      setSelectedIndices([0]);
      setVoiceName(suggestVoiceNameFromPrompt(prompt.trim()));
      toast.success(
        started.status === "complete"
          ? "3 variations ready & auto-saved to Drafts!"
          : `${activeModel.name} dispatched to Colab (auto-saves to Drafts when done).`,
      );
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to start Voice Design.");
    } finally {
      setGenerating(false);
    }
  };

  const handleCancelJob = async () => {
    if (!job || cancelling) return;
    setCancelling(true);
    try {
      const updated = await cancelStandaloneVoiceDesignJob(job.job_id);
      setJob(updated);
      void mutateRecentJobs();
      if (updated.auto_drafted) onDraftsChanged?.();
      toast.info("Generation cancelled and Colab GPU released.");
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to cancel job.");
    } finally {
      setCancelling(false);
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
        setWaveformMap((prev) => ({ ...prev, [cacheKey]: extractWaveformBars(buf!, 42) }));
        setLoadingPlayIdx(null);
      }

      const src = ctx.createBufferSource();
      src.buffer = buf;
      src.connect(ctx.destination);
      src.onended = () => {
        if (sourceRef.current === src) {
          stopAudio();
        }
      };
      sourceRef.current = src;
      playStartRef.current = { startedAt: ctx.currentTime, duration: Math.max(0.1, buf.duration) };
      setPlayingIdx(idx);
      setPlayProgress(0);
      src.start(0);

      const tick = () => {
        if (!audioCtxRef.current || sourceRef.current !== src) return;
        const elapsed = audioCtxRef.current.currentTime - playStartRef.current.startedAt;
        const pct = Math.max(0, Math.min(1, elapsed / playStartRef.current.duration));
        setPlayProgress(pct);
        if (pct < 1) {
          rafRef.current = window.requestAnimationFrame(tick);
        }
      };
      rafRef.current = window.requestAnimationFrame(tick);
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
      toast.error("Select at least one variation to save.");
      return;
    }
    const cleanName = voiceName.trim() || suggestVoiceNameFromPrompt(job.prompt);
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
          destination === "bank" ? "Voice Bank" : "Drafts"
        }`,
      );
      onVoicesSaved(res.voices, destination);
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to save voices.");
    } finally {
      setSaving(false);
    }
  };

  const isRunning = job?.status === "running" || job?.status === "queued";

  return (
    <div className="flex-1 flex min-h-[calc(100vh-7.5rem)] relative">
      {/* Subtle Studio Ambient Lighting (barely-there depth, never gaudy) */}
      <div
        aria-hidden="true"
        className="pointer-events-none fixed inset-x-0 top-24 h-72 bg-[radial-gradient(ellipse_60%_50%_at_50%_0%,rgba(255,255,255,0.035),transparent_70%)]"
      />

      {/* CENTER EDITORIAL CANVAS (OpenAI Audio / ElevenLabs / Artlist pattern) */}
      <div className="flex-1 min-w-0 flex flex-col justify-between">
        <div className="w-full max-w-3xl mx-auto px-6 sm:px-10 py-8 sm:py-10 space-y-8 flex-1">
          {/* 1. Voice Description Composer */}
          <section className="space-y-3">
            <div className="flex items-center justify-between gap-2">
              <label
                htmlFor="vd-prompt"
                className="text-[11px] font-medium uppercase tracking-[0.12em] text-muted-foreground"
              >
                Voice Description
              </label>
              <button
                type="button"
                onClick={() => {
                  if (!inspectorOpen) onToggleInspector();
                  setInspectorTab("settings");
                  setModelPickerOpen(true);
                }}
                className="inline-flex items-center gap-1.5 text-[11px] text-muted-foreground hover:text-foreground transition-colors cursor-pointer"
              >
                <span className="h-1.5 w-1.5 rounded-full bg-emerald-400/80" />
                <span className="font-medium text-foreground/85">{activeModel.name}</span>
                <span className="text-muted-foreground/70">
                  · {Math.round(activeModel.sample_rate / 1000)} kHz
                </span>
              </button>
            </div>

            <textarea
              id="vd-prompt"
              rows={3}
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              onKeyDown={(e) => {
                if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
                  e.preventDefault();
                  void handleGenerate();
                }
              }}
              placeholder="Describe the voice you imagine — age, timbre, accent, pacing, and emotional character..."
              className="w-full resize-none rounded-xl border border-border/50 bg-muted/[0.22] hover:border-border/80 focus:border-foreground/30 focus:bg-muted/[0.3] px-4 py-3.5 text-[15px] leading-relaxed text-foreground placeholder:text-muted-foreground/60 focus:outline-none transition-colors"
            />

            {/* Quiet Quick-Start Presets */}
            <div className="flex items-center gap-1.5 flex-wrap">
              {PROMPT_PRESETS.map((p) => (
                <button
                  key={p.label}
                  type="button"
                  onClick={() => setPrompt(p.prompt)}
                  className="px-2.5 py-1 rounded-md border border-border/45 bg-transparent hover:bg-muted/50 text-[11px] text-muted-foreground hover:text-foreground transition-colors cursor-pointer"
                >
                  {p.label}
                </button>
              ))}
            </div>
          </section>

          {/* 2. Audition Script */}
          <section className="space-y-2.5 pt-2 border-t border-border/40">
            <div className="flex items-center justify-between gap-2">
              <label
                htmlFor="vd-preview"
                className="text-[11px] font-medium uppercase tracking-[0.12em] text-muted-foreground"
              >
                Audition Script
              </label>
              <button
                type="button"
                disabled={!prompt.trim() || writingPreview}
                onClick={() => void handleWritePreviewText()}
                className="inline-flex items-center gap-1 text-[11px] text-muted-foreground hover:text-foreground disabled:opacity-35 transition-colors cursor-pointer"
              >
                {writingPreview ? (
                  <RiLoader4Line className="h-3 w-3 animate-spin" />
                ) : (
                  <RiMagicLine className="h-3 w-3" />
                )}
                <span>Auto-write</span>
              </button>
            </div>

            <textarea
              id="vd-preview"
              rows={2}
              value={previewText}
              onChange={(e) => setPreviewText(e.target.value)}
              placeholder={
                generatePreviewText
                  ? "An in-character preview script will be written automatically (or type your own line here)..."
                  : "Type the exact line you want the designed voice to speak..."
              }
              className="w-full resize-none rounded-xl border border-border/40 bg-transparent hover:border-border/70 focus:border-foreground/30 focus:bg-muted/[0.18] px-4 py-3 text-sm leading-relaxed text-foreground/90 placeholder:text-muted-foreground/50 focus:outline-none transition-colors"
            />

            {activeModel.inline_tags.length > 0 && (
              <div className="flex items-center gap-1.5 flex-wrap">
                <span className="text-[10px] uppercase tracking-wider text-muted-foreground/60">
                  Tags
                </span>
                {activeModel.inline_tags.map((tag) => (
                  <button
                    key={tag}
                    type="button"
                    onClick={() =>
                      setPreviewText((prev) => (prev ? `${prev.trimEnd()} ${tag} ` : `${tag} `))
                    }
                    className="px-2 py-0.5 rounded border border-border/50 bg-muted/30 hover:bg-muted text-[10px] font-mono text-muted-foreground hover:text-foreground transition-colors cursor-pointer"
                  >
                    {tag}
                  </button>
                ))}
              </div>
            )}
          </section>

          {/* 3. Audition Stage — Sleek Horizontal Waveform Tracks (Artlist / OpenAI Audio pattern) */}
          {job && (
            <section className="space-y-4 pt-4 border-t border-border/40">
              <div className="flex items-center justify-between gap-3">
                <div className="space-y-0.5">
                  <div className="flex items-center gap-2">
                    <h2 className="text-xs font-medium uppercase tracking-[0.12em] text-foreground/90">
                      Audition Takes
                    </h2>
                    {job.auto_drafted && (
                      <span className="text-[10px] text-emerald-400/90 font-medium">
                        · Saved in Drafts
                      </span>
                    )}
                  </div>
                  <p className="text-xs text-muted-foreground">
                    {job.status === "complete"
                      ? "Play each take and pick 1, 2, or all 3 to promote to your Voice Bank."
                      : job.status === "failed"
                        ? job.error || "Generation failed."
                        : job.stage ||
                          "Synthesizing 3 variations on Google Colab — safe to refresh."}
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

              {/* 3 Horizontal Audio Track Rows */}
              {job.variations.length > 0 && (
                <div className="divide-y divide-border/40 rounded-xl border border-border/50 bg-muted/[0.14] overflow-hidden">
                  {job.variations.map((v) => {
                    const isSelected = selectedIndices.includes(v.index);
                    const isPlayingThis = playingIdx === v.index;
                    const isLoadingThis = loadingPlayIdx === v.index;
                    const cacheKey = `${job.job_id}:${v.index}`;
                    const bars = waveformMap[cacheKey] || buildPlaceholderBars(v.seed, 42);

                    return (
                      <div
                        key={v.index}
                        onClick={() => toggleVariationSelected(v.index)}
                        className={cn(
                          "group flex items-center gap-4 px-4 py-3.5 cursor-pointer transition-colors",
                          isSelected ? "bg-muted/[0.42]" : "hover:bg-muted/[0.22]",
                        )}
                      >
                        {/* Transport Button */}
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            void handlePlayVariation(v.index);
                          }}
                          className={cn(
                            "h-9 w-9 rounded-full shrink-0 flex items-center justify-center transition-all cursor-pointer",
                            isPlayingThis
                              ? "bg-foreground text-background scale-105"
                              : "bg-muted/80 text-foreground hover:bg-foreground hover:text-background",
                          )}
                          aria-label={isPlayingThis ? `Pause ${v.label}` : `Play ${v.label}`}
                        >
                          {isLoadingThis ? (
                            <RiLoader4Line className="h-4 w-4 animate-spin" />
                          ) : isPlayingThis ? (
                            <RiPauseFill className="h-4 w-4" />
                          ) : (
                            <RiPlayFill className="h-4 w-4 ml-0.5" />
                          )}
                        </button>

                        {/* Label */}
                        <div className="w-20 shrink-0">
                          <div className="text-xs font-medium text-foreground">{v.label}</div>
                          <div className="text-[10px] font-mono text-muted-foreground/70">
                            {formatDuration(v.duration_seconds)}
                          </div>
                        </div>

                        {/* Visual Waveform Bar Strip with Live Sweep */}
                        <div className="flex-1 h-8 flex items-center gap-[3px] min-w-0">
                          {bars.map((h, barIdx) => {
                            const barPos = barIdx / Math.max(1, bars.length - 1);
                            const isLit = isPlayingThis && barPos <= playProgress;
                            return (
                              <span
                                key={barIdx}
                                style={{ height: `${Math.round(h * 100)}%` }}
                                className={cn(
                                  "flex-1 rounded-full transition-colors duration-100",
                                  isLit
                                    ? "bg-foreground"
                                    : isPlayingThis
                                      ? "bg-foreground/30"
                                      : isSelected
                                        ? "bg-foreground/45"
                                        : "bg-foreground/20 group-hover:bg-foreground/30",
                                )}
                              />
                            );
                          })}
                        </div>

                        {/* Subtle Selection Check */}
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

              {/* Sleek Inline Save / Promote Bar (Calm Hierarchy — No Competing White Blocks!) */}
              {job.variations.length > 0 && (
                <div className="flex flex-col sm:flex-row sm:items-center gap-3 pt-1">
                  <input
                    type="text"
                    value={voiceName}
                    onChange={(e) => setVoiceName(e.target.value)}
                    placeholder="Name your voice..."
                    className="flex-1 h-9 rounded-lg border border-border/60 bg-muted/[0.2] px-3 text-xs text-foreground placeholder:text-muted-foreground/60 focus:outline-none focus:border-foreground/35"
                  />

                  {/* Quiet Gender Segmented Control */}
                  <div className="inline-flex h-9 rounded-lg border border-border/60 bg-muted/[0.2] p-0.5 text-[11px] shrink-0">
                    {(["male", "female", "neutral"] as const).map((g) => (
                      <button
                        key={g}
                        type="button"
                        onClick={() => setGender(g)}
                        className={cn(
                          "px-2.5 rounded-md capitalize transition-colors cursor-pointer",
                          gender === g
                            ? "bg-muted text-foreground font-medium"
                            : "text-muted-foreground hover:text-foreground",
                        )}
                      >
                        {g}
                      </button>
                    ))}
                  </div>

                  {/* Destination Segmented Control */}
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
                      Voice Bank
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

        {/* Sticky Bottom Action Bar (Hume AI / Artlist / ElevenLabs pattern) */}
        <div className="sticky bottom-0 z-10 border-t border-border/50 bg-background/85 backdrop-blur-md">
          <div className="w-full max-w-3xl mx-auto px-6 sm:px-10 h-16 flex items-center justify-between gap-4">
            <div className="text-[11px] text-muted-foreground hidden sm:flex items-center gap-2">
              <span>{prompt.trim().length} chars</span>
              <span className="text-border">·</span>
              <span>3 seed variations</span>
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
                <span>{generating ? "Dispatching..." : "Generate Voice"}</span>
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

      {/* DOCKED RIGHT INSPECTOR RAIL — Settings | History (ElevenLabs pattern, zero layout jump!) */}
      {inspectorOpen && (
        <aside className="w-full lg:w-[340px] shrink-0 border-t lg:border-t-0 lg:border-l border-border/60 bg-muted/[0.08] flex flex-col">
          {/* Rail Tabs Header */}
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
              {/* Sleek Custom Model Selector Card (ElevenLabs pattern) */}
              <div className="space-y-2 relative">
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
                  <div className="rounded-xl border border-border bg-card shadow-lg p-1.5 space-y-0.5 max-h-72 overflow-y-auto">
                    {models.map((m) => {
                      const active = m.id === activeModel.id;
                      return (
                        <button
                          key={m.id}
                          type="button"
                          onClick={() => {
                            setModelId(m.id);
                            setModelPickerOpen(false);
                          }}
                          className={cn(
                            "w-full rounded-lg px-2.5 py-2 text-left transition-colors cursor-pointer flex items-start justify-between gap-2",
                            active ? "bg-muted text-foreground" : "hover:bg-muted/50 text-foreground/90",
                          )}
                        >
                          <div className="min-w-0">
                            <div className="text-xs font-medium truncate">{m.name}</div>
                            <div className="text-[10px] text-muted-foreground truncate mt-0.5">
                              {Math.round(m.sample_rate / 1000)} kHz · {m.vram_gb} · {m.languages}
                            </div>
                          </div>
                          {active && <RiCheckLine className="h-3.5 w-3.5 mt-0.5 shrink-0" />}
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>

              {/* Generate Preview Text Switch */}
              <div className="flex items-start justify-between gap-3 pt-5 border-t border-border/45">
                <div className="space-y-0.5">
                  <div className="text-xs font-medium text-foreground">Generate Preview Text</div>
                  <p className="text-[11px] text-muted-foreground leading-relaxed">
                    Auto-write a matching audition line alongside the voice.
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

              {/* Guidance Scale Slider */}
              <div className="space-y-3 pt-5 border-t border-border/45">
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
                  <span>Creative</span>
                  <span>Strict</span>
                </div>
                <div className="rounded-lg bg-background/60 border border-border/50 px-3 py-1.5 text-[10px] font-mono text-muted-foreground flex items-center justify-between">
                  {liveGuidanceChips.map((chip) => (
                    <span key={chip}>{chip}</span>
                  ))}
                </div>
              </div>

              {/* Compute / Colab */}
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
                  <span>Offline Preview (instant test tones)</span>
                </label>
              </div>
            </div>
          ) : (
            /* History Tab — Clean Chronological Runs List */
            <div className="p-3 space-y-1.5 flex-1 overflow-y-auto">
              {recentJobs.length === 0 ? (
                <div className="py-12 text-center text-xs text-muted-foreground">
                  No voice generations yet.
                </div>
              ) : (
                recentJobs.map((item) => {
                  const isCurrent = job?.job_id === item.job_id;
                  return (
                    <button
                      key={item.job_id}
                      type="button"
                      onClick={() => {
                        stopAudio();
                        setJob(item);
                        setSelectedIndices([0]);
                        setVoiceName(suggestVoiceNameFromPrompt(item.prompt));
                        try {
                          window.localStorage.setItem(ACTIVE_JOB_STORAGE_KEY, item.job_id);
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
                        </span>
                        <span className="shrink-0 font-mono">
                          {formatRelativeTime(item.created_at)}
                        </span>
                      </div>
                      <p className="text-xs text-foreground/90 line-clamp-2 mt-1 leading-relaxed">
                        {item.prompt}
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
