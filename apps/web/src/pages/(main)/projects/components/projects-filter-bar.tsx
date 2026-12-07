import { useState, useRef, useEffect } from "react";
import {
  RiArrowDownSLine,
  RiCloseLine,
  RiStarFill,
  RiStarLine,
} from "@remixicon/react";
import type { ProjectCounts } from "@novelova/shared-types";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { StarRating } from "@/components/ui/star-rating";
import { cn } from "@/lib/utils";

export type FilterStatus =
  | "all"
  | "ready_to_parse"
  | "parsed"
  | "tagged"
  | "in_production"
  | "review"
  | "complete";

export type RatingFilter =
  | { mode: "all" }
  | { mode: "single"; value: number } // 1..5, or 0 for unrated
  | { mode: "range"; min: number; max: number }; // 1..5

interface ProjectsFilterBarProps {
  currentStatus: FilterStatus;
  counts: ProjectCounts;
  onStatusChange: (status: FilterStatus) => void;
  ratingFilter: RatingFilter;
  onRatingFilterChange: (next: RatingFilter) => void;
  sortLabel: string;
  onSortChange: (
    sortBy: string,
    sortOrder: "asc" | "desc",
    label: string,
  ) => void;
}

const SORT_OPTIONS = [
  { label: "Last updated", sortBy: "updated_at", sortOrder: "desc" as const },
  {
    label: "Recently created",
    sortBy: "created_at",
    sortOrder: "desc" as const,
  },
  { label: "Highest rated", sortBy: "rating", sortOrder: "desc" as const },
  { label: "Lowest rated", sortBy: "rating", sortOrder: "asc" as const },
  { label: "Title (A-Z)", sortBy: "title", sortOrder: "asc" as const },
  { label: "Author (A-Z)", sortBy: "author", sortOrder: "asc" as const },
];

