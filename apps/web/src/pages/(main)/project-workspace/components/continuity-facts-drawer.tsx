import { useState } from "react";
import useSWR from "swr";
import { RiBookReadLine, RiLoader4Line } from "@remixicon/react";
import type { ContinuityFactListResponse } from "@novelova/shared-types";
import { listContinuityFacts } from "@/services/continuity";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
} from "@/components/ui/dialog";
import { Badge } from "@/components/ui/badge";
import { ScrollFade } from "@/components/ui/scroll-fade";

interface ContinuityFactsDrawerProps {
  projectId: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

const FACT_TYPES = [
  { id: "all", label: "All Facts" },
  { id: "relationship", label: "Relationships" },
  { id: "gender", label: "Gender" },
  { id: "alias", label: "Aliases" },
  { id: "status", label: "Status" },
];

export function ContinuityFactsDrawer({
  projectId,
  open,
  onOpenChange,
}: ContinuityFactsDrawerProps) {
  const [factType, setFactType] = useState("all");

  const { data, isLoading } = useSWR<ContinuityFactListResponse>(
    open ? `/projects/${projectId}/continuity/facts?fact_type=${factType}` : null,
    () =>
      listContinuityFacts(projectId, {
        fact_type: factType === "all" ? undefined : factType,
        limit: 200,
      }),
  );

  const facts = data?.items || [];

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-3xl max-h-[82vh] flex flex-col p-0 gap-0 overflow-hidden">
        <DialogHeader className="px-6 py-4 border-b border-border">
          <div className="flex items-center gap-2.5">
            <div className="p-2 rounded-lg bg-secondary text-foreground">
              <RiBookReadLine className="h-4 w-4" />
            </div>
            <div>
              <DialogTitle className="text-base">
                Continuity Fact Ledger
              </DialogTitle>
              <DialogDescription className="text-xs">
                Extracted cross-chapter character identities, gender cues, and
                relationships ({data?.total ?? 0} total).
              </DialogDescription>
            </div>
          </div>

          <div className="flex flex-wrap gap-1.5 pt-3">
            {FACT_TYPES.map((ft) => (
              <button
                key={ft.id}
                type="button"
                onClick={() => setFactType(ft.id)}
                className={`px-2.5 py-1 rounded-full text-xs font-medium transition-colors cursor-pointer ${
                  factType === ft.id
                    ? "bg-foreground text-background"
                    : "bg-secondary text-muted-foreground hover:text-foreground"
                }`}
              >
                {ft.label}
              </button>
            ))}
          </div>
        </DialogHeader>

        <ScrollFade className="flex-1 min-h-0 px-6 py-4">
          {isLoading ? (
            <div className="py-12 flex items-center justify-center gap-2 text-xs text-muted-foreground">
              <RiLoader4Line className="h-4 w-4 animate-spin" />
              <span>Loading fact ledger...</span>
            </div>
          ) : facts.length === 0 ? (
            <div className="py-12 text-center space-y-1.5">
              <p className="text-sm font-medium text-foreground">
                No continuity facts extracted yet
              </p>
              <p className="text-xs text-muted-foreground max-w-md mx-auto">
                Run a <strong>Deep Relationship Audit</strong> or enable{" "}
                <em>Extract Continuity Facts on Tagging</em> in Project Settings
                to populate the fact ledger.
              </p>
            </div>
          ) : (
            <div className="space-y-2">
              {facts.map((fact) => (
                <div
                  key={fact.id}
                  className="rounded-lg border border-border/80 bg-card p-3 flex flex-col gap-1"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-1.5 text-xs">
                      <span className="font-semibold text-foreground">
                        {fact.subject_name}
                      </span>
                      <Badge variant="secondary" className="text-[10px] font-mono">
                        {fact.predicate}
                      </Badge>
                      <span className="font-medium text-foreground">
                        {fact.object_value}
                      </span>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <Badge variant="outline" className="text-[10px] tabular-nums">
                        Ch. {fact.chapter_number}
                      </Badge>
                      <span className="text-[10px] text-muted-foreground">
                        {Math.round(fact.confidence * 100)}%
                      </span>
                    </div>
                  </div>
                  {fact.evidence_quote && (
                    <p className="text-[11px] text-muted-foreground italic leading-relaxed">
                      &ldquo;{fact.evidence_quote}&rdquo;
                    </p>
                  )}
                </div>
              ))}
            </div>
          )}
        </ScrollFade>
      </DialogContent>
    </Dialog>
  );
}
