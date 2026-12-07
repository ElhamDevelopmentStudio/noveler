import { useState } from "react";
import { RiBookMarkedLine, RiMagicLine, RiVoiceprintLine } from "@remixicon/react";
import { AppHeader } from "@/components/app-header";
import type { AuditCandidateItem } from "@/services/pronunciation-lab";
import { GlossariesPanel } from "./components/glossaries-panel";
import { NovelAuditFlow } from "./components/novel-audit-flow";
import { PhonemeSandbox, type SandboxSeed } from "./components/phoneme-sandbox";

type LabTab = "audit" | "sandbox" | "glossaries";

export function PronunciationLabPage() {
  const [activeTab, setActiveTab] = useState<LabTab>("audit");
  const [sandboxSeed, setSandboxSeed] = useState<SandboxSeed | null>(null);

  const handleOpenInSandbox = (item: AuditCandidateItem) => {
    setSandboxSeed({
      sentence: item.example_sentence || `${item.phrase} appeared in the story.`,
      phrase: item.phrase,
      replacement: item.replacement,
      ipa: item.ipa,
    });
    setActiveTab("sandbox");
  };

  return (
    <div className="min-h-screen bg-background text-foreground flex flex-col">
      <AppHeader breadcrumbs={[{ label: "Pronunciation Lab" }]} />

      <main className="flex-1 w-full max-w-5xl mx-auto px-6 sm:px-10 pt-8 pb-20 space-y-8">
        {/* Header + Calm Mode Switcher */}
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div className="space-y-1">
            <h1 className="font-display text-2xl font-medium tracking-tight text-foreground">
              Pronunciation Lab
            </h1>
            <p className="text-xs text-muted-foreground">
              Scan entire novels for tricky names, approve fixes with instant Before / After audio,
              and build reusable glossaries.
            </p>
          </div>

          <div className="inline-flex rounded-xl border border-border bg-muted/40 p-1">
            <button
              type="button"
              onClick={() => setActiveTab("audit")}
              className={`px-3.5 py-1.5 rounded-lg text-xs font-medium inline-flex items-center gap-1.5 transition-colors cursor-pointer ${
                activeTab === "audit"
                  ? "bg-background text-foreground shadow-xs"
                  : "text-muted-foreground hover:text-foreground"
              }`}
            >
              <RiMagicLine className="size-3.5" />
              Audit a Novel
            </button>
            <button
              type="button"
              onClick={() => setActiveTab("sandbox")}
              className={`px-3.5 py-1.5 rounded-lg text-xs font-medium inline-flex items-center gap-1.5 transition-colors cursor-pointer ${
                activeTab === "sandbox"
                  ? "bg-background text-foreground shadow-xs"
                  : "text-muted-foreground hover:text-foreground"
              }`}
            >
              <RiVoiceprintLine className="size-3.5" />
              Phoneme Sandbox
            </button>
            <button
              type="button"
              onClick={() => setActiveTab("glossaries")}
              className={`px-3.5 py-1.5 rounded-lg text-xs font-medium inline-flex items-center gap-1.5 transition-colors cursor-pointer ${
                activeTab === "glossaries"
                  ? "bg-background text-foreground shadow-xs"
                  : "text-muted-foreground hover:text-foreground"
              }`}
            >
              <RiBookMarkedLine className="size-3.5" />
              Glossaries
            </button>
          </div>
        </div>

        {/* Active Tab View */}
        {activeTab === "audit" && <NovelAuditFlow onOpenInSandbox={handleOpenInSandbox} />}
        {activeTab === "sandbox" && <PhonemeSandbox seed={sandboxSeed} />}
        {activeTab === "glossaries" && <GlossariesPanel />}
      </main>
    </div>
  );
}
