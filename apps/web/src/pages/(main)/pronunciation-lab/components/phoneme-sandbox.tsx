import { useEffect, useState } from "react";
import useSWR from "swr";
import { WaveRangeSlider } from "@/components/ui/wave-range-slider";
import {
  RiBookmarkLine,
  RiLoader4Line,
  RiMagicLine,
  RiPlayFill,
  RiVolumeUpLine,
} from "@remixicon/react";
import { toast } from "sonner";
import {
  addGlossaryEntry,
  auditionPronunciation,
  inspectG2P,
  listGlossaries,
  listPronunciationEngines,
  playBase64Wav,
  playBeforeAfterSequence,
  stopLabAudio,
  suggestPronunciations,
  type EngineAuditionClip,
  type G2PTokenInfo,
  type OverrideType,
  type PronunciationCandidateOption,
} from "@/services/pronunciation-lab";

const IPA_QUICK_SYMBOLS: { symbol: string; hint: string }[] = [
  { symbol: "ˈ", hint: "Primary stress" },
  { symbol: "ˌ", hint: "Secondary stress" },
  { symbol: "ə", hint: "schwa (uh)" },
  { symbol: "ʃ", hint: "sh" },
  { symbol: "tʃ", hint: "ch" },
  { symbol: "ʒ", hint: "zh (measure)" },
  { symbol: "θ", hint: "th (thin)" },
  { symbol: "ð", hint: "th (this)" },
  { symbol: "ŋ", hint: "ng" },
  { symbol: "iː", hint: "ee" },
  { symbol: "uː", hint: "oo" },
  { symbol: "ɔː", hint: "aw" },
  { symbol: "aɪ", hint: "eye" },
  { symbol: "eɪ", hint: "ay" },
  { symbol: "oʊ", hint: "oh" },
  { symbol: "aʊ", hint: "ow" },
];

export interface SandboxSeed {
  sentence: string;
  phrase: string;
  replacement: string;
  ipa?: string;
}

interface PhonemeSandboxProps {
  seed?: SandboxSeed | null;
  onGlossarySaved?: () => void;
}

