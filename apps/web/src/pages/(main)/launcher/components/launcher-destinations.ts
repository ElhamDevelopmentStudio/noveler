import type { ComponentType } from "react";
import {
  RiBookOpenLine,
  RiEqualizerLine,
  RiFileTextLine,
  RiMicLine,
  RiSoundModuleLine,
  RiSparklingLine,
  RiVoiceprintLine,
} from "@remixicon/react";

export interface LauncherDestination {
  id: string;
  title: string;
  subtitle: string;
  to: string;
  shortcut: string;
  icon: ComponentType<{ className?: string }>;
}

/**
 * Extensible Launcher Destination Registry.
 * Add new Novelova workspaces here to surface them cleanly on the Launcher.
 */
export const LAUNCHER_DESTINATIONS: LauncherDestination[] = [
  {
    id: "projects",
    title: "Projects",
    subtitle: "Manuscripts, casting & synthesis",
    to: "/projects",
    shortcut: "1",
    icon: RiBookOpenLine,
  },
  {
    id: "studio",
    title: "Studio",
    subtitle: "Multi-track editor & mastering",
    to: "/studio",
    shortcut: "2",
    icon: RiEqualizerLine,
  },
  {
    id: "arena",
    title: "Arena",
    subtitle: "Blind A/B voice & model tests",
    to: "/arena",
    shortcut: "3",
    icon: RiSparklingLine,
  },
  {
    id: "voice-creation",
    title: "Voice Creation",
    subtitle: "Instant clone & AI voice design",
    to: "/voice-creation",
    shortcut: "4",
    icon: RiMicLine,
  },
  {
    id: "sound-effects",
    title: "Sound Effects",
    subtitle: "Foley, ambiences & seamless loops",
    to: "/sound-effects",
    shortcut: "5",
    icon: RiSoundModuleLine,
  },
  {
    id: "speech-to-text",
    title: "Speech to Text",
    subtitle: "Transcribe, diarize & export captions",
    to: "/speech-to-text",
    shortcut: "6",
    icon: RiFileTextLine,
  },
  {
    id: "pronunciation-lab",
    title: "Pronunciation Lab",
    subtitle: "Novel audit, IPA sandbox & glossaries",
    to: "/pronunciation-lab",
    shortcut: "7",
    icon: RiVoiceprintLine,
  },
];
