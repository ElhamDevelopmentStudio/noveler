import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import {
  RiAddLine,
  RiArrowRightUpLine,
  RiBookOpenLine,
  RiSearchLine,
} from "@remixicon/react";
import type { Project } from "@novelova/shared-types";
import { AppHeader } from "@/components/app-header";

interface StudioProjectPickerProps {
  projects: Project[];
}

export function StudioProjectPicker({ projects }: StudioProjectPickerProps) {
  const [query, setQuery] = useState("");

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return projects;
    return projects.filter(
      (p) =>
        p.title.toLowerCase().includes(q) ||
        (p.author || "").toLowerCase().includes(q) ||
        (p.genre || "").toLowerCase().includes(q),
    );
  }, [projects, query]);

  return (
    <div className="min-h-screen bg-background text-foreground flex flex-col">
      <AppHeader
        breadcrumbs={[{ label: "Studio" }]}
        actions={
          <Link
            to="/projects/new"
            className="inline-flex items-center gap-1.5 h-8 px-3 rounded-lg border border-border/80 text-xs font-medium text-muted-foreground hover:text-foreground hover:bg-muted transition-colors"
          >
            <RiAddLine className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">New Project</span>
          </Link>
        }
      />

      <main className="flex-1 w-full max-w-4xl mx-auto px-6 sm:px-8 py-12 sm:py-16 space-y-8">
        <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-4">
          <div className="space-y-1.5">
            <h1 className="font-display text-2xl sm:text-3xl font-medium tracking-tight text-foreground">
              Open a project in Studio
            </h1>
            <p className="text-sm text-muted-foreground">
              Choose which audiobook project you want to edit and mix.
            </p>
          </div>

          {projects.length > 3 && (
            <div className="relative w-full sm:w-64 shrink-0">
              <RiSearchLine className="h-4 w-4 text-muted-foreground absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                type="text"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Filter projects..."
                className="w-full h-9 rounded-lg border border-border/80 bg-card pl-9 pr-3 text-xs text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-ring"
              />
            </div>
          )}
        </div>

        {projects.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-border/80 bg-card/50 p-12 text-center space-y-3">
            <RiBookOpenLine className="h-6 w-6 text-muted-foreground mx-auto" />
            <div className="space-y-1">
              <div className="text-sm font-medium text-foreground">No projects yet</div>
              <p className="text-xs text-muted-foreground">
                Create a project and synthesize chapters first, then open it in Studio.
              </p>
            </div>
            <Link
              to="/projects/new"
              className="inline-flex items-center gap-1.5 h-8 px-3.5 rounded-lg bg-foreground text-background text-xs font-medium hover:opacity-90 transition-opacity"
            >
              <RiAddLine className="h-3.5 w-3.5" />
              <span>Create Project</span>
            </Link>
          </div>
        ) : filtered.length === 0 ? (
          <div className="rounded-2xl border border-border/70 bg-card/40 p-10 text-center text-xs text-muted-foreground">
            No projects match "{query}".
          </div>
        ) : (
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5">
            {filtered.map((p) => (
              <Link
                key={p.id}
                to={`/studio/${p.id}`}
                className="group rounded-2xl border border-border/80 bg-card hover:border-foreground/25 hover:bg-card/90 p-4 flex items-center gap-4 transition-all duration-150 hover:-translate-y-0.5 shadow-2xs"
              >
                {p.thumbnail_url ? (
                  <img
                    src={p.thumbnail_url}
                    alt={p.title}
                    className="h-14 w-11 rounded-lg object-cover border border-border/60 shrink-0 bg-muted"
                  />
                ) : (
                  <div className="h-14 w-11 rounded-lg border border-border/60 bg-muted/60 flex items-center justify-center text-muted-foreground shrink-0">
                    <RiBookOpenLine className="h-4.5 w-4.5" />
                  </div>
                )}

                <div className="min-w-0 flex-1 space-y-1">
                  <div className="text-sm font-medium text-foreground truncate group-hover:text-foreground">
                    {p.title}
                  </div>
                  <div className="text-xs text-muted-foreground truncate">
                    {[p.author, p.genre, p.status_label || p.status].filter(Boolean).join(" · ")}
                  </div>
                </div>

                <RiArrowRightUpLine className="h-4 w-4 text-muted-foreground/50 group-hover:text-foreground group-hover:translate-x-0.5 group-hover:-translate-y-0.5 transition-all shrink-0" />
              </Link>
            ))}
          </div>
        )}
      </main>
    </div>
  );
}