export function PhonemeSandbox({ seed, onGlossarySaved }: PhonemeSandboxProps) {
  const { data: engines = [] } = useSWR("pronunciation-engines", listPronunciationEngines);
  const { data: glossaries = [], mutate: mutateGlossaries } = useSWR(
    "pronunciation-glossaries-list",
    listGlossaries,
  );

  const [sentence, setSentence] = useState(
    seed?.sentence ||
      "Deculein raised Mjolnir above the Orichalcum altar as Baek Yu-Seol watched in silence.",
  );
  const [phrase, setPhrase] = useState(seed?.phrase || "Deculein");
  const [overrideType, setOverrideType] = useState<OverrideType>("respelling");
  const [replacement, setReplacement] = useState(seed?.replacement || "Deh-kyoo-lane");
  const [matchCase, setMatchCase] = useState(false);
  const [selectedEngines, setSelectedEngines] = useState<string[]>(["qwen3-tts"]);
  const [speed, setSpeed] = useState(1.0);
  const [gender, setGender] = useState<"female" | "male">("female");

  const [tokens, setTokens] = useState<G2PTokenInfo[]>([]);
  const [selectedToken, setSelectedToken] = useState<G2PTokenInfo | null>(null);
  const [suggestions, setSuggestions] = useState<PronunciationCandidateOption[]>([]);
  const [suggesting, setSuggesting] = useState(false);
  const [auditioning, setAuditioning] = useState(false);
  const [clips, setClips] = useState<EngineAuditionClip[]>([]);
  const [targetGlossaryId, setTargetGlossaryId] = useState<string>("");
  const [savingGlossary, setSavingGlossary] = useState(false);

  useEffect(() => {
    if (seed) {
      setSentence(seed.sentence);
      setPhrase(seed.phrase);
      setReplacement(seed.replacement);
    }
  }, [seed]);

  useEffect(() => {
    if (!targetGlossaryId && glossaries.length > 0) {
      setTargetGlossaryId(glossaries[0].id);
    }
  }, [glossaries, targetGlossaryId]);

  useEffect(() => () => stopLabAudio(), []);

  // Debounced G2P inspection whenever sentence changes
  useEffect(() => {
    if (!sentence.trim()) {
      setTokens([]);
      return;
    }
    const timer = setTimeout(() => {
      void inspectG2P(sentence, selectedEngines[0] || "qwen3-tts")
        .then((res) => {
          setTokens(res.tokens);
          const match = res.tokens.find(
            (t) => t.normalized === phrase.trim().toLowerCase(),
          );
          if (match) setSelectedToken(match);
        })
        .catch(() => {});
    }, 260);
    return () => clearTimeout(timer);
  }, [sentence, phrase, selectedEngines]);

  const toggleEngine = (id: string) => {
    setSelectedEngines((prev) => {
      if (prev.includes(id)) {
        return prev.length > 1 ? prev.filter((e) => e !== id) : prev;
      }
      if (prev.length >= 3) {
        return [...prev.slice(1), id];
      }
      return [...prev, id];
    });
  };

  const handleSuggest = async () => {
    if (!phrase.trim()) {
      toast.error("Select or type a word first.");
      return;
    }
    setSuggesting(true);
    try {
      const res = await suggestPronunciations({
        phrase: phrase.trim(),
        context_sentence: sentence,
        target_engine: selectedEngines[0] || "qwen3-tts",
      });
      setSuggestions(res.options);
      if (res.options[0]) {
        setReplacement(
          overrideType === "ipa" && res.options[0].ipa
            ? res.options[0].ipa
            : res.options[0].replacement,
        );
      }
    } catch {
      toast.error("Could not fetch suggestions.");
    } finally {
      setSuggesting(false);
    }
  };

  const handleAudition = async () => {
    if (!sentence.trim()) return;
    setAuditioning(true);
    try {
      const res = await auditionPronunciation({
        sentence: sentence.trim(),
        phrase: phrase.trim(),
        replacement: replacement.trim(),
        override_type: overrideType,
        match_case: matchCase,
        engine_ids: selectedEngines,
        speed,
        gender,
      });
      setClips(res.clips);
      if (res.clips[0]) {
        await playBeforeAfterSequence(
          res.clips[0].before_audio_base64,
          res.clips[0].after_audio_base64,
        );
      }
    } catch {
      toast.error("Audition failed.");
    } finally {
      setAuditioning(false);
    }
  };

  const handleSaveToGlossary = async () => {
    if (!targetGlossaryId) {
      toast.error("Create a glossary in the Glossaries tab first.");
      return;
    }
    if (!phrase.trim() || !replacement.trim()) {
      toast.error("Enter both a word and its override.");
      return;
    }
    setSavingGlossary(true);
    try {
      await addGlossaryEntry(targetGlossaryId, {
        phrase: phrase.trim(),
        override_type: overrideType,
        replacement: replacement.trim(),
        ipa_value: overrideType === "ipa" ? replacement.trim() : selectedToken?.ipa,
        cmu_value: overrideType === "cmu" ? replacement.trim() : selectedToken?.cmu,
        match_case: matchCase,
        sample_sentence: sentence.trim(),
        verified_models: selectedEngines,
      });
      await mutateGlossaries();
      onGlossarySaved?.();
      toast.success(`Saved "${phrase.trim()}" to glossary!`);
    } catch {
      toast.error("Failed to save to glossary.");
    } finally {
      setSavingGlossary(false);
    }
  };

  return (
    <div className="grid grid-cols-1 lg:grid-cols-[1.25fr_1fr] gap-6">
      {/* Left: Interactive Sentence & Phoneme Workbench */}
      <div className="space-y-5">
        <div className="rounded-2xl border border-border/60 bg-card/50 p-5 space-y-4">
          <div className="space-y-1.5">
            <label className="text-xs font-medium text-foreground">
              Test Sentence (click any word below to inspect)
            </label>
            <textarea
              rows={3}
              value={sentence}
              onChange={(e) => setSentence(e.target.value)}
              className="w-full rounded-xl border border-border bg-background px-3.5 py-2.5 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary/30 resize-none"
              placeholder="Paste a sentence with tricky fantasy names or heteronyms..."
            />
          </div>

          {/* Clickable Token Chips */}
          {tokens.length > 0 && (
            <div className="flex flex-wrap gap-1.5">
              {tokens.map((tok, idx) => {
                const isSelected = tok.normalized === phrase.trim().toLowerCase();
                const isFlagged = tok.difficulty_score >= 0.45;
                return (
                  <button
                    key={`${tok.word}-${idx}`}
                    type="button"
                    onClick={() => {
                      setPhrase(tok.word);
                      setSelectedToken(tok);
                      if (tok.known_fix) setReplacement(tok.known_fix);
                    }}
                    className={`px-2.5 py-1 rounded-md text-xs transition-all cursor-pointer border ${
                      isSelected
                        ? "border-primary bg-primary/15 text-foreground font-medium"
                        : tok.is_heteronym
                          ? "border-violet-500/40 bg-violet-500/10 text-foreground"
                          : isFlagged
                            ? "border-amber-500/40 bg-amber-500/10 text-foreground"
                            : "border-border/50 bg-background/60 text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {tok.word}
                  </button>
                );
              })}
            </div>
          )}

          {/* Selected Token Phonetic Inspector */}
          {selectedToken && (
            <div className="rounded-xl bg-muted/40 border border-border/40 p-3.5 space-y-2 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span className="font-medium text-foreground">{selectedToken.word}</span>
                  <span className="font-mono text-muted-foreground">{selectedToken.ipa}</span>
                </div>
                <span className="font-mono text-[11px] text-muted-foreground">
                  CMU: {selectedToken.cmu}
                </span>
              </div>

              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-[11px] text-muted-foreground">Syllables:</span>
                {selectedToken.syllables.map((syl, i) => (
                  <span
                    key={`${syl}-${i}`}
                    className={`px-2 py-0.5 rounded text-[11px] font-mono ${
                      selectedToken.stress_pattern[i] === 1
                        ? "bg-primary/20 text-foreground font-semibold"
                        : "bg-background border border-border/60 text-muted-foreground"
                    }`}
                  >
                    {syl}
                  </span>
                ))}
              </div>

              {selectedToken.heteronym_hints.length > 0 && (
                <p className="text-[11px] text-violet-600 dark:text-violet-400">
                  Heteronym readings: {selectedToken.heteronym_hints.join(" · ")}
                </p>
              )}
            </div>
          )}
        </div>

        {/* Override Rule Editor */}
        <div className="rounded-2xl border border-border/60 bg-card/50 p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="inline-flex rounded-lg border border-border p-0.5 bg-muted/40">
              {(["respelling", "ipa", "cmu", "ssml"] as OverrideType[]).map((mode) => (
                <button
                  key={mode}
                  type="button"
                  onClick={() => setOverrideType(mode)}
                  className={`px-2.5 py-1 rounded-md text-xs font-medium uppercase cursor-pointer ${
                    overrideType === mode
                      ? "bg-background text-foreground shadow-xs"
                      : "text-muted-foreground hover:text-foreground"
                  }`}
                >
                  {mode}
                </button>
              ))}
            </div>

            <button
              type="button"
              disabled={suggesting}
              onClick={() => void handleSuggest()}
              className="h-8 px-3 rounded-lg border border-border text-xs font-medium hover:bg-muted inline-flex items-center gap-1.5 cursor-pointer"
            >
              {suggesting ? (
                <RiLoader4Line className="size-3.5 animate-spin" />
              ) : (
                <RiMagicLine className="size-3.5" />
              )}
              Suggest with AI
            </button>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div className="space-y-1">
              <label className="text-xs font-medium text-foreground">Target Word / Phrase</label>
              <input
                type="text"
                value={phrase}
                onChange={(e) => setPhrase(e.target.value)}
                className="w-full h-9 rounded-lg border border-border bg-background px-3 text-sm text-foreground"
                placeholder="e.g. Mjolnir"
              />
            </div>
            <div className="space-y-1">
              <label className="text-xs font-medium text-foreground">
                Override ({overrideType.toUpperCase()})
              </label>
              <input
                type="text"
                value={replacement}
                onChange={(e) => setReplacement(e.target.value)}
                className="w-full h-9 rounded-lg border border-border bg-background px-3 text-sm font-mono text-foreground"
                placeholder={
                  overrideType === "ipa"
                    ? "/ˈmjɔːlnɪər/"
                    : overrideType === "cmu"
                      ? "M Y AO1 L N IH0 R"
                      : "Me-yol-neer"
                }
              />
            </div>
          </div>

          {/* Clickable IPA & Stress Toolbar */}
          {(overrideType === "ipa" || overrideType === "ssml") && (
            <div className="space-y-1.5">
              <span className="text-[11px] text-muted-foreground">Quick IPA &amp; Stress Symbols</span>
              <div className="flex flex-wrap gap-1">
                {IPA_QUICK_SYMBOLS.map((item) => (
                  <button
                    key={item.symbol}
                    type="button"
                    title={item.hint}
                    onClick={() => setReplacement((prev) => prev + item.symbol)}
                    className="h-7 min-w-7 px-2 rounded border border-border/70 bg-background hover:bg-muted text-xs font-mono text-foreground cursor-pointer"
                  >
                    {item.symbol}
                  </button>
                ))}
              </div>
            </div>
          )}

          {/* AI Suggestion Pills */}
          {suggestions.length > 0 && (
            <div className="space-y-1.5">
              <span className="text-[11px] text-muted-foreground">AI Suggestions</span>
              <div className="flex flex-wrap gap-2">
                {suggestions.map((opt, idx) => (
                  <button
                    key={`${opt.replacement}-${idx}`}
                    type="button"
                    onClick={() =>
                      setReplacement(overrideType === "ipa" && opt.ipa ? opt.ipa : opt.replacement)
                    }
                    className="px-3 py-1.5 rounded-lg border border-border/70 bg-background hover:border-primary/50 text-left cursor-pointer"
                  >
                    <div className="text-xs font-medium text-foreground">{opt.replacement}</div>
                    <div className="text-[10px] text-muted-foreground">
                      {opt.style_label} {opt.ipa ? `· ${opt.ipa}` : ""}
                    </div>
                  </button>
                ))}
              </div>
            </div>
          )}

          <div className="flex flex-wrap items-center justify-between gap-3 pt-2 border-t border-border/50">
            <label className="inline-flex items-center gap-2 text-xs text-muted-foreground cursor-pointer">
              <input
                type="checkbox"
                checked={matchCase}
                onChange={(e) => setMatchCase(e.target.checked)}
                className="rounded border-border accent-primary"
              />
              Match case
            </label>

            <div className="flex items-center gap-2">
              {glossaries.length > 0 && (
                <select
                  value={targetGlossaryId}
                  onChange={(e) => setTargetGlossaryId(e.target.value)}
                  className="h-8 rounded-lg border border-border bg-background px-2.5 text-xs text-foreground max-w-[160px]"
                >
                  {glossaries.map((g) => (
                    <option key={g.id} value={g.id}>
                      {g.name}
                    </option>
                  ))}
                </select>
              )}
              <button
                type="button"
                disabled={savingGlossary || glossaries.length === 0}
                onClick={() => void handleSaveToGlossary()}
                className="h-8 px-3 rounded-lg border border-border text-xs font-medium hover:bg-muted disabled:opacity-40 inline-flex items-center gap-1.5 cursor-pointer"
              >
                <RiBookmarkLine className="size-3.5" />
                Save to Glossary
              </button>
            </div>
          </div>
        </div>
      </div>

      {/* Right: Multi-Engine Before / After Audition Panel */}
      <div className="rounded-2xl border border-border/60 bg-card/50 p-5 space-y-5 h-fit">
        <div className="space-y-1">
          <h3 className="text-sm font-medium text-foreground">Live Engine Audition</h3>
          <p className="text-xs text-muted-foreground">
            Compare Original vs. Override across up to 3 TTS engines.
          </p>
        </div>

        {/* Engine Chips */}
        <div className="flex flex-wrap gap-1.5">
          {(engines.length > 0
            ? engines
            : [
                { id: "qwen3-tts", name: "Qwen3-TTS", description: "", is_default: true, supports_ipa_native: false },
                { id: "chatterbox-turbo", name: "Chatterbox Turbo", description: "", is_default: false, supports_ipa_native: false },
                { id: "kokoro-82m", name: "Kokoro-82M", description: "", is_default: false, supports_ipa_native: true },
              ]
          )
            .slice(0, 6)
            .map((eng) => {
              const active = selectedEngines.includes(eng.id);
              return (
                <button
                  key={eng.id}
                  type="button"
                  onClick={() => toggleEngine(eng.id)}
                  className={`px-2.5 py-1 rounded-md text-xs border transition-colors cursor-pointer ${
                    active
                      ? "border-primary bg-primary/15 text-foreground font-medium"
                      : "border-border/60 text-muted-foreground hover:text-foreground"
                  }`}
                >
                  {eng.name}
                </button>
              );
            })}
        </div>

        {/* Voice & Speed Controls */}
        <div className="flex items-center justify-between gap-4 text-xs">
          <div className="flex items-center gap-1.5">
            {(["female", "male"] as const).map((g) => (
              <button
                key={g}
                type="button"
                onClick={() => setGender(g)}
                className={`px-2.5 py-1 rounded-md border capitalize cursor-pointer ${
                  gender === g
                    ? "border-primary bg-primary/10 text-foreground"
                    : "border-border text-muted-foreground"
                }`}
              >
                {g}
              </button>
            ))}
          </div>

          <div className="flex items-center gap-2 text-muted-foreground">
            <span className="tabular-nums">Speed {speed.toFixed(2)}×</span>
            <WaveRangeSlider
              min={0.75}
              max={1.35}
              step={0.05}
              value={speed}
              onValueChange={setSpeed}
              size="sm"
              bars={14}
              className="w-24"
              aria-label="Playback speed"
              formatValueText={(v) => `${v.toFixed(2)}x`}
            />
          </div>
        </div>

        <button
          type="button"
          disabled={auditioning}
          onClick={() => void handleAudition()}
          className="w-full h-10 rounded-xl bg-foreground text-background text-sm font-medium hover:opacity-90 disabled:opacity-40 inline-flex items-center justify-center gap-2 cursor-pointer"
        >
          {auditioning ? (
            <RiLoader4Line className="size-4 animate-spin" />
          ) : (
            <RiVolumeUpLine className="size-4" />
          )}
          Audition Before → After
        </button>

        {/* Rendered Clips */}
        {clips.length > 0 && (
          <div className="space-y-3 pt-2 border-t border-border/50">
            {clips.map((clip) => (
              <div
                key={clip.engine_id}
                className="rounded-xl border border-border/60 bg-background/60 p-3.5 space-y-2.5"
              >
                <div className="flex items-center justify-between">
                  <span className="text-xs font-medium text-foreground">{clip.engine_name}</span>
                  <button
                    type="button"
                    onClick={() =>
                      void playBeforeAfterSequence(
                        clip.before_audio_base64,
                        clip.after_audio_base64,
                      )
                    }
                    className="text-[11px] text-primary hover:underline cursor-pointer"
                  >
                    Play A → B
                  </button>
                </div>

                <div className="grid grid-cols-2 gap-2">
                  <button
                    type="button"
                    onClick={() => void playBase64Wav(clip.before_audio_base64)}
                    className="h-8 px-2.5 rounded-lg border border-border text-xs hover:bg-muted inline-flex items-center justify-center gap-1.5 cursor-pointer"
                  >
                    <RiPlayFill className="size-3.5 text-muted-foreground" />
                    Before
                  </button>
                  <button
                    type="button"
                    onClick={() => void playBase64Wav(clip.after_audio_base64)}
                    className="h-8 px-2.5 rounded-lg border border-emerald-500/40 bg-emerald-500/10 text-xs text-foreground hover:bg-emerald-500/15 inline-flex items-center justify-center gap-1.5 cursor-pointer"
                  >
                    <RiPlayFill className="size-3.5 text-emerald-500" />
                    After
                  </button>
                </div>

                <p className="text-[11px] font-mono text-muted-foreground break-words">
                  Compiled: {clip.compiled_after}
                </p>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
