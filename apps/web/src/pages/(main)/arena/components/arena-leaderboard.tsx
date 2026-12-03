import { RiTrophyLine } from "@remixicon/react";
import type { ArenaLeaderboardResponse } from "@novelova/shared-types";

interface ArenaLeaderboardProps {
  leaderboard: ArenaLeaderboardResponse | null;
}

export function ArenaLeaderboard({ leaderboard }: ArenaLeaderboardProps) {
  if (!leaderboard || leaderboard.entries.length === 0) {
    return (
      <div className="rounded-xl border border-border/80 bg-card p-5 text-center space-y-1">
        <RiTrophyLine className="h-5 w-5 text-muted-foreground mx-auto" />
        <div className="text-xs font-medium text-foreground">No Arena Votes Yet</div>
        <p className="text-[11px] text-muted-foreground">
          Run your first blind A/B audition and cast a vote to build your personal model leaderboard.
        </p>
      </div>
    );
  }

  return (
    <div className="rounded-xl border border-border/80 bg-card overflow-hidden">
      <div className="px-4 py-3 border-b border-border/70 flex items-center justify-between">
        <div className="flex items-center gap-1.5 text-xs font-semibold text-foreground">
          <RiTrophyLine className="h-4 w-4 text-amber-500" />
          <span>Model Win-Rate & Speed Leaderboard</span>
        </div>
        <span className="text-[11px] text-muted-foreground tabular-nums">
          {leaderboard.total_sessions} sessions · {leaderboard.total_votes} votes
        </span>
      </div>

      <div className="overflow-x-auto">
        <table className="w-full text-xs">
          <thead>
            <tr className="border-b border-border/60 bg-muted/20 text-[10px] uppercase tracking-wider text-muted-foreground">
              <th className="text-left px-4 py-2 font-semibold">Model</th>
              <th className="text-right px-3 py-2 font-semibold">Win Rate</th>
              <th className="text-right px-3 py-2 font-semibold">W / L / T</th>
              <th className="text-right px-3 py-2 font-semibold">Avg RTF</th>
              <th className="text-right px-4 py-2 font-semibold">Auditions</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border/50">
            {leaderboard.entries.map((entry, idx) => (
              <tr key={entry.tts_model} className="hover:bg-muted/20">
                <td className="px-4 py-2.5">
                  <div className="flex items-center gap-2">
                    <span className="text-[10px] font-mono text-muted-foreground w-4">
                      #{idx + 1}
                    </span>
                    <div>
                      <div className="font-semibold text-foreground">{entry.model_name}</div>
                      <div className="text-[10px] font-mono text-muted-foreground">
                        {entry.tts_model}
                      </div>
                    </div>
                  </div>
                </td>
                <td className="px-3 py-2.5 text-right font-mono font-semibold text-emerald-600 dark:text-emerald-400 tabular-nums">
                  {entry.total_votes > 0 ? `${Math.round(entry.win_rate * 100)}%` : "—"}
                </td>
                <td className="px-3 py-2.5 text-right font-mono text-muted-foreground tabular-nums">
                  {entry.wins} / {entry.losses} / {entry.ties}
                </td>
                <td className="px-3 py-2.5 text-right font-mono text-muted-foreground tabular-nums">
                  {entry.avg_rtf != null ? `${entry.avg_rtf.toFixed(2)}x` : "—"}
                </td>
                <td className="px-4 py-2.5 text-right font-mono text-muted-foreground tabular-nums">
                  {entry.auditions_completed}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
