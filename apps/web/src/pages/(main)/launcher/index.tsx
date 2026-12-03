import { useEffect } from "react";
import { Link, useNavigate } from "react-router-dom";
import useSWR from "swr";
import {
  RiAddLine,
  RiArrowRightUpLine,
  RiBookOpenLine,
  RiEqualizerLine,
  RiSparklingLine,
} from "@remixicon/react";
import { AppHeader } from "@/components/app-header";
import { useAuth } from "@/context/auth-context";
import { getProjects } from "@/services/projects";
import { getArenaLeaderboard } from "@/services/arena";
import { LauncherBackdrop } from "./components/launcher-backdrop";
import { LAUNCHER_DESTINATIONS } from "./components/launcher-destinations";
import { cn } from "@/lib/utils";

function getGreeting(): string {
  const hour = new Date().getHours();
  if (hour < 12) return "Good morning";
  if (hour < 18) return "Good afternoon";
  return "Good evening";
}

export function LauncherPage() {
  const { user } = useAuth();
  const navigate = useNavigate();

  const { data: projectsPage } = useSWR("launcher-recent-projects", () => getProjects());
  const { data: leaderboard } = useSWR("launcher-arena-summary", getArenaLeaderboard);

  const allProjects = projectsPage?.items || [];
  const recentProjects = allProjects.slice(0, 3);
  const totalProjects = allProjects.length;
  const firstProject = recentProjects[0];

  const projectsDest = LAUNCHER_DESTINATIONS.find((d) => d.id === "projects")!;
  const studioDest = LAUNCHER_DESTINATIONS.find((d) => d.id === "studio")!;
  const arenaDest = LAUNCHER_DESTINATIONS.find((d) => d.id === "arena")!;
  const utilityDests = LAUNCHER_DESTINATIONS.filter((d) => d.tier === "utility");

  // Keyboard quick-launch: 1 -> Projects, 2 -> Studio, 3 -> Arena
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable)
      ) {
        return;
      }
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "1") navigate("/projects");
      else if (e.key === "2") navigate(firstProject ? `/studio/${firstProject.id}` : "/studio");
      else if (e.key === "3") navigate("/arena");
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [navigate, firstProject]);

  const firstName = user?.name?.split(" ")[0] || "Creator";

  return (
    <div className="min-h-screen relative flex flex-col bg-background text-foreground overflow-x-hidden">
      <LauncherBackdrop />

      <AppHeader
        className="bg-background/70 backdrop-blur-md border-border/60"
        actions={
          <Link
            to="/projects/new"
            className="inline-flex items-center gap-1.5 h-8 px-3 rounded-lg bg-foreground text-background text-xs font-medium hover:opacity-90 transition-opacity"
          >
            <RiAddLine className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">New Project</span>
          </Link>
        }
      />

      <main className="relative z-10 flex-1 max-w-6xl w-full mx-auto px-4 sm:px-6 lg:px-8 py-10 sm:py-14 flex flex-col justify-center gap-8">
        {/* Editorial Hero Greeting */}
        <div className="flex flex-col md:flex-row md:items-end justify-between gap-4">
          <div className="space-y-2 max-w-2xl">
            <div className="inline-flex items-center gap-2 px-2.5 py-1 rounded-full border border-border/80 bg-card/75 backdrop-blur-xs text-[11px] font-medium text-muted-foreground">
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-500 animate-pulse" />
              <span>Novelova Production Suite</span>
            </div>
            <h1 className="font-display text-3xl sm:text-4xl lg:text-[42px] leading-[1.1] tracking-tight text-foreground">
              {getGreeting()}, {firstName}.
            </h1>
            <p className="text-sm sm:text-base text-muted-foreground leading-relaxed">
              Choose your workspace — manage manuscripts and casting, sculpt audio in the multi-track
              Studio, or audition voices blind in the Arena.
            </p>
          </div>

          <div className="hidden md:flex items-center gap-1.5 text-[11px] font-mono text-muted-foreground bg-card/70 backdrop-blur-xs border border-border/70 rounded-lg px-3 py-1.5 shrink-0">
            <span>Quick launch:</span>
            <kbd className="px-1.5 py-0.5 rounded bg-muted text-foreground font-semibold">1</kbd>
            <kbd className="px-1.5 py-0.5 rounded bg-muted text-foreground font-semibold">2</kbd>
            <kbd className="px-1.5 py-0.5 rounded bg-muted text-foreground font-semibold">3</kbd>
          </div>
        </div>

        {/* Asymmetric Editorial Bento Grid (Row 1: Projects 7 cols + Audio Studio 5 cols) */}
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
          {/* Destination 1: Projects Hub */}
          <div className="lg:col-span-7 group relative rounded-2xl border border-border/80 bg-card/85 backdrop-blur-md p-6 flex flex-col justify-between gap-6 transition-all duration-200 hover:border-foreground/30 hover:shadow-lg">
            <div className="space-y-4">
              <div className="flex items-start justify-between gap-3">
                <div className="flex items-center gap-3">
                  <div className="h-11 w-11 rounded-xl bg-foreground text-background flex items-center justify-center shadow-xs shrink-0">
                    <RiBookOpenLine className="h-5 w-5" />
                  </div>
                  <div>
                    <div className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
                      {projectsDest.eyebrow}
                    </div>
                    <h2 className="font-display text-xl font-semibold text-foreground">
                      {projectsDest.title}
                    </h2>
                  </div>
                </div>

                <div className="flex items-center gap-2">
                  <span className="text-[11px] font-mono text-muted-foreground tabular-nums">
                    {totalProjects} {totalProjects === 1 ? "book" : "books"}
                  </span>
                  <kbd className="hidden sm:inline-flex h-6 w-6 items-center justify-center rounded-md border border-border/80 bg-muted/60 text-[10px] font-mono text-muted-foreground">
                    1
                  </kbd>
                </div>
              </div>

              <p className="text-sm text-muted-foreground leading-relaxed max-w-xl">
                {projectsDest.description}
              </p>

              {/* Recent Projects Quick-Jump Strip */}
              {recentProjects.length > 0 && (
                <div className="pt-1 space-y-1.5">
                  <div className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
                    Jump back in
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {recentProjects.map((proj) => (
                      <Link
                        key={proj.id}
                        to={`/projects/${proj.id}`}
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-border/80 bg-background/80 hover:border-foreground/40 hover:bg-background text-xs font-medium text-foreground transition-colors max-w-[220px]"
                      >
                        <span className="truncate">{proj.title}</span>
                        <RiArrowRightUpLine className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
                      </Link>
                    ))}
                  </div>
                </div>
              )}
            </div>

            <div className="flex items-center justify-between gap-3 pt-4 border-t border-border/60">
              <div className="flex items-center gap-1.5 flex-wrap">
                {projectsDest.highlights.map((h) => (
                  <span
                    key={h}
                    className="px-2 py-0.5 rounded-md bg-muted/70 text-[10px] font-medium text-muted-foreground"
                  >
                    {h}
                  </span>
                ))}
              </div>
              <Link
                to="/projects"
                className="inline-flex items-center gap-1 text-xs font-semibold text-foreground hover:opacity-80 transition-opacity shrink-0"
              >
                <span>Open Projects</span>
                <RiArrowRightUpLine className="h-4 w-4 transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5" />
              </Link>
            </div>
          </div>

          {/* Destination 2: Audio Studio DAW */}
          <Link
            to={firstProject ? `/studio/${firstProject.id}` : "/studio"}
            className="lg:col-span-5 group relative rounded-2xl border border-emerald-500/30 bg-card/85 backdrop-blur-md p-6 flex flex-col justify-between gap-5 transition-all duration-200 hover:border-emerald-500/70 hover:shadow-lg overflow-hidden"
          >
            <div className="space-y-4">
              <div className="flex items-start justify-between gap-3">
                <div className="flex items-center gap-3">
                  <div className="h-11 w-11 rounded-xl bg-emerald-600 text-white flex items-center justify-center shadow-xs shrink-0">
                    <RiEqualizerLine className="h-5 w-5" />
                  </div>
                  <div>
                    <div className="text-[10px] font-semibold uppercase tracking-wider text-emerald-700 dark:text-emerald-400">
                      {studioDest.eyebrow}
                    </div>
                    <h2 className="font-display text-xl font-semibold text-foreground">
                      {studioDest.title}
                    </h2>
                  </div>
                </div>
                <kbd className="hidden sm:inline-flex h-6 w-6 items-center justify-center rounded-md border border-border/80 bg-muted/60 text-[10px] font-mono text-muted-foreground">
                  2
                </kbd>
              </div>

              <p className="text-sm text-muted-foreground leading-relaxed">
                {studioDest.description}
              </p>

              {/* Tactile DAW Mini-Timeline Visual Motif */}
              <div className="rounded-xl border border-border/70 bg-background/80 p-3 space-y-2">
                <div className="flex items-center gap-2">
                  <span className="text-[9px] font-mono text-muted-foreground w-12">SPEECH</span>
                  <div className="flex-1 flex items-center gap-1 h-5">
                    <div className="h-full w-[42%] rounded bg-emerald-500/20 border border-emerald-500/40 flex items-center px-1 gap-0.5">
                      {[45, 80, 60, 95, 50, 75, 40, 85].map((h, i) => (
                        <span
                          key={i}
                          style={{ height: `${h}%` }}
                          className="flex-1 rounded-full bg-emerald-500/70"
                        />
                      ))}
                    </div>
                    <div className="h-3 w-2.5 rounded-xs bg-amber-500/40" />
                    <div className="h-full flex-1 rounded bg-emerald-500/20 border border-emerald-500/40 flex items-center px-1 gap-0.5">
                      {[60, 90, 55, 70, 85, 40, 65].map((h, i) => (
                        <span
                          key={i}
                          style={{ height: `${h}%` }}
                          className="flex-1 rounded-full bg-emerald-500/70"
                        />
                      ))}
                    </div>
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <span className="text-[9px] font-mono text-muted-foreground w-12">ATMOS</span>
                  <div className="flex-1 h-2.5 rounded bg-sky-500/20 border border-sky-500/35" />
                </div>
              </div>
            </div>

            <div className="flex items-center justify-between gap-2 pt-4 border-t border-border/60">
              <div className="flex items-center gap-1.5 flex-wrap">
                {studioDest.highlights.map((h) => (
                  <span
                    key={h}
                    className="px-2 py-0.5 rounded-md bg-emerald-500/10 text-[10px] font-medium text-emerald-700 dark:text-emerald-400"
                  >
                    {h}
                  </span>
                ))}
              </div>
              <span className="inline-flex items-center gap-1 text-xs font-semibold text-emerald-700 dark:text-emerald-400 shrink-0">
                <span>Launch Studio</span>
                <RiArrowRightUpLine className="h-4 w-4 transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5" />
              </span>
            </div>
          </Link>

          {/* Row 2: Destination 3 (Arena 6 cols) + Extensible Utility Dock (6 cols) */}
          <Link
            to="/arena"
            className="lg:col-span-6 group relative rounded-2xl border border-amber-500/25 bg-card/85 backdrop-blur-md p-6 flex flex-col justify-between gap-5 transition-all duration-200 hover:border-amber-500/65 hover:shadow-lg"
          >
            <div className="space-y-3.5">
              <div className="flex items-start justify-between gap-3">
                <div className="flex items-center gap-3">
                  <div className="h-10 w-10 rounded-xl bg-amber-500 text-white flex items-center justify-center shadow-xs shrink-0">
                    <RiSparklingLine className="h-5 w-5" />
                  </div>
                  <div>
                    <div className="text-[10px] font-semibold uppercase tracking-wider text-amber-700 dark:text-amber-400">
                      {arenaDest.eyebrow}
                    </div>
                    <h2 className="font-display text-lg font-semibold text-foreground">
                      {arenaDest.title}
                    </h2>
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  {leaderboard && leaderboard.total_sessions > 0 && (
                    <span className="text-[10px] font-mono text-muted-foreground tabular-nums">
                      {leaderboard.total_sessions} runs · {leaderboard.total_votes} votes
                    </span>
                  )}
                  <kbd className="hidden sm:inline-flex h-6 w-6 items-center justify-center rounded-md border border-border/80 bg-muted/60 text-[10px] font-mono text-muted-foreground">
                    3
                  </kbd>
                </div>
              </div>

              <p className="text-xs sm:text-sm text-muted-foreground leading-relaxed">
                {arenaDest.description}
              </p>
            </div>

            <div className="flex items-center justify-between gap-2 pt-3.5 border-t border-border/60">
              <div className="flex items-center gap-1.5 flex-wrap">
                {arenaDest.highlights.map((h) => (
                  <span
                    key={h}
                    className="px-2 py-0.5 rounded-md bg-amber-500/10 text-[10px] font-medium text-amber-700 dark:text-amber-400"
                  >
                    {h}
                  </span>
                ))}
              </div>
              <span className="inline-flex items-center gap-1 text-xs font-semibold text-amber-700 dark:text-amber-400 shrink-0">
                <span>Enter Arena</span>
                <RiArrowRightUpLine className="h-4 w-4 transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5" />
              </span>
            </div>
          </Link>

          {/* Extensible Infrastructure & Future Workspaces Dock */}
          <div className="lg:col-span-6 grid grid-cols-1 sm:grid-cols-2 gap-4">
            {utilityDests.map((dest) => {
              const Icon = dest.icon;
              return (
                <Link
                  key={dest.id}
                  to={dest.to}
                  className="group rounded-2xl border border-border/80 bg-card/80 backdrop-blur-md p-5 flex flex-col justify-between gap-4 transition-all duration-200 hover:border-foreground/30 hover:shadow-md"
                >
                  <div className="space-y-2.5">
                    <div className="flex items-center justify-between">
                      <div
                        className={cn(
                          "h-9 w-9 rounded-lg flex items-center justify-center",
                          dest.accent === "sky"
                            ? "bg-sky-500/15 text-sky-700 dark:text-sky-400"
                            : "bg-muted text-foreground",
                        )}
                      >
                        <Icon className="h-4.5 w-4.5" />
                      </div>
                      <RiArrowRightUpLine className="h-4 w-4 text-muted-foreground transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5 group-hover:text-foreground" />
                    </div>
                    <div>
                      <div className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
                        {dest.eyebrow}
                      </div>
                      <h3 className="font-display text-base font-semibold text-foreground mt-0.5">
                        {dest.title}
                      </h3>
                      <p className="text-xs text-muted-foreground mt-1 leading-relaxed">
                        {dest.description}
                      </p>
                    </div>
                  </div>

                  <div className="flex items-center gap-1.5">
                    {dest.highlights.map((h) => (
                      <span
                        key={h}
                        className="px-2 py-0.5 rounded-md bg-muted/70 text-[10px] font-medium text-muted-foreground"
                      >
                        {h}
                      </span>
                    ))}
                  </div>
                </Link>
              );
            })}
          </div>
        </div>
      </main>
    </div>
  );
}
