import { useState } from "react";
import { RiFlaskLine, RiLoader4Line, RiPlayList2Line, RiSparklingLine } from "@remixicon/react";
import { toast } from "sonner";
import type {
  ArenaEvalPack,
  ArenaModelOption,
  ArenaSession,
  ColabAccount,
  Voice,
} from "@novelova/shared-types";
import { Button } from "@/components/ui/button";
import { createArenaSession } from "@/services/arena";
import { cn } from "@/lib/utils";

interface ArenaSetupCardProps {
  packs: ArenaEvalPack[];
  models: ArenaModelOption[];
  voices: Voice[];
  colabAccounts: ColabAccount[];
  onSessionCreated: (session: ArenaSession) => void;
}

export function ArenaSetupCard({
  packs,
  models,
  voices,
  colabAccounts,
  onSessionCreated,
}: ArenaSetupCardProps) {
  const [packId, setPackId] = useState<string>(packs[0]?.id || "litrpg_fantasy");
  const [modelA, setModelA] = useState<string>("qwen3-tts");
  const [voiceA, setVoiceA] = useState<string>("");
  const [colabA, setColabA] = useState<string>("");

  const [modelB, setModelB] = useState<string>("cosyvoice-3");
  const [voiceB, setVoiceB] = useState<string>("");
  const [colabB, setColabB] = useState<string>("");

  const [blindMode, setBlindMode] = useState(true);
  const [allowDevOffline, setAllowDevOffline] = useState(false);
  const [launching, setLaunching] = useState(false);

  const selectedPack = packs.find((p) => p.id === packId) || packs[0];

  const handleLaunch = async () => {
    if (launching) return;
    setLaunching(true);
    try {
      const session = await createArenaSession({
        pack_id: packId,
        blind_mode: blindMode,
        allow_dev_offline: allowDevOffline,
        candidates: [
          {
            tts_model: modelA,
            voice_id: voiceA || null,
            colab_account_id: colabA || null,
          },
          {
            tts_model: modelB,
            voice_id: voiceB || null,
            colab_account_id: colabB || null,
          },
        ],
      });
      toast.success(
        allowDevOffline
          ? "Offline Arena preview ready!"
          : "Arena A/B audition dispatched to Google Colab!",
      );
      onSessionCreated(session);
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to launch Arena session.");
    } finally {
      setLaunching(false);
    }
  };

  return (
    <div className="rounded-xl border border-border/80 bg-card p-5 space-y-5">
      <div className="flex items-start justify-between gap-3 flex-wrap">
        <div>
          <div className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground flex items-center gap-1.5">
            <RiSparklingLine className="h-3.5 w-3.5 text-emerald-600 dark:text-emerald-400" />
            <span>New A/B Audition</span>
          </div>
          <h2 className="text-base font-semibold text-foreground mt-0.5">
            Compare Voices & TTS Models Side-by-Side
          </h2>
          <p className="text-xs text-muted-foreground mt-0.5">
            Run a standardized 4-line genre pack on Google Colab before committing a full chapter.
          </p>
        </div>

        <div className="flex items-center gap-3 text-xs">
          <label className="inline-flex items-center gap-1.5 cursor-pointer select-none">
            <input
              type="checkbox"
              checked={blindMode}
              onChange={(e) => setBlindMode(e.target.checked)}
              className="accent-emerald-600"
            />
            <span className="font-medium text-foreground">Blind Mode</span>
          </label>
          <label
            className="inline-flex items-center gap-1.5 cursor-pointer select-none text-muted-foreground"
            title="Synthesize instant local test tones without consuming Colab GPU time"
          >
            <input
              type="checkbox"
              checked={allowDevOffline}
              onChange={(e) => setAllowDevOffline(e.target.checked)}
              className="accent-foreground"
            />
            <RiFlaskLine className="h-3.5 w-3.5" />
            <span>Offline Preview</span>
          </label>
        </div>
      </div>

      {/* Genre Evaluation Pack Picker */}
      <div className="space-y-2">
        <div className="text-xs font-medium text-foreground flex items-center gap-1.5">
          <RiPlayList2Line className="h-3.5 w-3.5 text-muted-foreground" />
          <span>Standardized 4-Line Evaluation Pack</span>
        </div>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5">
          {packs.map((pack) => (
            <button
              key={pack.id}
              type="button"
              onClick={() => setPackId(pack.id)}
              className={cn(
                "rounded-lg border p-3 text-left transition-colors cursor-pointer",
                packId === pack.id
                  ? "border-emerald-500 bg-emerald-500/5"
                  : "border-border/70 bg-background/60 hover:border-border",
              )}
            >
              <div className="text-xs font-semibold text-foreground">{pack.name}</div>
              <div className="text-[11px] text-muted-foreground mt-1 line-clamp-2">
                {pack.description}
              </div>
            </button>
          ))}
        </div>

        {selectedPack && (
          <div className="rounded-lg bg-muted/30 border border-border/50 px-3 py-2 space-y-1">
            {selectedPack.lines.map((line, i) => (
              <div key={line.id} className="text-[11px] text-muted-foreground flex gap-2">
                <span className="font-mono text-foreground/70 shrink-0">{i + 1}.</span>
                <span className="font-medium text-foreground/80 shrink-0">{line.label}:</span>
                <span className="truncate">{line.text}</span>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Candidate A vs Candidate B Selectors (Braintrust / ElevenLabs side-by-side pattern) */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
        {[
          {
            title: "Contender 1",
            accent: "bg-emerald-500",
            model: modelA,
            setModel: setModelA,
            voice: voiceA,
            setVoice: setVoiceA,
            colab: colabA,
            setColab: setColabA,
          },
          {
            title: "Contender 2",
            accent: "bg-violet-500",
            model: modelB,
            setModel: setModelB,
            voice: voiceB,
            setVoice: setVoiceB,
            colab: colabB,
            setColab: setColabB,
          },
        ].map((c) => (
          <div
            key={c.title}
            className="rounded-lg border border-border/70 bg-background/60 p-3.5 space-y-2.5"
          >
            <div className="flex items-center gap-2 text-xs font-semibold text-foreground">
              <span className={cn("h-2 w-2 rounded-full", c.accent)} />
              <span>{c.title}</span>
              {blindMode && (
                <span className="text-[10px] font-normal text-muted-foreground ml-auto">
                  Shuffled to A/B
                </span>
              )}
            </div>

            <div className="space-y-2">
              <div>
                <label className="block text-[10px] font-medium text-muted-foreground mb-1">
                  TTS Model
                </label>
                <select
                  value={c.model}
                  onChange={(e) => c.setModel(e.target.value)}
                  className="w-full h-8 rounded-md border border-border bg-background px-2 text-xs text-foreground"
                >
                  {models.map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.name} ({Math.round(m.vram_mb / 100) / 10} GB VRAM)
                    </option>
                  ))}
                </select>
              </div>

              <div className="grid grid-cols-2 gap-2">
                <div>
                  <label className="block text-[10px] font-medium text-muted-foreground mb-1">
                    Reference Voice (optional)
                  </label>
                  <select
                    value={c.voice}
                    onChange={(e) => c.setVoice(e.target.value)}
                    className="w-full h-8 rounded-md border border-border bg-background px-2 text-xs text-foreground"
                  >
                    <option value="">Default Narrator</option>
                    {voices.map((v) => (
                      <option key={v.id} value={v.id}>
                        {v.name}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label className="block text-[10px] font-medium text-muted-foreground mb-1">
                    Google Colab Account
                  </label>
                  <select
                    value={c.colab}
                    disabled={allowDevOffline}
                    onChange={(e) => c.setColab(e.target.value)}
                    className="w-full h-8 rounded-md border border-border bg-background px-2 text-xs text-foreground disabled:opacity-45"
                  >
                    <option value="">Auto Pool ({colabAccounts.length} active)</option>
                    {colabAccounts.map((a) => (
                      <option key={a.id} value={a.id}>
                        {a.label} ({a.default_gpu})
                      </option>
                    ))}
                  </select>
                </div>
              </div>
            </div>
          </div>
        ))}
      </div>

      {/* Footer Action */}
      <div className="flex items-center justify-between gap-3 pt-1 flex-wrap">
        <span className="text-[11px] text-muted-foreground">
          {allowDevOffline
            ? "Offline Preview: generates instant local audio tones for testing the blind voting flow."
            : "Estimated Colab GPU wait: ~2–3 minutes cold boot for 4 evaluation lines per contender."}
        </span>
        <Button
          type="button"
          disabled={launching}
          onClick={handleLaunch}
          className="h-8 px-4 text-xs gap-1.5"
        >
          {launching && <RiLoader4Line className="h-3.5 w-3.5 animate-spin" />}
          <span>{allowDevOffline ? "Launch Offline Preview" : "Launch Colab A/B Arena"}</span>
        </Button>
      </div>
    </div>
  );
}
