import type { ComponentType } from "react";
import {
  RiBookOpenLine,
  RiCpuLine,
  RiEqualizerLine,
  RiServerLine,
  RiSparklingLine,
} from "@remixicon/react";

export interface LauncherDestination {
  id: string;
  title: string;
  eyebrow: string;
  description: string;
  to: string;
  shortcut?: string;
  accent: "emerald" | "amber" | "sky" | "stone";
  tier: "primary" | "utility";
  icon: ComponentType<{ className?: string }>;
  highlights: string[];
}

/**
 * Extensible Workspace Launcher Registry.
 * Add new workspaces or studio tools here to surface them automatically on the Launcher Hub.
 */
export const LAUNCHER_DESTINATIONS: LauncherDestination[] = [
  {
    id: "projects",
    title: "Projects",
    eyebrow: "Manuscript & Production",
    description:
      "Import manuscripts, cast character voices, direct chapter pacing, tag emotions & Foley, and dispatch Colab synthesis.",
    to: "/projects",
    shortcut: "1",
    accent: "stone",
    tier: "primary",
    icon: RiBookOpenLine,
    highlights: ["Manuscript Parser", "Cast & Voices", "Colab Batching"],
  },
  {
    id: "studio",
    title: "Audio Studio",
    eyebrow: "Multi-Track DAW",
    description:
      "Inspect join seams, cut breaths with 4ms micro-crossfades, mix Speech + Foley + Atmosphere live in Tone.js, and audit quality.",
    to: "/studio",
    shortcut: "2",
    accent: "emerald",
    tier: "primary",
    icon: RiEqualizerLine,
    highlights: ["Inspect Join", "Non-Destructive Cut", "Live Mix & QA"],
  },
  {
    id: "arena",
    title: "Voice & Model Arena",
    eyebrow: "Blind A/B Lab",
    description:
      "Audition Qwen3-TTS, CosyVoice 3, IndexTTS 2.5, and Kokoro side-by-side on standardized 4-line genre packs before full chapters.",
    to: "/arena",
    shortcut: "3",
    accent: "amber",
    tier: "primary",
    icon: RiSparklingLine,
    highlights: ["Blind A/B Voting", "4-Line Genre Packs", "Win-Rate Leaderboard"],
  },
  {
    id: "local-compute",
    title: "Local Compute",
    eyebrow: "Hybrid audio.cpp",
    description: "Hardware VRAM guardrails, session drift guard, and SSE streaming auditions.",
    to: "/profile?tab=local-compute",
    accent: "sky",
    tier: "utility",
    icon: RiCpuLine,
    highlights: ["80% VRAM Guardrail"],
  },
  {
    id: "colab-pool",
    title: "Google Colab Pool",
    eyebrow: "Cloud GPUs",
    description: "Manage connected Colab accounts, GPU tiers, and multi-lane synthesis quota.",
    to: "/profile?tab=colab",
    accent: "stone",
    tier: "utility",
    icon: RiServerLine,
    highlights: ["T4 / L4 Workers"],
  },
];
