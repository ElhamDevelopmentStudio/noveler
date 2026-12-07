import { useEffect, useMemo, useRef, useState } from "react";
import useSWR from "swr";
import { WaveRangeSlider } from "@/components/ui/wave-range-slider";
import {
  RiArrowGoBackLine,
  RiArrowUpLine,
  RiCheckLine,
  RiCloseLine,
  RiFlaskLine,
  RiFocus3Line,
  RiInfinityLine,
  RiLoader4Line,
  RiMagicLine,
  RiSoundModuleLine,
  RiTimeLine,
} from "@remixicon/react";
import { toast } from "sonner";
import { getColabAccounts } from "@/services/colab";
import {
  listSfxCreationModels,
  sharpenSfxPrompt,
  startStandaloneSfxCreation,
  type SfxModelOption,
  type StandaloneSfxJob,
} from "@/services/sfx-creation";
import { cn } from "@/lib/utils";

export interface SfxComposerSeed {
  prompt: string;
  looping?: boolean;
  durationAuto?: boolean;
  durationSeconds?: number;
  promptInfluence?: number;
  modelId?: string;
  category?: "foley" | "atmosphere";
}

interface SfxFloatingComposerProps {
  externalSeed?: SfxComposerSeed | null;
  onJobStarted: (job: StandaloneSfxJob) => void;
}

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

