import { useState } from "react";
import useSWR from "swr";
import {
  RiAddLine,
  RiBookOpenLine,
  RiDeleteBinLine,
  RiDownload2Line,
  RiLinkM,
  RiLoader4Line,
} from "@remixicon/react";
import { toast } from "sonner";
import { getProjects } from "@/services/projects";
import {
  attachGlossaryToProject,
  createGlossary,
  deleteGlossary,
  deleteGlossaryEntry,
  downloadGlossaryPls,
  listGlossaries,
  type PronunciationGlossary,
} from "@/services/pronunciation-lab";

export function GlossariesPanel() {
  const { data: glossaries = [], mutate } = useSWR("pronunciation-glossaries-list", listGlossaries);
  const { data: projectsPage } = useSWR("pronunciation-audit-projects", () => getProjects());
  const projects = projectsPage?.items || [];

  const [newName, setNewName] = useState("");
  const [newGenre, setNewGenre] = useState("Fantasy");
  const [seedStarter, setSeedStarter] = useState(false);
  const [creating, setCreating] = useState(false);

  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [attachProjectId, setAttachProjectId] = useState<string>("");
  const [attaching, setAttaching] = useState(false);

  const activeGlossary: PronunciationGlossary | undefined =
    glossaries.find((g) => g.id === selectedId) || glossaries[0];

  const handleCreate = async () => {
    if (!newName.trim()) {
      toast.error("Enter a glossary name.");
      return;
    }
    setCreating(true);
    try {
      const created = await createGlossary({
        name: newName.trim(),
        genre_tag: newGenre.trim() || undefined,
        seed_starter_pack: seedStarter,
      });
      setNewName("");
      setSeedStarter(false);
      setSelectedId(created.id);
      await mutate();
      toast.success(`Created glossary "${created.name}"`);
    } catch {
      toast.error("Failed to create glossary.");
    } finally {
      setCreating(false);
    }
  };

  const handleDeleteGlossary = async (g: PronunciationGlossary) => {
    try {
      await deleteGlossary(g.id);
      if (selectedId === g.id) setSelectedId(null);
      await mutate();
      toast.success("Glossary deleted.");
    } catch {
      toast.error("Failed to delete glossary.");
    }
  };

  const handleDeleteEntry = async (glossaryId: string, entryId: string) => {
    try {
      await deleteGlossaryEntry(glossaryId, entryId);
      await mutate();
      toast.success("Entry removed.");
    } catch {
      toast.error("Failed to remove entry.");
    }
  };

  const handleAttach = async () => {
    if (!activeGlossary || !attachProjectId) {
      toast.error("Pick a project to attach.");
      return;
    }
    setAttaching(true);
    try {
      const res = await attachGlossaryToProject(activeGlossary.id, attachProjectId, true);
      await mutate();
      toast.success(`Synced ${res.synced_rules_count} rules to project!`);
    } catch {
      toast.error("Failed to attach glossary.");
    } finally {
      setAttaching(false);
    }
  };

  const handleExportJson = (g: PronunciationGlossary) => {
    const blob = new Blob([JSON.stringify(g.entries, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${g.name.toLowerCase().replace(/[^a-z0-9]+/g, "-") || "glossary"}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="grid grid-cols-1 lg:grid-cols-[300px_1fr] gap-6">
      {/* Left: Glossary List + Create */}
      <div className="space-y-4">
        <div className="rounded-2xl border border-border/60 bg-card/50 p-4 space-y-3">
          <h3 className="text-xs font-medium text-foreground">New Reusable Glossary</h3>
          <input
            type="text"
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            placeholder="e.g. Shadow Slave Universe"
            className="w-full h-9 rounded-lg border border-border bg-background px-3 text-xs text-foreground"
          />
          <input
            type="text"
            value={newGenre}
            onChange={(e) => setNewGenre(e.target.value)}
            placeholder="Genre tag (Fantasy, LitRPG, Sci-Fi)"
            className="w-full h-9 rounded-lg border border-border bg-background px-3 text-xs text-foreground"
          />
          <label className="flex items-center gap-2 text-xs text-muted-foreground cursor-pointer">
            <input
              type="checkbox"
              checked={seedStarter}
              onChange={(e) => setSeedStarter(e.target.checked)}
              className="rounded border-border accent-primary"
            />
            Include 45+ Fiction Starter rules
          </label>
          <button
            type="button"
            disabled={creating}
            onClick={() => void handleCreate()}
            className="w-full h-9 rounded-lg bg-foreground text-background text-xs font-medium hover:opacity-90 disabled:opacity-40 inline-flex items-center justify-center gap-1.5 cursor-pointer"
          >
            {creating ? (
              <RiLoader4Line className="size-3.5 animate-spin" />
            ) : (
              <RiAddLine className="size-3.5" />
            )}
            Create Glossary
          </button>
        </div>

        <div className="space-y-1.5">
          {glossaries.map((g) => {
            const active = activeGlossary?.id === g.id;
            return (
              <div
                key={g.id}
                onClick={() => setSelectedId(g.id)}
                className={`rounded-xl border px-3.5 py-2.5 flex items-center justify-between cursor-pointer transition-colors ${
                  active
                    ? "border-primary/50 bg-primary/10"
                    : "border-border/50 bg-card/40 hover:bg-muted/40"
                }`}
              >
                <div className="min-w-0">
                  <div className="text-xs font-medium text-foreground truncate">{g.name}</div>
                  <div className="text-[11px] text-muted-foreground">
                    {g.entries_count} entries
                    {g.genre_tag ? ` · ${g.genre_tag}` : ""}
                  </div>
                </div>
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    void handleDeleteGlossary(g);
                  }}
                  className="p-1 text-muted-foreground hover:text-destructive cursor-pointer"
                  title="Delete glossary"
                >
                  <RiDeleteBinLine className="size-3.5" />
                </button>
              </div>
            );
          })}
        </div>
      </div>

      {/* Right: Selected Glossary Details */}
      {!activeGlossary ? (
        <div className="rounded-2xl border border-border/60 bg-card/40 py-20 text-center space-y-2">
          <RiBookOpenLine className="size-6 mx-auto text-muted-foreground/50" />
          <p className="text-sm font-medium text-foreground">No glossaries yet</p>
          <p className="text-xs text-muted-foreground">
            Create a reusable glossary on the left or save approved fixes from a Novel Audit.
          </p>
        </div>
      ) : (
        <div className="rounded-2xl border border-border/60 bg-card/50 p-5 space-y-5">
          <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border/50 pb-4">
            <div className="space-y-0.5">
              <h3 className="font-display text-lg font-medium text-foreground">
                {activeGlossary.name}
              </h3>
              <p className="text-xs text-muted-foreground">
                {activeGlossary.entries_count} entries · Attached to{" "}
                {activeGlossary.attached_project_ids.length} project(s)
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => void downloadGlossaryPls(activeGlossary.id, activeGlossary.name)}
                className="h-8 px-3 rounded-lg border border-border text-xs hover:bg-muted inline-flex items-center gap-1.5 cursor-pointer"
              >
                <RiDownload2Line className="size-3.5" />
                Export .PLS
              </button>
              <button
                type="button"
                onClick={() => handleExportJson(activeGlossary)}
                className="h-8 px-3 rounded-lg border border-border text-xs hover:bg-muted inline-flex items-center gap-1.5 cursor-pointer"
              >
                <RiDownload2Line className="size-3.5" />
                JSON
              </button>
            </div>
          </div>

          {/* Attach & Sync to Project */}
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={attachProjectId}
              onChange={(e) => setAttachProjectId(e.target.value)}
              className="flex-1 min-w-[200px] h-9 rounded-lg border border-border bg-background px-3 text-xs text-foreground"
            >
              <option value="">Select a project to attach &amp; sync…</option>
              {projects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.title}
                </option>
              ))}
            </select>
            <button
              type="button"
              disabled={!attachProjectId || attaching}
              onClick={() => void handleAttach()}
              className="h-9 px-3.5 rounded-lg bg-foreground text-background text-xs font-medium hover:opacity-90 disabled:opacity-40 inline-flex items-center gap-1.5 cursor-pointer"
            >
              <RiLinkM className="size-3.5" />
              Attach &amp; Sync
            </button>
          </div>

          {/* Entries Table */}
          {activeGlossary.entries.length === 0 ? (
            <p className="py-10 text-center text-xs text-muted-foreground">
              This glossary is empty. Save rules from the Phoneme Sandbox or a Novel Audit.
            </p>
          ) : (
            <div className="divide-y divide-border/40">
              {activeGlossary.entries.map((entry) => (
                <div
                  key={entry.id}
                  className="py-2.5 flex items-center justify-between gap-3 text-xs"
                >
                  <div className="min-w-0 flex items-center gap-2 flex-wrap">
                    <span className="font-medium text-foreground">{entry.phrase}</span>
                    <span className="text-muted-foreground">→</span>
                    <span className="font-medium text-primary">{entry.replacement}</span>
                    {entry.ipa_value && (
                      <span className="font-mono text-[11px] text-muted-foreground">
                        {entry.ipa_value}
                      </span>
                    )}
                    <span className="text-[10px] uppercase px-1.5 py-0.5 rounded bg-muted text-muted-foreground">
                      {entry.override_type}
                    </span>
                  </div>
                  <button
                    type="button"
                    onClick={() => void handleDeleteEntry(activeGlossary.id, entry.id)}
                    className="p-1 text-muted-foreground hover:text-destructive cursor-pointer shrink-0"
                  >
                    <RiDeleteBinLine className="size-3.5" />
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
