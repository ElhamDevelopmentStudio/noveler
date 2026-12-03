import { useEffect } from "react";
import { Link, useNavigate } from "react-router-dom";
import useSWR from "swr";
import { RiAddLine, RiArrowRightUpLine } from "@remixicon/react";
import { BrandLogo } from "@/components/brand-logo";
import { NavbarUserMenu } from "@/components/navbar-user-menu";
import { ThemeToggle } from "@/components/theme-toggle";
import { useAuth } from "@/context/auth-context";
import { getProjects } from "@/services/projects";
import { LAUNCHER_DESTINATIONS } from "./components/launcher-destinations";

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
  const recentProjects = (projectsPage?.items || []).slice(0, 3);
  const firstProject = recentProjects[0];

  // Silent keyboard shortcuts: 1, 2, 3... matching LAUNCHER_DESTINATIONS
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
      const match = LAUNCHER_DESTINATIONS.find((d) => d.shortcut === e.key);
      if (!match) return;
      if (match.id === "studio" && firstProject) {
        navigate(`/studio/${firstProject.id}`);
      } else {
        navigate(match.to);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [navigate, firstProject]);

  const firstName = user?.name?.split(" ")[0] || "there";

  return (
    <div className="min-h-screen relative flex flex-col bg-[#0b0a09] text-white selection:bg-white/20 overflow-hidden">
      {/* Bespoke Architectural Frosted-Glass Wallpaper */}
      <div
        aria-hidden="true"
        className="fixed inset-0 z-0 bg-cover bg-center bg-no-repeat scale-[1.01]"
        style={{ backgroundImage: "url('/launcher-bg.jpg')" }}
      />
      {/* Subtle depth scrim for effortless contrast */}
      <div
        aria-hidden="true"
        className="fixed inset-0 z-0 bg-gradient-to-b from-black/25 via-black/35 to-black/75"
      />

      {/* Minimal Floating Header */}
      <header className="relative z-20 h-16 px-6 sm:px-10 flex items-center justify-between">
        <Link
          to="/"
          className="inline-flex items-center text-white/90 hover:text-white transition-opacity"
          title="Novelova"
        >
          <BrandLogo className="h-6 w-auto" />
        </Link>

        <div className="flex items-center gap-2.5">
          <ThemeToggle />
          <NavbarUserMenu />
        </div>
      </header>

      {/* Centered, Calm Launcher Stage */}
      <main className="relative z-10 flex-1 w-full max-w-4xl mx-auto px-6 sm:px-10 pb-16 flex flex-col justify-center">
        <div className="space-y-10">
          {/* Quiet Greeting */}
          <div className="space-y-2">
            <h1 className="font-display text-3xl sm:text-5xl font-medium tracking-tight text-white/95">
              {getGreeting()}, {firstName}.
            </h1>
            <p className="text-sm sm:text-base text-white/50 font-normal">
              Where would you like to start?
            </p>
          </div>

          {/* Clean, Extensible Destination Tiles */}
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
            {LAUNCHER_DESTINATIONS.map((dest) => {
              const Icon = dest.icon;
              const href =
                dest.id === "studio" && firstProject ? `/studio/${firstProject.id}` : dest.to;

              return (
                <Link
                  key={dest.id}
                  to={href}
                  className="group relative rounded-2xl border border-white/[0.11] bg-white/[0.045] hover:bg-white/[0.085] hover:border-white/[0.24] backdrop-blur-xl p-6 min-h-[168px] flex flex-col justify-between transition-all duration-200 ease-out hover:-translate-y-0.5 shadow-[0_8px_32px_rgba(0,0,0,0.35)]"
                >
                  <div className="flex items-center justify-between">
                    <Icon className="h-5 w-5 text-white/75 group-hover:text-white transition-colors" />
                    <RiArrowRightUpLine className="h-4 w-4 text-white/30 group-hover:text-white/90 group-hover:translate-x-0.5 group-hover:-translate-y-0.5 transition-all" />
                  </div>

                  <div className="space-y-1 pt-8">
                    <div className="font-display text-lg font-medium tracking-tight text-white/95">
                      {dest.title}
                    </div>
                    <div className="text-xs text-white/45 group-hover:text-white/65 transition-colors leading-relaxed">
                      {dest.subtitle}
                    </div>
                  </div>
                </Link>
              );
            })}
          </div>

          {/* Quiet Single-Line Recent Projects Strip */}
          {recentProjects.length > 0 && (
            <div className="flex items-center flex-wrap gap-x-5 gap-y-2 pt-2 text-xs text-white/45">
              <span className="text-white/30 uppercase tracking-widest text-[10px] font-medium">
                Recent
              </span>
              {recentProjects.map((proj) => (
                <Link
                  key={proj.id}
                  to={`/projects/${proj.id}`}
                  className="text-white/60 hover:text-white transition-colors truncate max-w-[210px]"
                >
                  {proj.title}
                </Link>
              ))}
              <Link
                to="/projects/new"
                className="inline-flex items-center gap-1 text-white/40 hover:text-white/85 transition-colors ml-auto"
              >
                <RiAddLine className="h-3.5 w-3.5" />
                <span>New project</span>
              </Link>
            </div>
          )}
        </div>
      </main>
    </div>
  );
}