const QUICK_CHIPS = [
  {
    label: "Footsteps on gravel",
    prompt: "Steady footsteps crunching on loose dry gravel path, close-mic Foley",
    looping: false,
    category: "foley" as const,
  },
  {
    label: "Rain on tin roof",
    prompt: "Steady night rain drumming on a corrugated tin roof with soft distant thunder",
    looping: true,
    category: "atmosphere" as const,
  },
  {
    label: "Sword clash",
    prompt: "Sharp steel broadswords clashing violently with a bright metallic ring",
    looping: false,
    category: "foley" as const,
  },
  {
    label: "Tavern fireplace",
    prompt: "Warm crackling hearth fire with quiet wooden tavern room tone",
    looping: true,
    category: "atmosphere" as const,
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

function computeLiveReadout(modelId: string, influence: number): string {
  const p = Math.max(0, Math.min(1, influence));
  if (modelId === "audioldm2") {
    const cfg = p <= 0.5 ? 2.0 + 1.5 * (p / 0.5) : 3.5 + 2.5 * ((p - 0.5) / 0.5);
    const steps = p <= 0.5 ? Math.round(40 + 20 * (p / 0.5)) : Math.round(60 + 20 * ((p - 0.5) / 0.5));
    return `cfg ${cfg.toFixed(1)} · ${steps} steps`;
  }
  if (modelId === "stable-audio-open") {
    const cfg = p <= 0.5 ? 2.0 + 3.5 * (p / 0.5) : 5.5 + 3.5 * ((p - 0.5) / 0.5);
    const steps = p <= 0.5 ? Math.round(50 + 25 * (p / 0.5)) : Math.round(75 + 25 * ((p - 0.5) / 0.5));
    return `cfg ${cfg.toFixed(1)} · ${steps} steps`;
  }
  if (modelId === "moss-soundeffect") {
    const temp = p <= 0.5 ? 1.5 - 0.4 * (p / 0.5) : 1.1 - 0.4 * ((p - 0.5) / 0.5);
    const topP = p <= 0.5 ? 0.88 - 0.13 * (p / 0.5) : 0.75 - 0.2 * ((p - 0.5) / 0.5);
    return `temp ${temp.toFixed(2)} · top_p ${topP.toFixed(2)}`;
  }
  const cfg = p <= 0.5 ? 1.5 + 2.0 * (p / 0.5) : 3.5 + 2.5 * ((p - 0.5) / 0.5);
  const steps = p <= 0.5 ? Math.round(25 + 10 * (p / 0.5)) : Math.round(35 + 15 * ((p - 0.5) / 0.5));
  return `cfg ${cfg.toFixed(1)} · ${steps} steps`;
}

type OpenPopover = "model" | "duration" | "influence" | null;

export function SfxFloatingComposer({
  externalSeed,
  onJobStarted,
}: SfxFloatingComposerProps) {
  const cached = useMemo(() => readCachedSfxForm(), []);
  const { data: colabAccounts = [] } = useSWR("sfx-creation-colab-accounts", getColabAccounts);
  const { data: fetchedModels } = useSWR("sfx-creation-models", listSfxCreationModels);
  const models = fetchedModels && fetchedModels.length > 0 ? fetchedModels : FALLBACK_SFX_MODELS;

  const [openPopover, setOpenPopover] = useState<OpenPopover>(null);
  const dockRef = useRef<HTMLDivElement | null>(null);

  const [modelId, setModelId] = useState(cached.modelId || "tangoflux");
  const [prompt, setPrompt] = useState(cached.prompt || "");
  const [unsharpenedPrompt, setUnsharpenedPrompt] = useState<string | null>(null);
  const [looping, setLooping] = useState(cached.looping ?? false);
  const [durationAuto, setDurationAuto] = useState(cached.durationAuto ?? true);
  const [durationSeconds, setDurationSeconds] = useState(cached.durationSeconds ?? 5.0);
  const [promptInfluence, setPromptInfluence] = useState(cached.promptInfluence ?? 0.5);
  const [category, setCategory] = useState<"foley" | "atmosphere">(cached.category || "foley");
  const [colabAccountId, setColabAccountId] = useState("");
  const [allowDevOffline, setAllowDevOffline] = useState(false);

  const [sharpening, setSharpening] = useState(false);
  const [generating, setGenerating] = useState(false);

  // Close popovers on outside click
  useEffect(() => {
    if (!openPopover) return;
    const onMouseDown = (e: MouseEvent) => {
      if (dockRef.current && !dockRef.current.contains(e.target as Node)) {
        setOpenPopover(null);
      }
    };
    window.addEventListener("mousedown", onMouseDown);
    return () => window.removeEventListener("mousedown", onMouseDown);
  }, [openPopover]);

  // Apply external seed when user clicks "Use prompt" on any item
  useEffect(() => {
    if (!externalSeed) return;
    setPrompt(externalSeed.prompt);
    setUnsharpenedPrompt(null);
    if (typeof externalSeed.looping === "boolean") setLooping(externalSeed.looping);
    if (typeof externalSeed.durationAuto === "boolean") setDurationAuto(externalSeed.durationAuto);
    if (typeof externalSeed.durationSeconds === "number") {
      setDurationSeconds(externalSeed.durationSeconds);
    }
    if (typeof externalSeed.promptInfluence === "number") {
      setPromptInfluence(externalSeed.promptInfluence);
    }
    if (externalSeed.category) setCategory(externalSeed.category);
    if (externalSeed.modelId && models.some((m) => m.id === externalSeed.modelId)) {
      setModelId(externalSeed.modelId);
    }
  }, [externalSeed, models]);

  // Persist form state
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

  const activeModel = useMemo(
    () => models.find((m) => m.id === modelId) || models[0],
    [models, modelId],
  );

  const handleSharpen = async () => {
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
      toast.success("Prompt sharpened!");
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to sharpen prompt.");
    } finally {
      setSharpening(false);
    }
  };

  const handleGenerate = async () => {
    if (prompt.trim().length < 3 || generating) return;
    setOpenPopover(null);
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
      onJobStarted(started);
      toast.success(
        started.status === "complete"
          ? "3 sound takes ready & auto-saved to Drafts!"
          : `${activeModel.name} dispatched to Colab (auto-saves to Drafts when done).`,
      );
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to generate sound effect.");
    } finally {
      setGenerating(false);
    }
  };

  return (
    <div className="fixed bottom-5 inset-x-0 z-30 pointer-events-none px-4">
      <div
        ref={dockRef}
        className="pointer-events-auto relative mx-auto w-full max-w-2xl rounded-2xl border border-border/80 bg-card/95 backdrop-blur-xl shadow-[0_18px_50px_rgba(0,0,0,0.45)] p-3 space-y-2.5"
      >
        {/* UPWARD POPOVER: Model + Colab GPU */}
        {openPopover === "model" && (
          <div className="absolute bottom-full left-0 mb-2.5 w-80 rounded-xl border border-border bg-card shadow-2xl p-3 space-y-3">
            <div className="text-[11px] font-medium text-muted-foreground px-1">SFX Model</div>
            <div className="space-y-0.5">
              {models.map((m) => {
                const active = m.id === activeModel.id;
                return (
                  <button
                    key={m.id}
                    type="button"
                    onClick={() => {
                      setModelId(m.id);
                      if (durationSeconds > m.max_duration_seconds) {
                        setDurationSeconds(m.max_duration_seconds);
                      }
                    }}
                    className={cn(
                      "w-full rounded-lg px-2.5 py-2 text-left flex items-start justify-between gap-2 transition-colors cursor-pointer",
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

            <div className="pt-2.5 border-t border-border/60 space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[11px] text-muted-foreground">Colab GPU</span>
                <select
                  value={colabAccountId}
                  disabled={allowDevOffline}
                  onChange={(e) => setColabAccountId(e.target.value)}
                  className="h-7 rounded-md border border-border/70 bg-background px-2 text-[11px] text-foreground disabled:opacity-40"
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
        )}

        {/* UPWARD POPOVER: Duration */}
        {openPopover === "duration" && (
          <div className="absolute bottom-full left-24 mb-2.5 w-64 rounded-xl border border-border bg-card shadow-2xl p-3.5 space-y-3">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-foreground">Duration</span>
              <button
                type="button"
                onClick={() => setDurationAuto((v) => !v)}
                className={cn(
                  "px-2 py-0.5 rounded text-[10px] font-medium border transition-colors cursor-pointer",
                  durationAuto
                    ? "bg-muted text-foreground border-border"
                    : "border-border/60 text-muted-foreground hover:text-foreground",
                )}
              >
                Auto
              </button>
            </div>
            <WaveRangeSlider
              min={0.5}
              max={activeModel.max_duration_seconds}
              step={0.5}
              value={durationSeconds}
              onValueChange={(val) => {
                setDurationAuto(false);
                setDurationSeconds(val);
              }}
              size="md"
              bars={22}
              aria-label="Sound effect duration"
              formatValueText={(v) => `${v.toFixed(1)}s`}
              className={cn(durationAuto && "opacity-45")}
            />
            <div className="flex items-center justify-between text-[10px] font-mono text-muted-foreground">
              <span>0.5s</span>
              <span className="text-foreground">
                {durationAuto ? "Auto" : `${durationSeconds.toFixed(1)}s`}
              </span>
              <span>{activeModel.max_duration_seconds}s</span>
            </div>
          </div>
        )}

        {/* UPWARD POPOVER: Prompt Influence */}
        {openPopover === "influence" && (
          <div className="absolute bottom-full left-40 mb-2.5 w-64 rounded-xl border border-border bg-card shadow-2xl p-3.5 space-y-2.5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-foreground">Prompt Influence</span>
              <span className="text-[11px] font-mono text-foreground">
                {Math.round(promptInfluence * 100)}%
              </span>
            </div>
            <WaveRangeSlider
              min={0}
              max={1}
              step={0.05}
              value={promptInfluence}
              onValueChange={setPromptInfluence}
              size="md"
              bars={22}
              aria-label="Prompt influence"
              formatValueText={(v) => `${Math.round(v * 100)}%`}
            />
            <div className="flex items-center justify-between text-[10px] text-muted-foreground">
              <span>Low (Creative)</span>
              <span>High (Strict)</span>
            </div>
            <div className="text-[10px] font-mono text-muted-foreground/80 pt-1 border-t border-border/50">
              {computeLiveReadout(activeModel.id, promptInfluence)}
            </div>
          </div>
        )}

        {/* Row 1: Quiet Quick Suggestion Chips */}
        {!prompt && (
          <div className="flex items-center gap-1.5 overflow-x-auto pb-0.5">
            {QUICK_CHIPS.map((c) => (
              <button
                key={c.label}
                type="button"
                onClick={() => {
                  setPrompt(c.prompt);
                  setUnsharpenedPrompt(null);
                  setLooping(c.looping);
                  setCategory(c.category);
                }}
                className="px-2.5 py-1 rounded-lg border border-border/60 bg-muted/35 hover:bg-muted text-[11px] text-muted-foreground hover:text-foreground transition-colors cursor-pointer shrink-0"
              >
                {c.label}
              </button>
            ))}
          </div>
        )}

        {/* Row 2: Borderless Prompt Input */}
        <div className="flex items-start gap-2">
          <textarea
            rows={prompt.length > 90 ? 3 : 2}
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            onKeyDown={(e) => {
              if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
                e.preventDefault();
                void handleGenerate();
              }
            }}
            placeholder="Describe a sound..."
            className="flex-1 resize-none bg-transparent px-1.5 py-1 text-sm leading-relaxed text-foreground placeholder:text-muted-foreground/60 focus:outline-none"
          />

          <div className="flex items-center gap-1 shrink-0 pt-0.5">
            {unsharpenedPrompt && (
              <button
                type="button"
                onClick={() => {
                  setPrompt(unsharpenedPrompt);
                  setUnsharpenedPrompt(null);
                }}
                title="Revert sharpened prompt"
                className="h-6 w-6 rounded-md flex items-center justify-center text-muted-foreground hover:text-foreground hover:bg-muted/60 transition-colors cursor-pointer"
              >
                <RiArrowGoBackLine className="h-3.5 w-3.5" />
              </button>
            )}
            {prompt && (
              <button
                type="button"
                onClick={() => {
                  setPrompt("");
                  setUnsharpenedPrompt(null);
                }}
                title="Clear prompt"
                className="h-6 w-6 rounded-md flex items-center justify-center text-muted-foreground hover:text-foreground hover:bg-muted/60 transition-colors cursor-pointer"
              >
                <RiCloseLine className="h-3.5 w-3.5" />
              </button>
            )}
          </div>
        </div>

        {/* Row 3: Compact Inline Controls + Circular Send Button (ElevenLabs pattern) */}
        <div className="flex items-center justify-between gap-2 pt-1 border-t border-border/45">
          <div className="flex items-center gap-1 flex-wrap">
            {/* Model Pill */}
            <button
              type="button"
              onClick={() => setOpenPopover((p) => (p === "model" ? null : "model"))}
              className={cn(
                "inline-flex items-center gap-1.5 h-7 px-2.5 rounded-lg border text-[11px] font-medium transition-colors cursor-pointer",
                openPopover === "model"
                  ? "border-foreground/50 bg-muted text-foreground"
                  : "border-border/70 bg-muted/40 text-foreground/90 hover:bg-muted",
              )}
            >
              <RiSoundModuleLine className="h-3.5 w-3.5 text-amber-400/90" />
              <span>{activeModel.name}</span>
            </button>

            {/* Looping 1-Click Toggle Pill */}
            <button
              type="button"
              onClick={() => setLooping((v) => !v)}
              title="Toggle seamless looping"
              className={cn(
                "inline-flex items-center gap-1 h-7 px-2.5 rounded-lg text-[11px] font-medium transition-colors cursor-pointer",
                looping
                  ? "bg-muted text-foreground"
                  : "text-muted-foreground hover:text-foreground hover:bg-muted/45",
              )}
            >
              <RiInfinityLine className="h-3.5 w-3.5" />
              <span>{looping ? "On" : "Off"}</span>
            </button>

            {/* Duration Pill */}
            <button
              type="button"
              onClick={() => setOpenPopover((p) => (p === "duration" ? null : "duration"))}
              className={cn(
                "inline-flex items-center gap-1 h-7 px-2.5 rounded-lg text-[11px] font-medium transition-colors cursor-pointer",
                openPopover === "duration"
                  ? "bg-muted text-foreground"
                  : "text-muted-foreground hover:text-foreground hover:bg-muted/45",
              )}
            >
              <RiTimeLine className="h-3.5 w-3.5" />
              <span>{durationAuto ? "Auto" : `${durationSeconds.toFixed(1)}s`}</span>
            </button>

            {/* Prompt Influence Pill */}
            <button
              type="button"
              onClick={() => setOpenPopover((p) => (p === "influence" ? null : "influence"))}
              className={cn(
                "inline-flex items-center gap-1 h-7 px-2.5 rounded-lg text-[11px] font-medium transition-colors cursor-pointer",
                openPopover === "influence"
                  ? "bg-muted text-foreground"
                  : "text-muted-foreground hover:text-foreground hover:bg-muted/45",
              )}
            >
              <RiFocus3Line className="h-3.5 w-3.5" />
              <span>{Math.round(promptInfluence * 100)}%</span>
            </button>

            {/* LLM Prompt Sharpener Pill */}
            <button
              type="button"
              disabled={!prompt.trim() || sharpening}
              onClick={() => void handleSharpen()}
              title="Sharpen prompt with your configured LLM"
              className={cn(
                "inline-flex items-center gap-1 h-7 px-2.5 rounded-lg text-[11px] font-medium transition-colors cursor-pointer disabled:opacity-35",
                unsharpenedPrompt
                  ? "bg-muted text-foreground"
                  : "text-muted-foreground hover:text-foreground hover:bg-muted/45",
              )}
            >
              {sharpening ? (
                <RiLoader4Line className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <RiMagicLine className="h-3.5 w-3.5" />
              )}
              <span>{sharpening ? "Sharpening..." : "Sharpen"}</span>
            </button>
          </div>

          {/* Right: Circular ↑ Generate Button */}
          <div className="flex items-center gap-2 shrink-0">
            <span className="text-[10px] text-muted-foreground/70 hidden sm:inline font-mono">
              3 takes
            </span>
            <button
              type="button"
              disabled={generating || prompt.trim().length < 3}
              onClick={() => void handleGenerate()}
              title="Generate Sound (⌘↵)"
              className="h-8 w-8 rounded-full bg-foreground text-background flex items-center justify-center hover:opacity-90 disabled:opacity-30 transition-all cursor-pointer"
            >
              {generating ? (
                <RiLoader4Line className="h-4 w-4 animate-spin" />
              ) : (
                <RiArrowUpLine className="h-4 w-4" />
              )}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
