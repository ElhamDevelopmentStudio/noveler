import { useCallback, useEffect, useRef, useState } from "react";
import { useDropzone } from "react-dropzone";
import WaveSurfer from "wavesurfer.js";
import RegionsPlugin, { type Region } from "wavesurfer.js/dist/plugins/regions.esm.js";
import { MediaRecorder as ExtMediaRecorder, register } from "extendable-media-recorder";
import { connect } from "extendable-media-recorder-wav-encoder";
import audioBufferToWav from "audiobuffer-to-wav";
import {
  RiCheckLine,
  RiDeleteBinLine,
  RiLoader4Line,
  RiMicLine,
  RiPauseFill,
  RiPlayFill,
  RiScissorsLine,
  RiSparklingLine,
  RiStopFill,
  RiUploadCloud2Line,
} from "@remixicon/react";
import { toast } from "sonner";
import type { Voice } from "@novelova/shared-types";
import { Button } from "@/components/ui/button";
import { cleanVoiceReference, createVoice } from "@/services/voices";
import { cn } from "@/lib/utils";

interface InstantVoiceClonePanelProps {
  onVoiceSaved: (voice: Voice, destination: "bank" | "draft") => void;
}

const READING_SCRIPTS: { id: string; label: string; text: string }[] = [
  {
    id: "narration",
    label: "Narration",
    text: "The harbor lanterns flickered through the mist as the last ferry pulled away from the stone pier. Nobody on board spoke a word until the bell tower struck midnight.",
  },
  {
    id: "conversational",
    label: "Conversational",
    text: "Honestly, I didn't expect the trip to take half as long as it did, but once we cleared the ridge, the road opened up and the whole valley came into view.",
  },
  {
    id: "dramatic",
    label: "Dramatic",
    text: "Listen carefully—we only get one chance at this. If the gate closes before the signal fires, we're trapped inside until dawn.",
  },
];

let wavEncoderRegisteredPromise: Promise<void> | null = null;
function ensureWavEncoderRegistered(): Promise<void> {
  if (!wavEncoderRegisteredPromise) {
    wavEncoderRegisteredPromise = (async () => {
      try {
        await register(await connect());
      } catch {
        // Already registered in HMR/StrictMode
      }
    })();
  }
  return wavEncoderRegisteredPromise;
}

