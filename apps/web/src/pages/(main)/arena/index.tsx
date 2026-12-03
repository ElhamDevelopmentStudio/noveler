import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import useSWR from "swr";
import { RiArrowLeftLine, RiEqualizerLine, RiSparklingLine } from "@remixicon/react";
import type { ArenaSession } from "@novelova/shared-types";
import { GlobalLoading } from "@/components/ui/global-loading";
import {
  getArenaLeaderboard,
  getArenaPacksAndModels,
  getArenaSession,
  listArenaSessions,
} from "@/services/arena";
import { getVoices } from "@/services/voices";
import { getColabAccounts } from "@/services/colab";
import { ArenaSetupCard } from "./components/arena-setup-card";
import { ArenaStage } from "./components/arena-stage";
import { ArenaLeaderboard } from "./components/arena-leaderboard";
import { cn } from "@/lib/utils";

export function ArenaPage() {
  const { sessionId } = useParams<{ sessionId?: string }>();
  const navigate = useNavigate();

  const { data: packsData, isLoading: loadingPacks } = useSWR(
    "arena-packs-and-models",
    getArenaPacksAndModels,
  );
  const { data: sessions = [], mutate: mutateSessions } = useSWR("arena-sessions", () =>
    listArenaSessions(20),
  );
  const { data: leaderboard, mutate: mutateLeaderboard } = useSWR(
    "arena-leaderboard",
    getArenaLeaderboard,
  );
  const { data: voices = [] } = useSWR("arena-voices", () => getVoices());
  const { data: colabAccounts = [] } = useSWR("arena-colab-accounts", getColabAccounts);

  const [activeSession, setActiveSession] = useState<ArenaSession | null>(null);

  useEffect(() => {
    if (!sessionId) {
      setActiveSession(null);
      return;
    }
    let cancelled = false;
    getArenaSession(sessionId)
      .then((s) => {
        if (!cancelled) setActiveSession(s);
      })
      .catch(() => {
        if (!cancelled) setActiveSession(null);
      });
    return () => {
      cancelled = true;
    };
  }, [sessionId]);

  if (loadingPacks || !packsData) {
    return <GlobalLoading text="Loading Arena...." />;
  }

  return (
    <div className="min-h-screen bg-background text-foreground flex flex-col">
      <header className="h-13 border-b border-border/80 px-4 sm:px-6 flex items-center justify-between gap-3 bg-card/80 backdrop-blur-xs sticky top-0 z-10">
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
            <RiSparklingLine className="h-4 w-4 text-emerald-600 dark:text-emerald-400" />
            <span>Voice & Model A/B Arena</span>
          </span>
        </div>

        <Link
          to="/studio"
          className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md border border-border/70 text-xs font-medium text-muted-foreground hover:text-foreground hover:bg-muted transition-colors"
        >
          <RiEqualizerLine className="h-3.5 w-3.5" />
          <span>Audio Studio</span>
        </Link>
      </header>

      <main className="max-w-5xl w-full mx-auto px-4 sm:px-6 py-6 space-y-6">
        <ArenaSetupCard
          packs={packsData.packs}
          models={packsData.models}
          voices={voices}
          colabAccounts={colabAccounts}
          onSessionCreated={(created) => {
            setActiveSession(created);
            void mutateSessions();
            void mutateLeaderboard();
            navigate(`/arena/${created.id}`);
          }}
        />

        {activeSession && (
          <ArenaStage
            session={activeSession}
            onSessionUpdated={(updated) => {
              setActiveSession(updated);
              void mutateSessions();
              void mutateLeaderboard();
            }}
          />
        )}

        <ArenaLeaderboard leaderboard={leaderboard ?? null} />

        {/* Recent Sessions History */}
        {sessions.length > 0 && (
          <div className="space-y-2.5">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
              Recent Auditions ({sessions.length})
            </h3>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
              {sessions.map((s) => (
                <button
                  key={s.id}
                  type="button"
                  onClick={() => navigate(`/arena/${s.id}`)}
                  className={cn(
                    "rounded-lg border px-3.5 py-2.5 text-left transition-colors cursor-pointer flex items-center justify-between gap-2",
                    activeSession?.id === s.id
                      ? "border-emerald-500 bg-emerald-500/5"
                      : "border-border/70 bg-card hover:border-border",
                  )}
                >
                  <div className="min-w-0">
                    <div className="text-xs font-semibold text-foreground truncate">{s.title}</div>
                    <div className="text-[10px] text-muted-foreground mt-0.5">
                      {s.candidates.length} contenders · {s.votes.length} votes ·{" "}
                      <span className="capitalize">{s.status}</span>
                    </div>
                  </div>
                  <span className="text-[10px] font-mono text-muted-foreground shrink-0">
                    {s.revealed ? "Revealed" : "Blind"}
                  </span>
                </button>
              ))}
            </div>
          </div>
        )}
      </main>
    </div>
  );
}