export function ProjectsFilterBar({
  currentStatus,
  counts,
  onStatusChange,
  ratingFilter,
  onRatingFilterChange,
  sortLabel,
  onSortChange,
}: ProjectsFilterBarProps) {
  const [isSortOpen, setIsSortOpen] = useState(false);
  const [isRatingOpen, setIsRatingOpen] = useState(false);
  const [pickerTab, setPickerTab] = useState<"single" | "range">(
    ratingFilter.mode === "range" ? "range" : "single",
  );
  const [draftMin, setDraftMin] = useState<number>(
    ratingFilter.mode === "range" ? ratingFilter.min : 2,
  );
  const [draftMax, setDraftMax] = useState<number>(
    ratingFilter.mode === "range" ? ratingFilter.max : 5,
  );
  const sortRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (ratingFilter.mode === "range") {
      setPickerTab("range");
      setDraftMin(ratingFilter.min);
      setDraftMax(ratingFilter.max);
    } else if (ratingFilter.mode === "single") {
      setPickerTab("single");
    }
  }, [ratingFilter]);

  useEffect(() => {
    function handleClickOutside(event: MouseEvent) {
      if (sortRef.current && !sortRef.current.contains(event.target as Node)) {
        setIsSortOpen(false);
      }
    }
    document.addEventListener("mousedown", handleClickOutside);
    return () => document.removeEventListener("mousedown", handleClickOutside);
  }, []);

  const tabs: Array<{ id: FilterStatus; label: string; count: number }> = [
    { id: "all", label: "All projects", count: counts.all },
    { id: "ready_to_parse", label: "Ready to parse", count: counts.ready_to_parse },
    { id: "parsed", label: "Parsed", count: counts.parsed },
    { id: "tagged", label: "Tagged", count: counts.tagged },
    { id: "in_production", label: "In production", count: counts.in_production },
    { id: "review", label: "Needs review", count: counts.needs_review },
    { id: "complete", label: "Complete", count: counts.complete },
  ];

  const ratingLabel =
    ratingFilter.mode === "all"
      ? "Rating"
      : ratingFilter.mode === "single"
        ? ratingFilter.value === 0
          ? "Unrated"
          : `${ratingFilter.value}★`
        : `${ratingFilter.min}–${ratingFilter.max}★`;

  const hasRatingFilter = ratingFilter.mode !== "all";

  return (
    <div className="flex flex-wrap items-center justify-between gap-4 border-b border-border/80">
      {/* Left Filter Tabs (horizontally scrollable on small screens) */}
      <nav className="flex items-center gap-4 sm:gap-6 -mb-px overflow-x-auto max-w-full">
        {tabs.map((tab) => {
          const isActive = currentStatus === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              onClick={() => onStatusChange(tab.id)}
              className={`flex items-center gap-1.5 pb-3 text-sm transition-colors duration-150 cursor-pointer whitespace-nowrap shrink-0 ${
                isActive
                  ? "border-b-2 border-neutral-950 dark:border-white font-semibold text-neutral-950 dark:text-white"
                  : "border-b-2 border-transparent text-muted-foreground hover:text-foreground font-medium"
              }`}
            >
              <span>{tab.label}</span>
              <span
                className={`text-xs px-1.5 py-0.5 rounded-full tabular-nums ${
                  isActive
                    ? "bg-neutral-100 dark:bg-neutral-800 text-neutral-900 dark:text-neutral-100"
                    : "text-muted-foreground"
                }`}
              >
                {tab.count}
              </span>
            </button>
          );
        })}
      </nav>

      {/* Right Controls: Rating Filter + Sort dropdown */}
      <div className="flex items-center gap-3 pb-3 shrink-0">
        {/* Rating Filter Popover */}
        <Popover open={isRatingOpen} onOpenChange={setIsRatingOpen}>
          <div className="inline-flex items-center">
            <PopoverTrigger asChild>
              <button
                type="button"
                className={cn(
                  "flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-xs font-medium border transition-colors cursor-pointer select-none",
                  hasRatingFilter
                    ? "border-amber-400/50 bg-amber-400/10 text-amber-700 dark:text-amber-300"
                    : "border-border bg-card text-neutral-600 dark:text-neutral-300 hover:text-neutral-900 dark:hover:text-neutral-100 hover:bg-secondary/50",
                )}
              >
                {hasRatingFilter ? (
                  <RiStarFill className="h-3.5 w-3.5 text-amber-400" />
                ) : (
                  <RiStarLine className="h-3.5 w-3.5 text-muted-foreground" />
                )}
                <span className="tabular-nums">{ratingLabel}</span>
                <RiArrowDownSLine className="h-3.5 w-3.5 opacity-70" />
              </button>
            </PopoverTrigger>
            {hasRatingFilter && (
              <button
                type="button"
                onClick={() => onRatingFilterChange({ mode: "all" })}
                aria-label="Clear rating filter"
                className="ml-1 p-1 rounded-md text-muted-foreground hover:text-foreground hover:bg-secondary/60 transition-colors cursor-pointer"
              >
                <RiCloseLine className="h-3.5 w-3.5" />
              </button>
            )}
          </div>

          <PopoverContent
            align="end"
            className="w-72 p-3 rounded-2xl border border-border bg-card shadow-xl space-y-3"
          >
            {/* Mode Switcher: Single vs Range */}
            <div className="grid grid-cols-2 p-0.5 rounded-lg bg-secondary/70 text-xs font-medium">
              <button
                type="button"
                onClick={() => setPickerTab("single")}
                className={cn(
                  "py-1.5 rounded-md transition-colors cursor-pointer",
                  pickerTab === "single"
                    ? "bg-card text-foreground shadow-2xs font-semibold"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                Single star
              </button>
              <button
                type="button"
                onClick={() => setPickerTab("range")}
                className={cn(
                  "py-1.5 rounded-md transition-colors cursor-pointer",
                  pickerTab === "range"
                    ? "bg-card text-foreground shadow-2xs font-semibold"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                Star range
              </button>
            </div>

            {pickerTab === "single" ? (
              <div className="space-y-2.5">
                <div className="flex items-center justify-between">
                  <span className="text-xs text-muted-foreground">
                    Exact rating
                  </span>
                  <StarRating
                    value={
                      ratingFilter.mode === "single" && ratingFilter.value > 0
                        ? ratingFilter.value
                        : 0
                    }
                    onValueChange={(val) => {
                      if (val === 0) {
                        onRatingFilterChange({ mode: "all" });
                      } else {
                        onRatingFilterChange({ mode: "single", value: val });
                      }
                      setIsRatingOpen(false);
                    }}
                    allowClear
                    size={18}
                    aria-label="Filter by exact star rating"
                  />
                </div>

                <div className="flex flex-wrap gap-1.5 pt-1 border-t border-border/60">
                  {[5, 4, 3, 2, 1].map((star) => {
                    const active =
                      ratingFilter.mode === "single" &&
                      ratingFilter.value === star;
                    return (
                      <button
                        key={star}
                        type="button"
                        onClick={() => {
                          onRatingFilterChange(
                            active
                              ? { mode: "all" }
                              : { mode: "single", value: star },
                          );
                          setIsRatingOpen(false);
                        }}
                        className={cn(
                          "px-2.5 py-1 rounded-lg text-xs font-medium border transition-colors cursor-pointer tabular-nums",
                          active
                            ? "border-amber-400/60 bg-amber-400/15 text-amber-700 dark:text-amber-300"
                            : "border-border bg-background hover:bg-secondary text-foreground",
                        )}
                      >
                        {star}★
                      </button>
                    );
                  })}
                  <button
                    type="button"
                    onClick={() => {
                      const active =
                        ratingFilter.mode === "single" &&
                        ratingFilter.value === 0;
                      onRatingFilterChange(
                        active
                          ? { mode: "all" }
                          : { mode: "single", value: 0 },
                      );
                      setIsRatingOpen(false);
                    }}
                    className={cn(
                      "px-2.5 py-1 rounded-lg text-xs font-medium border transition-colors cursor-pointer",
                      ratingFilter.mode === "single" && ratingFilter.value === 0
                        ? "border-primary bg-primary/10 text-foreground"
                        : "border-border bg-background hover:bg-secondary text-muted-foreground",
                    )}
                  >
                    Unrated
                  </button>
                </div>
              </div>
            ) : (
              <div className="space-y-3">
                <div className="space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="text-xs text-muted-foreground">
                      From ({draftMin}★)
                    </span>
                    <StarRating
                      value={draftMin}
                      onValueChange={(val) => {
                        setDraftMin(val);
                        if (val > draftMax) setDraftMax(val);
                      }}
                      size={16}
                      aria-label="Minimum star rating"
                    />
                  </div>
                  <div className="flex items-center justify-between">
                    <span className="text-xs text-muted-foreground">
                      To ({draftMax}★)
                    </span>
                    <StarRating
                      value={draftMax}
                      onValueChange={(val) => {
                        setDraftMax(val);
                        if (val < draftMin) setDraftMin(val);
                      }}
                      size={16}
                      aria-label="Maximum star rating"
                    />
                  </div>
                </div>

                <div className="flex items-center justify-between pt-2 border-t border-border/60">
                  <button
                    type="button"
                    onClick={() => {
                      onRatingFilterChange({ mode: "all" });
                      setIsRatingOpen(false);
                    }}
                    className="text-xs text-muted-foreground hover:text-foreground transition-colors cursor-pointer"
                  >
                    Reset
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      const lo = Math.min(draftMin, draftMax);
                      const hi = Math.max(draftMin, draftMax);
                      onRatingFilterChange({ mode: "range", min: lo, max: hi });
                      setIsRatingOpen(false);
                    }}
                    className="px-3 py-1 rounded-lg bg-primary text-primary-foreground text-xs font-medium hover:opacity-90 transition-opacity cursor-pointer tabular-nums"
                  >
                    Apply {Math.min(draftMin, draftMax)}–
                    {Math.max(draftMin, draftMax)}★
                  </button>
                </div>
              </div>
            )}
          </PopoverContent>
        </Popover>

        {/* Sort dropdown */}
        <div className="relative" ref={sortRef}>
          <button
            type="button"
            onClick={() => setIsSortOpen(!isSortOpen)}
            className="flex items-center gap-1 text-sm font-medium text-neutral-600 dark:text-neutral-300 hover:text-neutral-900 dark:hover:text-neutral-100 transition-colors cursor-pointer select-none"
          >
            <span>{sortLabel}</span>
            <RiArrowDownSLine className="h-4 w-4 text-neutral-500 dark:text-neutral-400" />
          </button>

          {isSortOpen && (
            <div className="absolute right-0 top-full mt-1 w-44 rounded-xl border border-neutral-200 dark:border-neutral-800 bg-white dark:bg-neutral-900 shadow-lg py-1 z-30">
              {SORT_OPTIONS.map((opt) => (
                <button
                  key={opt.label}
                  type="button"
                  onClick={() => {
                    onSortChange(opt.sortBy, opt.sortOrder, opt.label);
                    setIsSortOpen(false);
                  }}
                  className={`w-full text-left px-3.5 py-2 text-xs font-medium hover:bg-neutral-50 dark:hover:bg-neutral-800 transition-colors cursor-pointer ${
                    sortLabel === opt.label
                      ? "text-neutral-900 dark:text-neutral-100 font-semibold bg-neutral-50/50 dark:bg-neutral-800/50"
                      : "text-neutral-600 dark:text-neutral-300"
                  }`}
                >
                  {opt.label}
                </button>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
