import { useEffect, useRef, useState } from "react";
import {
  RiAwardLine,
  RiEyeLine,
  RiLoader4Line,
  RiPauseFill,
  RiPlayFill,
  RiRefreshLine,
} from "@remixicon/react";
import { toast } from "sonner";
import type { ArenaSession } from "@novelova/shared-types";
import { Button } from "@/components/ui/button";
import {
  castArenaVote,
  fetchArenaSampleArrayBuffer,
  getArenaSession,
  revealArenaSession,
} from "@/services/arena";
import { cn } from "@/lib/utils";

interface ArenaStageProps {
  session: ArenaSession;
  onSessionUpdated: (next: ArenaSession) => void;
}

type VoteCriterion = "overall" | "emotion" | "pronunciation" | "consistency";

const CRITERIA: { id: VoteCriterion; label: string }[] = [
  { id: "overall", label: "Overall" },
  { id: "emotion", label: "Emotional Fidelity" },
  { id: "pronunciation", label: "Pronunciation" },
  { id: "consistency", label: "Voice Consistency" },
];

export function ArenaStage({ session, onSessionUpdated }: ArenaStageProps) {
  const audioCtxRef = useRef<AudioContext | null>(null);
  const sourceRef = useRef<AudioBufferSourceNode | null>(null);
  const bufferCacheRef = useRef<Map<string, AudioBuffer>>(new Map());

  const [playingKey, setPlayingKey] = useState<string | null>(null);
  const [loadingKey, setLoadingKey] = useState<string | null>(null);
  const [criterion, setCriterion] = useState<VoteCriterion>("overall");
  const [notes, setNotes] = useState("");
  const [voting, setVoting] = useState(false);
  const [polling, setPolling] = useState(false);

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
    setPlayingKey(null);
  };

  useEffect(() => {
    return () => {
      stopAudio();
      if (audioCtxRef.current && audioCtxRef.current.state !== "closed") {
        void audioCtxRef.current.close();
      }
    };
  }, []);

  // Poll every 5s while any Colab candidate is still running
  useEffect(() => {
    if (session.status !== "running" && session.status !== "queued") return;
    const timer = window.setInterval(async () => {
      try {
        const fresh = await getArenaSession(session.id);
        onSessionUpdated(fresh);
      } catch {
        // ignore transient poll error
      }
    }, 5000);
    return () => window.clearInterval(timer);
  }, [session.id, session.status, onSessionUpdated]);

  const handlePlaySample = async (candidateId: string, lineId: string) => {
    const key = `${candidateId}:${lineId}`;
    if (playingKey === key) {
      stopAudio();
      return;
    }
    stopAudio();

    try {
      if (!audioCtxRef.current || audioCtxRef.current.state === "closed") {
        audioCtxRef.current = new AudioContext();
      }
      const ctx = audioCtxRef.current;
      if (ctx.state === "suspended") await ctx.resume();

      let buf = bufferCacheRef.current.get(key);
      if (!buf) {
        setLoadingKey(key);
        const bytes = await fetchArenaSampleArrayBuffer(session.id, candidateId, lineId);
        buf = await ctx.decodeAudioData(bytes.slice(0));
        bufferCacheRef.current.set(key, buf);
        setLoadingKey(null);
      }

      const src = ctx.createBufferSource();
      src.buffer = buf;
      src.connect(ctx.destination);
      src.onended = () => {
        if (sourceRef.current === src) {
          sourceRef.current = null;
          setPlayingKey(null);
        }
      };
      sourceRef.current = src;
      setPlayingKey(key);
      src.start(0);
    } catch (err: unknown) {
      setLoadingKey(null);
      toast.error(err instanceof Error ? err.message : "Failed to play sample.");
    }
  };

  const handleVote = async (winnerCandidateId: string | null) => {
    if (voting) return;
    setVoting(true);
    try {
      const updated = await castArenaVote(session.id, {
        winner_candidate_id: winnerCandidateId,
        criterion,
        notes: notes.trim() || null,
        reveal_after_vote: true,
      });
      onSessionUpdated(updated);
      setNotes("");
      toast.success("Vote recorded and models revealed!");
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to submit vote.");
    } finally {
      setVoting(false);
    }
  };

  const handleReveal = async () => {
    try {
      const updated = await revealArenaSession(session.id);
      onSessionUpdated(updated);
      toast.success("Candidate identities revealed.");
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to reveal.");
    }
  };

  const handleManualSync = async () => {
    setPolling(true);
    try {
      const fresh = await getArenaSession(session.id);
      onSessionUpdated(fresh);
    } finally {
      setPolling(false);
    }
  };

  const candA = session.candidates[0];
  const candB = session.candidates[1];
  const isReady = session.status === "ready";

  return (
    <div className="rounded-xl border border-border/80 bg-card p-5 space-y-5">
      {/* Stage Header */}
      <div className="flex items-start justify-between gap-3 flex-wrap">
        <div>
          <div className="flex items-center gap-2">
            <h2 className="text-base font-semibold text-foreground">{session.title}</h2>
            <span
              className={cn(
                "px-2 py-0.5 rounded-full text-[10px] font-medium capitalize",
                session.status === "ready"
                  ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-400"
                  : session.status === "failed"
                    ? "bg-red-500/15 text-red-700 dark:text-red-400"
                    : "bg-amber-500/15 text-amber-700 dark:text-amber-400",
              )}
            >
              {session.status}
            </span>
            {session.blind_mode && !session.revealed && (
              <span className="px-2 py-0.5 rounded-full bg-muted text-muted-foreground text-[10px] font-medium">
                Blind Test
              </span>
            )}
          </div>
          <p className="text-xs text-muted-foreground mt-0.5">
            Listen to each line across Slot A and Slot B, then vote to reveal which model won.
          </p>
        </div>

        <div className="flex items-center gap-2">
          {!isReady && (
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={polling}
              onClick={handleManualSync}
              className="h-7 px-2.5 text-xs gap-1"
            >
              <RiRefreshLine className={cn("h-3.5 w-3.5", polling && "animate-spin")} />
              <span>Check Colab</span>
            </Button>
          )}
          {session.blind_mode && !session.revealed && (
            <Button
              type="button"
              size="sm"
              variant="ghost"
              onClick={handleReveal}
              className="h-7 px-2.5 text-xs gap-1 text-muted-foreground"
            >
              <RiEyeLine className="h-3.5 w-3.5" />
              <span>Reveal Early</span>
            </Button>
          )}
        </div>
      </div>

      {/* Candidate Summary Cards (Masked until revealed) */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
        {session.candidates.map((cand) => {
          const isWinner = session.winner_candidate_id === cand.id;
          return (
            <div
              key={cand.id}
              className={cn(
                "rounded-lg border px-3.5 py-2.5 flex items-center justify-between gap-2",
                isWinner
                  ? "border-emerald-500 bg-emerald-500/5"
                  : "border-border/70 bg-background/60",
              )}
            >
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <span className="h-5 w-5 rounded-md bg-foreground text-background text-[11px] font-bold flex items-center justify-center shrink-0">
                    {cand.slot_label}
                  </span>
                  <span className="text-xs font-semibold text-foreground truncate">
                    {cand.tts_model ? cand.tts_model : `Hidden Contender ${cand.slot_label}`}
                  </span>
                  {cand.voice_name && (
                    <span className="text-[11px] text-muted-foreground truncate">
                      · {cand.voice_name}
                    </span>
                  )}
                </div>
                <div className="text-[10px] font-mono text-muted-foreground mt-1 flex items-center gap-2">
                  <span className="capitalize">{cand.status}</span>
                  {cand.rtf != null && <span>· {cand.rtf.toFixed(2)}x RTF</span>}
                  {cand.total_gen_ms != null && (
                    <span>· {(cand.total_gen_ms / 1000).toFixed(1)}s gen</span>
                  )}
                </div>
                {cand.error_message && (
                  <div className="text-[10px] text-red-600 dark:text-red-400 mt-1 break-words">
                    {cand.error_message}
                  </div>
                )}
              </div>

              {isWinner && (
                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-emerald-500/15 text-emerald-700 dark:text-emerald-400 text-[10px] font-semibold shrink-0">
                  <RiAwardLine className="h-3 w-3" />
                  Winner
                </span>
              )}
            </div>
          );
        })}
      </div>

      {/* Line-by-Line Side-by-Side Playback */}
      <div className="space-y-2.5">
        {session.lines.map((line, idx) => (
          <div
            key={line.id}
            className="rounded-lg border border-border/70 bg-background/50 p-3 space-y-2"
          >
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2 text-xs">
                <span className="font-mono text-muted-foreground">#{idx + 1}</span>
                <span className="font-semibold text-foreground">{line.label}</span>
                {line.emotion && (
                  <span className="px-1.5 py-0.5 rounded bg-muted text-[10px] italic text-muted-foreground">
                    {line.emotion.replace(/^\[|\]$/g, "")}
                  </span>
                )}
              </div>
            </div>

            <p className="text-xs text-foreground/90 leading-relaxed">{line.text}</p>

            <div className="flex items-center gap-2 flex-wrap pt-1">
              {session.candidates.map((cand) => {
                const key = `${cand.id}:${line.id}`;
                const isThisPlaying = playingKey === key;
                const isThisLoading = loadingKey === key;
                const hasSample = cand.samples.some((s) => s.line_id === line.id);

                return (
                  <Button
                    key={cand.id}
                    type="button"
                    size="sm"
                    variant={isThisPlaying ? "default" : "outline"}
                    disabled={!hasSample || isThisLoading}
                    onClick={() => void handlePlaySample(cand.id, line.id)}
                    className="h-7 px-3 text-xs gap-1.5"
                  >
                    {isThisLoading ? (
                      <RiLoader4Line className="h-3.5 w-3.5 animate-spin" />
                    ) : isThisPlaying ? (
                      <RiPauseFill className="h-3.5 w-3.5" />
                    ) : (
                      <RiPlayFill className="h-3.5 w-3.5" />
                    )}
                    <span>
                      Play {cand.slot_label}
                      {cand.tts_model ? ` (${cand.tts_model})` : ""}
                    </span>
                  </Button>
                );
              })}
            </div>
          </div>
        ))}
      </div>

      {/* Blind Voting Bar */}
      {isReady && candA && candB && (
        <div className="rounded-lg border border-border/80 bg-muted/20 p-4 space-y-3">
          <div className="flex items-center justify-between gap-2 flex-wrap">
            <span className="text-xs font-semibold text-foreground">Cast Your Preference Vote</span>
            <div className="flex items-center gap-1">
              {CRITERIA.map((c) => (
                <button
                  key={c.id}
                  type="button"
                  onClick={() => setCriterion(c.id)}
                  className={cn(
                    "px-2 py-0.5 rounded text-[10px] font-medium transition-colors cursor-pointer",
                    criterion === c.id
                      ? "bg-foreground text-background"
                      : "bg-background text-muted-foreground hover:text-foreground border border-border/60",
                  )}
                >
                  {c.label}
                </button>
              ))}
            </div>
          </div>

          <input
            type="text"
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            placeholder="Optional listening notes (e.g. 'Slot A nailed the whisper on line 3')..."
            className="w-full h-8 rounded-md border border-border bg-background px-2.5 text-xs text-foreground placeholder:text-muted-foreground"
          />

          <div className="grid grid-cols-3 gap-2">
            <Button
              type="button"
              variant="outline"
              disabled={voting}
              onClick={() => void handleVote(candA.id)}
              className="h-9 text-xs font-semibold hover:border-emerald-500"
            >
              Slot {candA.slot_label} is Better
            </Button>
            <Button
              type="button"
              variant="ghost"
              disabled={voting}
              onClick={() => void handleVote(null)}
              className="h-9 text-xs border border-border/60"
            >
              Tie / Equally Good
            </Button>
            <Button
              type="button"
              variant="outline"
              disabled={voting}
              onClick={() => void handleVote(candB.id)}
              className="h-9 text-xs font-semibold hover:border-violet-500"
            >
              Slot {candB.slot_label} is Better
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