export function InstantVoiceClonePanel({ onVoiceSaved }: InstantVoiceClonePanelProps) {
  const [audioFile, setAudioFile] = useState<File | null>(null);
  const [cleanedFile, setCleanedFile] = useState<File | null>(null);
  const [useCleaned, setUseCleaned] = useState(false);
  const [cleanMetrics, setCleanMetrics] = useState<{ before: string | null; after: string | null } | null>(
    null,
  );
  const [isCleaning, setIsCleaning] = useState(false);

  // In-browser WAV recording state
  const [recordingMode, setRecordingMode] = useState(false);
  const [isRecording, setIsRecording] = useState(false);
  const [recordSeconds, setRecordSeconds] = useState(0);
  const [inputLevel, setInputLevel] = useState(0);
  const [micDevices, setMicDevices] = useState<MediaDeviceInfo[]>([]);
  const [selectedMicId, setSelectedMicId] = useState<string>("");
  const [scriptId, setScriptId] = useState<string>("narration");

  // WaveSurfer playback + trim state
  const waveContainerRef = useRef<HTMLDivElement | null>(null);
  const wsRef = useRef<WaveSurfer | null>(null);
  const regionRef = useRef<Region | null>(null);
  const blobUrlRef = useRef<string | null>(null);
  const [isPlaying, setIsPlaying] = useState(false);
  const [duration, setDuration] = useState(0);
  const [trimRange, setTrimRange] = useState<{ start: number; end: number } | null>(null);
  const [isTrimming, setIsTrimming] = useState(false);

  // Recorder refs
  const mediaRecorderRef = useRef<InstanceType<typeof ExtMediaRecorder> | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const timerRef = useRef<number | null>(null);
  const meterRafRef = useRef<number | null>(null);
  const meterCtxRef = useRef<AudioContext | null>(null);

  // Metadata & Save destination
  const [voiceName, setVoiceName] = useState("");
  const [gender, setGender] = useState<"male" | "female" | "neutral">("neutral");
  const [referenceText, setReferenceText] = useState("");
  const [destination, setDestination] = useState<"bank" | "draft">("bank");
  const [saving, setSaving] = useState(false);

  const activeFile = useCleaned && cleanedFile ? cleanedFile : audioFile;

  // Enumerate microphones when user enters Record mode
  useEffect(() => {
    if (!recordingMode) return;
    navigator.mediaDevices
      ?.enumerateDevices()
      .then((devs) => {
        const inputs = devs.filter((d) => d.kind === "audioinput");
        setMicDevices(inputs);
        if (inputs.length > 0 && !selectedMicId) {
          setSelectedMicId(inputs[0].deviceId);
        }
      })
      .catch(() => {});
  }, [recordingMode, selectedMicId]);

  const stopMeterAndStream = useCallback(() => {
    if (timerRef.current) {
      window.clearInterval(timerRef.current);
      timerRef.current = null;
    }
    if (meterRafRef.current) {
      cancelAnimationFrame(meterRafRef.current);
      meterRafRef.current = null;
    }
    if (meterCtxRef.current && meterCtxRef.current.state !== "closed") {
      void meterCtxRef.current.close();
      meterCtxRef.current = null;
    }
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((t) => t.stop());
      streamRef.current = null;
    }
    setInputLevel(0);
  }, []);

  useEffect(() => {
    return () => stopMeterAndStream();
  }, [stopMeterAndStream]);

  const acceptNewAudioFile = useCallback((file: File, transcriptHint?: string) => {
    setAudioFile(file);
    setCleanedFile(null);
    setUseCleaned(false);
    setCleanMetrics(null);
    setTrimRange(null);
    setRecordingMode(false);
    if (transcriptHint && !referenceText) {
      setReferenceText(transcriptHint);
    }
    if (!voiceName) {
      setVoiceName(file.name.replace(/\.[^.]+$/, "").replace(/[_-]+/g, " ").slice(0, 60));
    }
  }, [referenceText, voiceName]);

  const { getRootProps, getInputProps, isDragActive } = useDropzone({
    accept: {
      "audio/*": [".wav", ".mp3", ".m4a", ".ogg", ".flac"],
    },
    maxFiles: 1,
    maxSize: 25 * 1024 * 1024,
    onDropAccepted: (files) => {
      if (files[0]) acceptNewAudioFile(files[0]);
    },
    onDropRejected: (rejections) => {
      toast.error(rejections[0]?.errors[0]?.message || "Unsupported audio file (max 25 MB).");
    },
  });

  // Mount WaveSurfer v7 + RegionsPlugin whenever activeFile changes
  useEffect(() => {
    if (wsRef.current) {
      wsRef.current.destroy();
      wsRef.current = null;
    }
    if (blobUrlRef.current) {
      URL.revokeObjectURL(blobUrlRef.current);
      blobUrlRef.current = null;
    }
    regionRef.current = null;
    setTrimRange(null);
    setIsPlaying(false);
    setDuration(0);

    if (!activeFile || !waveContainerRef.current) return;

    const url = URL.createObjectURL(activeFile);
    blobUrlRef.current = url;

    const regions = RegionsPlugin.create();
    const ws = WaveSurfer.create({
      container: waveContainerRef.current,
      height: 76,
      waveColor: "rgba(148, 163, 184, 0.45)",
      progressColor: "#10b981",
      cursorColor: "#10b981",
      barWidth: 2,
      barGap: 1.5,
      barRadius: 2,
      normalize: true,
      plugins: [regions],
      url,
    });

    regions.enableDragSelection({ color: "rgba(16, 185, 129, 0.2)" });
    regions.on("region-created", (r) => {
      if (regionRef.current && regionRef.current.id !== r.id) {
        try {
          regionRef.current.remove();
        } catch {
          // ignore
        }
      }
      regionRef.current = r;
      setTrimRange({ start: r.start, end: r.end });
    });
    regions.on("region-updated", (r) => {
      regionRef.current = r;
      setTrimRange({ start: r.start, end: r.end });
    });

    ws.on("ready", () => setDuration(ws.getDuration()));
    ws.on("play", () => setIsPlaying(true));
    ws.on("pause", () => setIsPlaying(false));
    ws.on("finish", () => setIsPlaying(false));

    wsRef.current = ws;

    return () => {
      ws.destroy();
      wsRef.current = null;
      if (blobUrlRef.current) {
        URL.revokeObjectURL(blobUrlRef.current);
        blobUrlRef.current = null;
      }
    };
  }, [activeFile]);

  const handleStartRecording = async () => {
    try {
      await ensureWavEncoderRegistered();
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: selectedMicId ? { deviceId: { exact: selectedMicId } } : true,
      });
      streamRef.current = stream;

      // Refresh labeled mic list after permission grant
      navigator.mediaDevices.enumerateDevices().then((devs) => {
        setMicDevices(devs.filter((d) => d.kind === "audioinput"));
      });

      // Live RMS input meter
      const ctx = new AudioContext();
      meterCtxRef.current = ctx;
      const source = ctx.createMediaStreamSource(stream);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 256;
      source.connect(analyser);
      const dataArr = new Uint8Array(analyser.frequencyBinCount);
      const updateMeter = () => {
        analyser.getByteTimeDomainData(dataArr);
        let sum = 0;
        for (let i = 0; i < dataArr.length; i++) {
          const v = (dataArr[i] - 128) / 128;
          sum += v * v;
        }
        const rms = Math.sqrt(sum / dataArr.length);
        setInputLevel(Math.min(100, Math.round(rms * 320)));
        meterRafRef.current = requestAnimationFrame(updateMeter);
      };
      meterRafRef.current = requestAnimationFrame(updateMeter);

      chunksRef.current = [];
      const recorder = new ExtMediaRecorder(stream, { mimeType: "audio/wav" });
      recorder.ondataavailable = (ev) => {
        if (ev.data && ev.data.size > 0) chunksRef.current.push(ev.data);
      };
      recorder.onstop = () => {
        const blob = new Blob(chunksRef.current, { type: "audio/wav" });
        const recordedFile = new File([blob], `recorded_voice_${Date.now()}.wav`, {
          type: "audio/wav",
        });
        const activeScript = READING_SCRIPTS.find((s) => s.id === scriptId);
        stopMeterAndStream();
        setIsRecording(false);
        setRecordSeconds(0);
        acceptNewAudioFile(recordedFile, activeScript?.text);
      };

      mediaRecorderRef.current = recorder;
      recorder.start();
      setIsRecording(true);
      setRecordSeconds(0);
      timerRef.current = window.setInterval(() => {
        setRecordSeconds((s) => s + 1);
      }, 1000);
    } catch (err: unknown) {
      stopMeterAndStream();
      toast.error(err instanceof Error ? err.message : "Microphone access denied.");
    }
  };

  const handleStopRecording = () => {
    if (mediaRecorderRef.current && mediaRecorderRef.current.state !== "inactive") {
      mediaRecorderRef.current.stop();
    }
  };

  const handleTrimKeepSelection = async () => {
    if (!activeFile || !trimRange || trimRange.end - trimRange.start < 0.5 || isTrimming) return;
    setIsTrimming(true);
    try {
      const arrayBuf = await activeFile.arrayBuffer();
      const ctx = new AudioContext();
      const decoded = await ctx.decodeAudioData(arrayBuf.slice(0));
      const sr = decoded.sampleRate;
      const startSample = Math.max(0, Math.floor(trimRange.start * sr));
      const endSample = Math.min(decoded.length, Math.floor(trimRange.end * sr));
      const length = Math.max(1, endSample - startSample);

      const trimmedBuf = ctx.createBuffer(1, length, sr);
      const srcData = decoded.getChannelData(0);
      trimmedBuf.getChannelData(0).set(srcData.subarray(startSample, endSample));
      await ctx.close();

      const wavArrayBuf = audioBufferToWav(trimmedBuf);
      const trimmedFile = new File(
        [wavArrayBuf],
        activeFile.name.replace(/\.[^.]+$/, "") + "_trimmed.wav",
        { type: "audio/wav" },
      );
      setAudioFile(trimmedFile);
      setCleanedFile(null);
      setUseCleaned(false);
      setCleanMetrics(null);
      toast.success(`Trimmed clip to ${(length / sr).toFixed(1)}s`);
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to trim audio.");
    } finally {
      setIsTrimming(false);
    }
  };

  const handleCleanWav = async () => {
    if (!audioFile || isCleaning) return;
    setIsCleaning(true);
    try {
      const res = await cleanVoiceReference(audioFile);
      setCleanedFile(res.cleanedFile);
      setCleanMetrics({ before: res.beforeRmsDbfs, after: res.afterRmsDbfs });
      setUseCleaned(true);
      toast.success("Reference WAV cleaned — toggle Original / Cleaned to compare.");
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Reference cleaning requires a 16-bit WAV.");
    } finally {
      setIsCleaning(false);
    }
  };

  const handleSaveVoice = async () => {
    if (!activeFile) {
      toast.error("Upload or record a reference sample first.");
      return;
    }
    const cleanName = voiceName.trim();
    if (!cleanName) {
      toast.error("Give your voice a name.");
      return;
    }

    setSaving(true);
    try {
      const fd = new FormData();
      fd.append("name", cleanName);
      fd.append("gender", gender);
      fd.append("is_global", "true");
      fd.append("status", destination);
      fd.append("source_type", "clone");
      if (referenceText.trim()) fd.append("reference_text", referenceText.trim());
      fd.append("audio_file", activeFile);

      const created = await createVoice(fd);
      toast.success(
        destination === "bank"
          ? `Saved "${created.name}" to Voice Bank`
          : `Saved "${created.name}" to Voice Studio Drafts`,
      );
      onVoiceSaved(created, destination);
      setAudioFile(null);
      setCleanedFile(null);
      setUseCleaned(false);
      setVoiceName("");
      setReferenceText("");
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to save voice.");
    } finally {
      setSaving(false);
    }
  };

  const activeScript = READING_SCRIPTS.find((s) => s.id === scriptId) || READING_SCRIPTS[0];

  return (
    <div className="max-w-3xl mx-auto space-y-6">
      {/* Step 1: Upload or Record in Place */}
      {!audioFile ? (
        !recordingMode ? (
          <div className="space-y-4">
            <div
              {...getRootProps()}
              className={cn(
                "rounded-2xl border-2 border-dashed p-10 text-center transition-colors cursor-pointer bg-card/60",
                isDragActive
                  ? "border-foreground bg-muted/40"
                  : "border-border/80 hover:border-foreground/40",
              )}
            >
              <input {...getInputProps()} />
              <div className="w-11 h-11 rounded-xl bg-muted flex items-center justify-center mx-auto mb-3 text-foreground">
                <RiUploadCloud2Line className="h-5 w-5" />
              </div>
              <div className="text-sm font-medium text-foreground">
                {isDragActive ? "Drop your reference audio here" : "Click to upload, or drag and drop"}
              </div>
              <p className="text-xs text-muted-foreground mt-1">
                WAV, MP3, M4A, OGG, or FLAC · 10–30 seconds of clean speech recommended
              </p>

              <div className="flex items-center justify-center gap-3 my-5">
                <span className="h-px w-12 bg-border" />
                <span className="text-[11px] text-muted-foreground">or</span>
                <span className="h-px w-12 bg-border" />
              </div>

              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={(e) => {
                  e.stopPropagation();
                  setRecordingMode(true);
                }}
                className="h-8 px-4 text-xs gap-1.5"
              >
                <RiMicLine className="h-3.5 w-3.5" />
                <span>Record in place</span>
              </Button>
            </div>
          </div>
        ) : (
          /* In-Place Browser WAV Recorder */
          <div className="rounded-2xl border border-border/80 bg-card p-6 space-y-5">
            <div className="flex items-center justify-between gap-2">
              <div className="text-sm font-medium text-foreground">Record Reference Sample</div>
              <button
                type="button"
                disabled={isRecording}
                onClick={() => setRecordingMode(false)}
                className="text-xs text-muted-foreground hover:text-foreground disabled:opacity-40 cursor-pointer"
              >
                Back to upload
              </button>
            </div>

            {/* Optional Reading Script Prompt */}
            <div className="rounded-xl border border-border/70 bg-muted/25 p-4 space-y-2.5">
              <div className="flex items-center justify-between gap-2 flex-wrap">
                <span className="text-[11px] font-medium text-muted-foreground">
                  Optional reading script
                </span>
                <div className="flex items-center gap-1">
                  {READING_SCRIPTS.map((s) => (
                    <button
                      key={s.id}
                      type="button"
                      onClick={() => setScriptId(s.id)}
                      className={cn(
                        "px-2 py-0.5 rounded text-[11px] transition-colors cursor-pointer",
                        scriptId === s.id
                          ? "bg-foreground text-background font-medium"
                          : "text-muted-foreground hover:text-foreground",
                      )}
                    >
                      {s.label}
                    </button>
                  ))}
                </div>
              </div>
              <p className="text-sm leading-relaxed text-foreground/90">{activeScript.text}</p>
            </div>

            {/* Live Level Meter + Controls */}
            <div className="flex items-center justify-between gap-3 flex-wrap pt-1">
              <select
                value={selectedMicId}
                disabled={isRecording}
                onChange={(e) => setSelectedMicId(e.target.value)}
                className="h-8 rounded-lg border border-border bg-background px-2.5 text-xs text-foreground max-w-[240px]"
              >
                {micDevices.length === 0 ? (
                  <option value="">Default Microphone</option>
                ) : (
                  micDevices.map((d, i) => (
                    <option key={d.deviceId || i} value={d.deviceId}>
                      {d.label || `Microphone ${i + 1}`}
                    </option>
                  ))
                )}
              </select>

              <div className="flex items-center gap-3">
                {isRecording && (
                  <div className="flex items-center gap-2">
                    <div className="w-24 h-1.5 rounded-full bg-muted overflow-hidden">
                      <div
                        className={cn(
                          "h-full transition-[width] duration-75",
                          inputLevel > 85
                            ? "bg-red-500"
                            : inputLevel > 65
                              ? "bg-amber-500"
                              : "bg-emerald-500",
                        )}
                        style={{ width: `${inputLevel}%` }}
                      />
                    </div>
                    <span className="text-xs font-mono tabular-nums text-red-500">
                      00:{String(recordSeconds).padStart(2, "0")}
                    </span>
                  </div>
                )}

                <Button
                  type="button"
                  size="sm"
                  variant={isRecording ? "destructive" : "default"}
                  onClick={isRecording ? handleStopRecording : () => void handleStartRecording()}
                  className="h-8 px-4 text-xs gap-1.5"
                >
                  {isRecording ? (
                    <>
                      <RiStopFill className="h-3.5 w-3.5" />
                      <span>Stop</span>
                    </>
                  ) : (
                    <>
                      <RiMicLine className="h-3.5 w-3.5" />
                      <span>Start Recording</span>
                    </>
                  )}
                </Button>
              </div>
            </div>
          </div>
        )
      ) : (
        /* Step 2: Waveform Review, Trim, Clean A/B & Save */
        <div className="space-y-5">
          <div className="rounded-2xl border border-border/80 bg-card p-5 space-y-4">
            <div className="flex items-center justify-between gap-2">
              <div className="min-w-0">
                <div className="text-sm font-medium text-foreground truncate">{activeFile?.name}</div>
                <div className="text-xs text-muted-foreground font-mono">
                  {duration > 0 ? `${duration.toFixed(1)}s` : "Loading..."}
                </div>
              </div>
              <button
                type="button"
                onClick={() => {
                  setAudioFile(null);
                  setCleanedFile(null);
                  setUseCleaned(false);
                }}
                className="p-1.5 rounded-lg text-muted-foreground hover:text-destructive hover:bg-destructive/10 cursor-pointer"
                title="Remove sample"
              >
                <RiDeleteBinLine className="h-4 w-4" />
              </button>
            </div>

            <div className="rounded-xl border border-border/70 bg-background px-3 py-2">
              <div ref={waveContainerRef} className="w-full" />
            </div>

            <div className="flex items-center justify-between gap-2 flex-wrap">
              <div className="flex items-center gap-2">
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  onClick={() => wsRef.current?.playPause()}
                  className="h-7 px-3 text-xs gap-1"
                >
                  {isPlaying ? <RiPauseFill className="h-3.5 w-3.5" /> : <RiPlayFill className="h-3.5 w-3.5" />}
                  <span>{isPlaying ? "Pause" : "Play"}</span>
                </Button>

                {trimRange && trimRange.end - trimRange.start >= 0.5 && (
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={isTrimming}
                    onClick={() => void handleTrimKeepSelection()}
                    className="h-7 px-2.5 text-xs gap-1"
                  >
                    <RiScissorsLine className="h-3.5 w-3.5" />
                    <span>
                      Keep {trimRange.start.toFixed(1)}s–{trimRange.end.toFixed(1)}s
                    </span>
                  </Button>
                )}
              </div>

              {/* Clean Reference WAV A/B */}
              {audioFile.name.toLowerCase().endsWith(".wav") && (
                <div className="flex items-center gap-2">
                  {!cleanedFile ? (
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      disabled={isCleaning}
                      onClick={() => void handleCleanWav()}
                      className="h-7 px-2.5 text-xs gap-1"
                    >
                      {isCleaning ? (
                        <RiLoader4Line className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <RiSparklingLine className="h-3.5 w-3.5" />
                      )}
                      <span>Clean Audio</span>
                    </Button>
                  ) : (
                    <div className="flex items-center gap-2">
                      {cleanMetrics && (
                        <span className="text-[10px] font-mono text-muted-foreground">
                          {cleanMetrics.before} → {cleanMetrics.after} dBFS
                        </span>
                      )}
                      <div className="inline-flex rounded-lg border border-border p-0.5 text-[11px]">
                        <button
                          type="button"
                          onClick={() => setUseCleaned(false)}
                          className={cn(
                            "px-2 py-0.5 rounded-md cursor-pointer",
                            !useCleaned ? "bg-foreground text-background font-medium" : "text-muted-foreground",
                          )}
                        >
                          Original
                        </button>
                        <button
                          type="button"
                          onClick={() => setUseCleaned(true)}
                          className={cn(
                            "px-2 py-0.5 rounded-md cursor-pointer",
                            useCleaned ? "bg-emerald-600 text-white font-medium" : "text-muted-foreground",
                          )}
                        >
                          Cleaned
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
            <p className="text-[11px] text-muted-foreground">
              Tip: Drag across the waveform to select a region and trim dead air before saving.
            </p>
          </div>

          {/* Voice Details + Save Destination */}
          <div className="rounded-2xl border border-border/80 bg-card p-5 space-y-4">
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-foreground">Voice Name</label>
                <input
                  type="text"
                  value={voiceName}
                  onChange={(e) => setVoiceName(e.target.value)}
                  placeholder="e.g. Warm Narrator"
                  className="w-full h-9 rounded-lg border border-border bg-background px-3 text-xs text-foreground"
                />
              </div>
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-foreground">Gender</label>
                <div className="grid grid-cols-3 gap-1.5">
                  {(["male", "female", "neutral"] as const).map((g) => (
                    <button
                      key={g}
                      type="button"
                      onClick={() => setGender(g)}
                      className={cn(
                        "h-9 rounded-lg border text-xs capitalize cursor-pointer transition-colors",
                        gender === g
                          ? "bg-foreground text-background border-foreground font-medium"
                          : "border-border bg-background text-muted-foreground hover:text-foreground",
                      )}
                    >
                      {g}
                    </button>
                  ))}
                </div>
              </div>
            </div>

            <div className="space-y-1.5">
              <label className="text-xs font-medium text-foreground">
                Reference Transcript <span className="text-muted-foreground font-normal">(optional)</span>
              </label>
              <textarea
                rows={2}
                value={referenceText}
                onChange={(e) => setReferenceText(e.target.value)}
                placeholder="Exact words spoken in the sample (improves zero-shot cloning accuracy)..."
                className="w-full rounded-lg border border-border bg-background px-3 py-2 text-xs text-foreground"
              />
            </div>

            {/* Destination Toggle + Save */}
            <div className="flex items-center justify-between gap-3 pt-2 border-t border-border/60 flex-wrap">
              <div className="inline-flex rounded-lg border border-border bg-muted/40 p-0.5 text-xs">
                <button
                  type="button"
                  onClick={() => setDestination("bank")}
                  className={cn(
                    "px-3 py-1 rounded-md transition-colors cursor-pointer",
                    destination === "bank"
                      ? "bg-foreground text-background font-medium"
                      : "text-muted-foreground hover:text-foreground",
                  )}
                >
                  Upload to Voice Bank
                </button>
                <button
                  type="button"
                  onClick={() => setDestination("draft")}
                  className={cn(
                    "px-3 py-1 rounded-md transition-colors cursor-pointer",
                    destination === "draft"
                      ? "bg-foreground text-background font-medium"
                      : "text-muted-foreground hover:text-foreground",
                  )}
                >
                  Save to Voice Studio
                </button>
              </div>

              <Button
                type="button"
                disabled={saving}
                onClick={() => void handleSaveVoice()}
                className="h-8 px-4 text-xs gap-1.5"
              >
                {saving ? (
                  <RiLoader4Line className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <RiCheckLine className="h-3.5 w-3.5" />
                )}
                <span>{destination === "bank" ? "Save to Voice Bank" : "Save Studio Draft"}</span>
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
